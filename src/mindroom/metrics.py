"""실시간 지표 6개 (비주얼라이저 · 광고 반응 · 카드).

전두 AF7/AF8 평균 대역 파워 θ(4-8) α(8-13) β(13-30) 로 만든 로그 비율 지표다.
값은 같은 사람의 기준선 대비로 0~100 에 놓는다 (50 = 평소, 1 표준편차 = 15).

  focus    = ln β − ln θ             집중
  arousal  = ln β − ln α             각성
  relax    = ln α − ln(θ + α + β)    이완
  valence  = ln α(AF8) − ln α(AF7)   긍정 (전두 알파 비대칭)
  drowsy   = ln(θ + α) − ln β        졸림
  interest = ln β − ln(α + θ)        흥미

해석 주의: 상용 기기의 '집중도' 같은 이름을 빌렸을 뿐 임상적으로 검증된 척도가 아니다.
화면 연출과 상대 비교(광고 구간 대 기준선)에만 쓴다.
"""
from __future__ import annotations

import time
from collections import deque

import numpy as np
from scipy import signal

from luvfume.eeg.features import band_power
from luvfume.eeg.preprocess import filter_continuous
from luvfume.eeg.types import EEGRecording

METRICS: dict[str, str] = {"focus": "집중", "arousal": "각성", "relax": "이완", "valence": "긍정",
                           "drowsy": "졸림", "interest": "흥미"}

_EPS = 1e-12
DELTA_BAND = (1.0, 4.0)
MOVING_WINDOW_S = 60.0       # 기준선이 없을 때 쓰는 이동 통계 구간


def _front(seg: np.ndarray, channels: list[str], fcfg: dict) -> tuple[int, int, np.ndarray]:
    L, R = channels.index(fcfg["fa_left"]), channels.index(fcfg["fa_right"])
    x = np.asarray(seg, dtype=float)
    x = np.where(np.isfinite(x), x, 0.0)
    if x.shape[-1] >= 4:
        x = signal.detrend(x, axis=-1)      # 느린 드리프트가 저주파 대역으로 새지 않게
    return L, R, x


def raw_indices(seg: np.ndarray, fs: float, channels: list[str], fcfg: dict) -> dict[str, float]:
    """seg (n_ch, n) µV -> 6지표 원값(로그 비율)."""
    L, R, x = _front(seg, channels, fcfg)
    th = band_power(x[[L, R]], fs, tuple(fcfg["theta_band"]))
    al = band_power(x[[L, R]], fs, tuple(fcfg["alpha_band"]))
    be = band_power(x[[L, R]], fs, tuple(fcfg["beta_band"]))
    t, a, b = float(th.mean()), float(al.mean()), float(be.mean())
    ln = np.log
    return {
        "focus": float(ln(b + _EPS) - ln(t + _EPS)),
        "arousal": float(ln(b + _EPS) - ln(a + _EPS)),
        "relax": float(ln(a + _EPS) - ln(t + a + b + _EPS)),
        "valence": float(ln(al[1] + _EPS) - ln(al[0] + _EPS)),
        "drowsy": float(ln(t + a + _EPS) - ln(b + _EPS)),
        "interest": float(ln(b + _EPS) - ln(a + t + _EPS)),
    }


def rel_bands(seg: np.ndarray, fs: float, channels: list[str], fcfg: dict) -> dict[str, float]:
    """delta(1-4) / theta / alpha / beta 의 전두 평균 상대 파워 (합 1)."""
    L, R, x = _front(seg, channels, fcfg)
    bands = {"delta": DELTA_BAND, "theta": tuple(fcfg["theta_band"]),
             "alpha": tuple(fcfg["alpha_band"]), "beta": tuple(fcfg["beta_band"])}
    p = {k: float(band_power(x[[L, R]], fs, b).mean()) for k, b in bands.items()}
    total = sum(p.values())
    if not np.isfinite(total) or total <= 0:
        return dict.fromkeys(bands, 0.25)
    return {k: v / total for k, v in p.items()}


class LiveScaler:
    """원값 -> 0~100. 기준선이 있으면 50 + 15·z, 없으면 최근 60 s 이동 통계로."""

    def __init__(self) -> None:
        self._base: dict[str, tuple[float, float]] | None = None
        self._hist: deque[tuple[float, dict[str, float]]] = deque()

    def set_baseline(self, samples: list[dict[str, float]]) -> None:
        """지표별 평균·표준편차. 표본이 2개 미만이면 기준선을 바꾸지 않는다."""
        if len(samples) < 2:
            return
        base = {}
        for k in METRICS:
            arr = np.array([s[k] for s in samples if k in s and np.isfinite(s[k])], dtype=float)
            if len(arr) >= 2:
                base[k] = (float(arr.mean()), float(arr.std(ddof=1)))
        if base:
            self._base = base

    @property
    def has_baseline(self) -> bool:
        return self._base is not None

    def scale(self, raw: dict[str, float]) -> dict[str, int]:
        now = time.monotonic()
        self._hist.append((now, raw))
        while self._hist and now - self._hist[0][0] > MOVING_WINDOW_S:
            self._hist.popleft()
        ref = self._base
        if ref is None and len(self._hist) >= 2:
            ref = {}
            for k in METRICS:
                arr = np.array([h[k] for _, h in self._hist if k in h and np.isfinite(h[k])], dtype=float)
                if len(arr) >= 2:
                    ref[k] = (float(arr.mean()), float(arr.std(ddof=1)))
        out = {}
        for k in METRICS:
            v = raw.get(k)
            if ref is None or k not in ref or v is None or not np.isfinite(v):
                out[k] = 50
                continue
            mu, sd = ref[k]
            z = (v - mu) / (sd + 1e-9)
            out[k] = int(round(float(np.clip(50 + 15 * z, 0, 100))))
        return out


def _window_raws(data: np.ndarray, fs: float, channels: list[str], fcfg: dict, t0: float, t1: float,
                 reject_uv: float, length_s: float = 2.0, hop_s: float = 1.0):
    """[t0, t1] 을 length_s / hop_s 로 잘라 (onset, raw | None). 피크-피크 reject_uv 초과는 None."""
    n_len = int(round(length_s * fs))
    out = []
    t = t0
    while t + length_s <= t1 + 1e-9:
        i0 = int(round(t * fs))
        seg = data[:, i0: i0 + n_len]
        if seg.shape[1] == n_len:
            ok = bool(np.isfinite(seg).all()) and float(np.ptp(seg, axis=-1).max()) < reject_uv
            out.append((t, raw_indices(seg, fs, channels, fcfg) if ok else None))
        t += hop_s
    return out


def segment_report(rec: EEGRecording, t0: float, t1: float, eeg_cfg: dict,
                   baseline: tuple[float, float] | None) -> dict:
    """[t0, t1] 구간의 6지표 (2 s 윈도우 1 s 홉). 값은 0~100 (기준선 대비, 기준선이 없으면 구간 자체 대비).

    반환: {"duration_s", "per_second": [{"t", focus..interest}], "mean": {..}, "peak": {metric: {"t","value"}},
           "trend": {metric: slope_per_min}, "valid_ratio"}
    reject_uv(150 µV) 를 넘는 윈도우는 빼고 valid_ratio 에 반영한다.
    """
    fs, fcfg = rec.fs, eeg_cfg["features"]
    reject_uv = float(eeg_cfg["preprocess"]["reject_uv"])
    pp = eeg_cfg["preprocess"]
    data = np.where(np.isfinite(rec.data), rec.data, 0.0)
    data = filter_continuous(data, fs, pp.get("notch_hz"), tuple(pp["bandpass"]))
    t0, t1 = max(0.0, float(t0)), min(float(t1), rec.duration)

    wins = _window_raws(data, fs, rec.channels, fcfg, t0, t1, reject_uv)
    valid = [(t, r) for t, r in wins if r is not None]
    scaler = LiveScaler()
    if baseline is not None:
        b0, b1 = max(0.0, baseline[0]), min(baseline[1], rec.duration)
        scaler.set_baseline([r for _, r in _window_raws(data, fs, rec.channels, fcfg, b0, b1, reject_uv) if r])
    if not scaler.has_baseline:
        scaler.set_baseline([r for _, r in valid])

    per_second = [{"t": round(t - t0, 2), **scaler.scale(r)} for t, r in valid]
    mean, peak, trend = {}, {}, {}
    for k in METRICS:
        vals = np.array([p[k] for p in per_second], dtype=float)
        ts = np.array([p["t"] for p in per_second], dtype=float)
        if len(vals):
            mean[k] = round(float(vals.mean()), 1)
            j = int(vals.argmax())
            peak[k] = {"t": float(ts[j]), "value": int(vals[j])}
        else:
            mean[k] = 50.0
            peak[k] = {"t": 0.0, "value": 50}
        trend[k] = round(float(np.polyfit(ts, vals, 1)[0] * 60.0), 2) if len(vals) >= 2 else 0.0
    return {
        "duration_s": round(max(0.0, t1 - t0), 2),
        "per_second": per_second,
        "mean": mean,
        "peak": peak,
        "trend": trend,
        "valid_ratio": round(len(valid) / len(wins), 3) if wins else 0.0,
    }
