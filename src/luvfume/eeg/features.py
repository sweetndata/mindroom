"""시향 반응 특징 추출: 전두 2채널 FA1 = AF7, FA2 = AF8 기반 표준 감정 지표 (+ P300 기록).

표준 기법 (config.eeg.features 로 조정, docs/02_eeg_protocol.md 참고):
  Valence : FAA = ln α(AF8) - ln α(AF7),  α = 8-13 Hz   (Davidson 전두 알파 비대칭)
            (+) 우측 알파 우세 = 좌측 전두 활성 우세 = 접근/긍정
  Arousal : β/α = ln β(AF7+AF8) - ln α(AF7+AF8),  β = 13-30 Hz
            (Ramirez & Vamvakousis 2012 등 Muse/Emotiv 계열에서 널리 쓰는 각성 지표)
  P300    : 자극 직후 ERP. 기록만 하고 감정 계산에는 쓰지 않음 (emotion.arousal_weights.p300)

프로토콜에 따라 산출 방식이 다르다 (`extract_features` 가 마커를 보고 분기).
  stimulus (개정) : 자극 후 window.length_s 윈도우를 hop_s 간격으로 흘리며 누적 평균
  sniff    (구)    : 시향 에폭 n회를 평균

개인차가 크므로 모든 값은 같은 사람의 기준선(baseline) 분포로 z-score 한다.
기준선 분포는 baseline 구간에서 관측값과 같은 길이/개수의 세그먼트로 만든다.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
from scipy import signal

from .preprocess import baseline_correct, extract_segments, preprocess, reject
from .types import EEGRecording


@dataclass
class SniffFeatures:
    n_trials: int
    n_rejected: int
    p300_amp_uv: float          # 에폭 평균 ERP 의 창 평균 진폭
    p300_latency_s: float
    faa: float                  # ln α(AF8) - ln α(AF7)  -> valence
    beta_alpha: float           # ln β - ln α (AF7+AF8)  -> arousal
    theta_alpha: float
    alpha_ln: dict = field(default_factory=dict)   # {"AF7": ln α, "AF8": ln α} = FA1, FA2
    z: dict = field(default_factory=dict)   # 기준선 대비 z-score
    erp_times: list = field(default_factory=list)
    erp: list = field(default_factory=list)  # p300 채널 평균 ERP (시각화용)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WindowFeatures:
    """개정 프로토콜(stimulus): 자극 후 롤링 윈도우의 누적 평균 결과.

    emotion.to_valence_arousal 이 읽는 필드명(faa / beta_alpha / z / p300_amp_uv)은
    SniffFeatures 와 같게 유지해야 한다.
    """

    n_windows: int                 # 자극 후 유효 윈도우 수
    n_rejected: int                # 아티팩트로 버린 윈도우 수
    p300_amp_uv: float             # 단일 시행 ERP (기록용. 감정 계산에는 쓰지 않음)
    p300_latency_s: float
    faa: float                     # ln a(AF8) - ln a(AF7)  -> valence
    beta_alpha: float              # ln b - ln a (AF7+AF8)  -> arousal
    theta_alpha: float
    alpha_ln: dict = field(default_factory=dict)    # {"AF7": ln a, "AF8": ln a} = FA1, FA2
    z: dict = field(default_factory=dict)           # 기준선 대비 z-score
    decided_at_s: float = 0.0      # 자극 후 몇 초 시점에 확정했는지
    baseline_s: float = 0.0        # 실제로 쓴 기준선 길이 (가변)
    n_baseline_windows: int = 0
    cumulative: list = field(default_factory=list)  # 누적 평균 추이 (모니터 표시/안정성 확인)
    # 유효 윈도우 < window.min_windows, faa/beta_alpha z 없음, 또는 자극 구간 전두 전극이 평평함(<1 µV)
    low_confidence: bool = False
    flat_channels: list = field(default_factory=list)  # 자극 구간에서 표준편차 < 1 µV 인 전두 채널

    def to_dict(self) -> dict:
        return asdict(self)


def band_power(x: np.ndarray, fs: float, band: tuple[float, float]) -> np.ndarray:
    """x: (..., n). Hann 창 + zero-padding periodogram 의 대역 평균 파워."""
    n = x.shape[-1]
    nfft = max(1024, int(2 ** np.ceil(np.log2(n))))
    f, p = signal.periodogram(x, fs, window="hann", nfft=nfft, axis=-1, detrend="constant")
    m = (f >= band[0]) & (f < band[1])
    return p[..., m].mean(axis=-1)


def _spectral(seg: np.ndarray, rec: EEGRecording, fcfg: dict) -> dict[str, float]:
    """seg: (n_ch, n) 하나의 구간에서 FAA / 대역 비율 지표."""
    L, R = rec.channels.index(fcfg["fa_left"]), rec.channels.index(fcfg["fa_right"])
    eps = 1e-12
    al = band_power(seg, rec.fs, tuple(fcfg["alpha_band"]))
    be = band_power(seg, rec.fs, tuple(fcfg["beta_band"]))
    th = band_power(seg, rec.fs, tuple(fcfg["theta_band"]))
    alpha_front = al[[L, R]].mean()
    return {
        "faa": float(np.log(al[R] + eps) - np.log(al[L] + eps)),
        "beta_alpha": float(np.log(be[[L, R]].mean() + eps) - np.log(alpha_front + eps)),
        "theta_alpha": float(np.log(th[[L, R]].mean() + eps) - np.log(alpha_front + eps)),
        "alpha_ln_L": float(np.log(al[L] + eps)),
        "alpha_ln_R": float(np.log(al[R] + eps)),
    }


def _p300(epochs: np.ndarray, times: np.ndarray, ch_idx: list[int], win: tuple[float, float]):
    erp = epochs[:, ch_idx, :].mean(axis=(0, 1))
    m = (times >= win[0]) & (times <= win[1])
    amp = float(erp[m].mean())
    lat = float(times[m][np.argmax(erp[m])])
    return amp, lat, erp


def extract_sniff_features(rec: EEGRecording, eeg_cfg: dict) -> SniffFeatures:
    """구 프로토콜: 시향 에폭 n회 평균 (연구/회귀 비교용)."""
    ecfg, fcfg = eeg_cfg["epoch"], eeg_cfg["features"]
    clean = preprocess(_sanitize(rec)[0], eeg_cfg["preprocess"])
    fs = rec.fs
    sniffs = [m.t for m in rec.markers if m.label == "sniff"]
    if not sniffs:
        raise ValueError("sniff 마커가 없습니다")

    epochs, times, _ = extract_segments(clean.data, fs, sniffs, ecfg["tmin"], ecfg["tmax"])
    epochs = baseline_correct(epochs, times)
    kept, mask = reject(epochs, eeg_cfg["preprocess"]["reject_uv"])
    n_rej = int((~mask).sum())
    if len(kept) == 0:  # 전부 아티팩트면 거부 없이 진행하되 기록
        kept = epochs
    p_idx = [rec.channels.index(c) for c in ecfg["p300_channels"]]
    p_amp, p_lat, erp = _p300(kept, times, p_idx, tuple(ecfg["p300_window"]))

    bw = ecfg["band_window"]
    bmask = (times >= bw[0]) & (times <= bw[1])
    spec_trials = [_spectral(ep[:, bmask], rec, fcfg) for ep in kept]
    spec = {k: float(np.mean([s[k] for s in spec_trials])) for k in spec_trials[0]}

    alpha_ln = {fcfg["fa_left"]: spec.pop("alpha_ln_L"), fcfg["fa_right"]: spec.pop("alpha_ln_R")}
    z = _baseline_z(clean, rec, eeg_cfg, p_idx, {"p300": p_amp, **spec}, len(kept))
    return SniffFeatures(len(kept), n_rej, p_amp, p_lat, spec["faa"], spec["beta_alpha"],
                         spec["theta_alpha"], alpha_ln, z,
                         times.round(4).tolist(), erp.round(3).tolist())


def _baseline_z(clean: EEGRecording, rec: EEGRecording, eeg_cfg: dict, p_idx: list[int],
                values: dict[str, float], n_trials: int) -> dict[str, float]:
    """기준선 구간 의사(pseudo) 에폭으로 각 지표의 귀무 분포를 만들고 z-score.

    sniff 값은 n_trials 개 평균이므로, 기준선도 같은 개수씩 묶어 평균한 분포와 비교한다.
    """
    ecfg, fcfg = eeg_cfg["epoch"], eeg_cfg["features"]
    t_start = next((m.t for m in rec.markers if m.label == "baseline_start"), None)
    t_end = next((m.t for m in rec.markers if m.label == "baseline_end"), None)
    if t_start is None or t_end is None:
        return {}
    step = 0.25
    onsets = list(np.arange(t_start - ecfg["tmin"], t_end - ecfg["tmax"], step))
    segs, times, _ = extract_segments(clean.data, rec.fs, onsets, ecfg["tmin"], ecfg["tmax"])
    if len(segs) < 8:
        return {}
    segs = baseline_correct(segs, times)
    segs, _ = reject(segs, eeg_cfg["preprocess"]["reject_uv"])
    if len(segs) < 8:
        return {}
    win = tuple(ecfg["p300_window"])
    pm = (times >= win[0]) & (times <= win[1])
    bw = ecfg["band_window"]
    bmask = (times >= bw[0]) & (times <= bw[1])
    per = {"p300": segs[:, p_idx, :][..., pm].mean(axis=(1, 2))}
    spec = [_spectral(s[:, bmask], rec, fcfg) for s in segs]
    for k in values:
        if k != "p300":
            per[k] = np.array([s[k] for s in spec])

    return _se_z(values, per, k_eff=n_trials)


Z_CLIP = 6.0
MIN_BASELINE_SAMPLES = 4


def _se_z(values: dict[str, float], per: dict[str, np.ndarray], k_eff: float) -> dict[str, float]:
    """표준오차 방식 z-score: (값 - 기준선 평균) / (기준선 표준편차(ddof=1) / sqrt(k_eff)).

    관측값은 k개(윈도우 또는 에폭)의 평균이므로 분모는 평균의 표준오차다. 겹치는 윈도우는
    독립이 아니므로 호출측이 k_eff(유효 독립 표본 수)를 넘긴다. 기준선 표본이 4개 미만이면
    그 지표는 생략하고, 결과는 ±6 으로 자른다.
    (예전 부트스트랩 방식은 기준선 윈도우가 적을 때 분모가 0 에 가까워져 z 가 폭주했다.)
    """
    k_eff = max(1.0, float(k_eff))
    out = {}
    for name, arr in per.items():
        arr = np.asarray(arr, dtype=float)
        arr = arr[np.isfinite(arr)]
        if name not in values or len(arr) < MIN_BASELINE_SAMPLES or not np.isfinite(values[name]):
            continue
        se = arr.std(ddof=1) / np.sqrt(k_eff)
        z = (values[name] - arr.mean()) / (se + 1e-9)
        out[name] = float(np.clip(z, -Z_CLIP, Z_CLIP))
    return out


# --------------------------------------------------------------- 개정 프로토콜 (stimulus)
def _window_onsets(t0: float, t1: float, length_s: float, hop_s: float) -> list[float]:
    """[t0, t1] 안에 통째로 들어가는 윈도우들의 시작 시각."""
    out: list[float] = []
    t = float(t0)
    while t + length_s <= t1 + 1e-9:
        out.append(t)
        t += hop_s
    return out


def _sanitize(rec: EEGRecording) -> tuple[EEGRecording, np.ndarray]:
    """NaN/Inf 표본을 채널별 선형 보간으로 메운 사본과 불량 표본 마스크 (n_samples,).

    필터(filtfilt)는 NaN 하나로 전체가 NaN 이 되므로 필터 전에 메우고,
    불량 표본이 걸친 윈도우는 `_window_specs` 가 거부한다.
    """
    finite = np.isfinite(rec.data)
    bad = ~finite.all(axis=0)
    if not bad.any():
        return rec, bad
    data = rec.data.astype(float, copy=True)
    idx = np.arange(data.shape[1])
    for i in range(data.shape[0]):
        ok = finite[i]
        data[i] = np.interp(idx, idx[ok], data[i, ok]) if ok.any() else 0.0
    return EEGRecording(data, rec.fs, rec.channels, rec.markers, rec.meta), bad


def _window_specs(clean: EEGRecording, rec: EEGRecording, eeg_cfg: dict, t0: float, t1: float,
                  bad: np.ndarray | None = None):
    """[t0, t1] 을 롤링 윈도우로 잘라 윈도우별 스펙트럼 지표. (specs, onsets, n_rejected)

    피크-피크 reject_uv 초과 윈도우와 원본에 NaN/Inf 가 있던 윈도우는 거부한다.
    """
    wcfg = eeg_cfg["window"]
    length_s = float(wcfg["length_s"])
    onsets = _window_onsets(t0, t1, length_s, float(wcfg["hop_s"]))
    segs, _times, fitted = extract_segments(clean.data, rec.fs, onsets, 0.0, length_s)
    if len(segs) == 0:
        return [], [], 0
    _kept, mask = reject(segs, eeg_cfg["preprocess"]["reject_uv"])
    mask &= np.isfinite(segs).all(axis=(1, 2))
    if bad is not None and bad.any():
        n_len = segs.shape[-1]
        for j, t in enumerate(fitted):
            c = int(round(t * rec.fs))
            if bad[c: c + n_len].any():
                mask[j] = False
    kept = segs[mask]
    n_rejected = int((~mask).sum())
    kept_onsets = [t for t, m in zip(fitted, mask) if m]
    specs = [_spectral(w, rec, eeg_cfg["features"]) for w in kept]
    return specs, kept_onsets, n_rejected


def _baseline_p300_dist(clean: EEGRecording, rec: EEGRecording, eeg_cfg: dict,
                        p_idx: list[int], t0: float, t1: float) -> np.ndarray:
    """기준선 구간 의사 에폭의 P300 창 평균 진폭 분포 (단일 시행과 비교하기 위한 귀무 분포)."""
    ecfg = eeg_cfg["epoch"]
    onsets = list(np.arange(t0 - ecfg["tmin"], t1 - ecfg["tmax"], 0.25))
    segs, times, _ = extract_segments(clean.data, rec.fs, onsets, ecfg["tmin"], ecfg["tmax"])
    if len(segs) < 8:
        return np.zeros(0)
    segs = baseline_correct(segs, times)
    segs, _ = reject(segs, eeg_cfg["preprocess"]["reject_uv"])
    if len(segs) < 8:
        return np.zeros(0)
    win = tuple(ecfg["p300_window"])
    pm = (times >= win[0]) & (times <= win[1])
    return segs[:, p_idx, :][..., pm].mean(axis=(1, 2))


def extract_window_features(rec: EEGRecording, eeg_cfg: dict) -> WindowFeatures:
    """자극 후 롤링 윈도우를 누적 평균해 감정 지표를 만든다 (docs/02).

    기준선은 [t_b0, t_b1] 이며 길이가 가변이다.
      t_b0 = 자극 이전의 **마지막** baseline_start (없으면 0)
      t_b1 = 그 뒤 자극 이전의 baseline_end (없으면 자극 시각)
      protocol.baseline_use_last_s 가 있으면 t_b0 = max(t_b0, t_b1 - 값)  (자극 직전 구간만 사용)
    자극 구간은 [t_stim + protocol.stimulus_skip_s, t_stim + decide_after_s].
    유효 윈도우가 하나도 없어도 예외 대신 low_confidence 결과를 돌려준다 (현장에서 멈추지 않기).
    """
    pcfg, ecfg, fcfg = eeg_cfg["protocol"], eeg_cfg["epoch"], eeg_cfg["features"]
    rec_ok, bad = _sanitize(rec)
    clean = preprocess(rec_ok, eeg_cfg["preprocess"])

    t_stim = next((m.t for m in rec.markers if m.label == "stimulus"), None)
    if t_stim is None:
        raise ValueError("stimulus 마커가 없습니다")
    eps = 1e-9
    t_b0 = max((m.t for m in rec.markers if m.label == "baseline_start" and m.t <= t_stim + eps), default=0.0)
    t_b1 = max((m.t for m in rec.markers
                if m.label == "baseline_end" and t_b0 - eps <= m.t <= t_stim + eps), default=t_stim)
    use_last = pcfg.get("baseline_use_last_s")
    if use_last:
        t_b0 = max(t_b0, t_b1 - float(use_last))

    skip_s = float(pcfg.get("stimulus_skip_s") or 0.0)
    decide_s = float(pcfg.get("decide_after_s", 10.0))
    t_start = t_stim + skip_s
    t_end = min(t_stim + decide_s, rec.duration)
    specs, onsets, n_rejected = _window_specs(clean, rec, eeg_cfg, t_start, t_end, bad)

    # 자극 구간에서 전두 전극이 평평하면(접촉 불량) 그 결과는 믿을 수 없다
    flat = []
    i0, i1 = int(round(t_start * rec.fs)), int(round(t_end * rec.fs))
    for ch in (fcfg["fa_left"], fcfg["fa_right"]):
        seg = clean.data[rec.channels.index(ch), i0:i1]
        if seg.size < 2 or float(seg.std()) < 1.0:
            flat.append(ch)

    if not specs:
        return WindowFeatures(
            n_windows=0, n_rejected=n_rejected, p300_amp_uv=0.0, p300_latency_s=0.0,
            faa=0.0, beta_alpha=0.0, theta_alpha=0.0,
            alpha_ln={fcfg["fa_left"]: 0.0, fcfg["fa_right"]: 0.0}, z={},
            decided_at_s=round(t_end - t_stim, 2), baseline_s=round(t_b1 - t_b0, 2),
            n_baseline_windows=0, cumulative=[], low_confidence=True, flat_channels=flat,
        )

    # 누적 평균: 윈도우가 쌓일수록 추정이 안정된다. 추이를 남겨 안정성을 눈으로 볼 수 있게 한다.
    keys = ("faa", "beta_alpha", "theta_alpha", "alpha_ln_L", "alpha_ln_R")
    run = dict.fromkeys(keys, 0.0)
    cumulative = []
    length_s = float(eeg_cfg["window"]["length_s"])
    for i, (sp, t0) in enumerate(zip(specs, onsets), start=1):
        for key in keys:
            run[key] += (sp[key] - run[key]) / i
        cumulative.append({
            "t": round(t0 + length_s - t_stim, 2),   # 자극 기준 윈도우 끝 시각
            "n": i,
            "faa": round(run["faa"], 4),
            "beta_alpha": round(run["beta_alpha"], 4),
        })

    # P300: 단일 시행이라 신뢰도가 낮다. 기록만 하고 감정 분류에는 쓰지 않는다 (docs/02).
    p_idx = [rec.channels.index(c) for c in ecfg["p300_channels"]]
    ep, times, _ = extract_segments(clean.data, rec.fs, [t_stim], ecfg["tmin"], ecfg["tmax"])
    if len(ep):
        ep = baseline_correct(ep, times)
        p_amp, p_lat, _erp = _p300(ep, times, p_idx, tuple(ecfg["p300_window"]))
    else:
        p_amp, p_lat = 0.0, 0.0

    # 기준선 대비 z-score
    b_specs, _b_onsets, _ = _window_specs(clean, rec, eeg_cfg, t_b0, t_b1, bad)
    z: dict[str, float] = {}
    band_values = {k: run[k] for k in ("faa", "beta_alpha", "theta_alpha")}
    if b_specs:
        # 겹치는 윈도우는 독립이 아니다 -> 유효 독립 표본 수 k * hop / length
        wcfg = eeg_cfg["window"]
        k_eff = max(1.0, len(specs) * float(wcfg["hop_s"]) / float(wcfg["length_s"]))
        per = {k: np.array([s[k] for s in b_specs]) for k in band_values}
        z.update(_se_z(band_values, per, k_eff=k_eff))
    if len(ep):
        p_dist = _baseline_p300_dist(clean, rec, eeg_cfg, p_idx, t_b0, t_b1)
        if p_dist.size:
            z.update(_se_z({"p300": p_amp}, {"p300": p_dist}, k_eff=1))

    alpha_ln = {fcfg["fa_left"]: run["alpha_ln_L"], fcfg["fa_right"]: run["alpha_ln_R"]}
    low = (len(specs) < int(eeg_cfg["window"]["min_windows"])
           or "faa" not in z or "beta_alpha" not in z or bool(flat))
    return WindowFeatures(
        n_windows=len(specs), n_rejected=n_rejected,
        p300_amp_uv=p_amp, p300_latency_s=p_lat,
        faa=run["faa"], beta_alpha=run["beta_alpha"], theta_alpha=run["theta_alpha"],
        alpha_ln=alpha_ln, z=z,
        decided_at_s=round(t_end - t_stim, 2), baseline_s=round(t_b1 - t_b0, 2),
        n_baseline_windows=len(b_specs), cumulative=cumulative,
        low_confidence=low, flat_channels=flat,
    )


def extract_features(rec: EEGRecording, eeg_cfg: dict) -> SniffFeatures | WindowFeatures:
    """마커를 보고 프로토콜을 판별한다 (stimulus = 개정, sniff = 구).

    저장된 .npz 를 나중에 분석할 때도 현재 config 가 아니라 녹화 내용이 기준이 되도록 마커로 분기한다.
    """
    labels = {m.label for m in rec.markers}
    if "stimulus" in labels:
        return extract_window_features(rec, eeg_cfg)
    if "sniff" in labels:
        return extract_sniff_features(rec, eeg_cfg)
    raise ValueError("stimulus 또는 sniff 마커가 없습니다")
