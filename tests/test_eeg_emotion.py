import numpy as np
import pytest

from luvfume.config import load_config
from luvfume.eeg.features import SniffFeatures, WindowFeatures, extract_features
from luvfume.eeg.recorder import simulate_recording
from luvfume.eeg.types import EEGRecording
from luvfume.emotion import analyze, classify


@pytest.fixture(scope="module")
def cfg():
    """개정 프로토콜 (stimulus): 가변 기준선 + 단일 자극 + 롤링 윈도우 누적 평균."""
    return load_config()


@pytest.fixture(scope="module")
def cfg_sniff():
    """구 프로토콜 (sniff): 고정 기준선 + 시향 n회 에폭 평균. 회귀 비교용."""
    return load_config(overrides={"eeg": {"protocol": {"mode": "sniff"}}})


# --------------------------------------------------------------- 녹화 / 마커
def test_recording_roundtrip(tmp_path, cfg):
    rec = simulate_recording(cfg, 0.5, 0.2)
    rec.save(tmp_path / "r.npz")
    back = EEGRecording.load(tmp_path / "r.npz")
    assert back.channels == rec.channels
    assert np.allclose(back.data, rec.data)
    labels = [m.label for m in back.markers]
    assert labels == ["signal_ok", "baseline_start", "stimulus", "baseline_end", "decided"]


def test_stimulus_and_baseline_end_share_time(cfg):
    """기준선은 자극 직전까지여야 한다 (두 마커가 같은 시각)."""
    rec = simulate_recording(cfg, 0.0, 0.0)
    t = {m.label: m.t for m in rec.markers}
    assert t["stimulus"] == t["baseline_end"]
    assert t["baseline_start"] == pytest.approx(cfg["eeg"]["protocol"]["baseline_discard_s"], abs=0.01)


def test_sniff_recording_roundtrip(cfg_sniff):
    rec = simulate_recording(cfg_sniff, 0.5, 0.2)
    assert [m.label for m in rec.markers].count("sniff") == cfg_sniff["eeg"]["protocol"]["n_sniffs"]


# --------------------------------------------------------------- 특징 추출
def test_dispatch_by_marker(cfg, cfg_sniff):
    """저장된 녹화의 마커로 프로토콜을 판별한다 (config 가 아니라)."""
    assert isinstance(extract_features(simulate_recording(cfg, 0.0, 0.0), cfg["eeg"]), WindowFeatures)
    assert isinstance(extract_features(simulate_recording(cfg_sniff, 0.0, 0.0), cfg_sniff["eeg"]),
                      SniffFeatures)


def test_window_counts(cfg):
    """윈도우 개수가 length_s / hop_s / decide_after_s 에서 계산한 값과 맞는지."""
    p, w = cfg["eeg"]["protocol"], cfg["eeg"]["window"]
    f = extract_features(simulate_recording(cfg, 0.0, 0.0), cfg["eeg"])
    expected = int((p["decide_after_s"] - w["length_s"]) // w["hop_s"]) + 1
    assert f.n_windows + f.n_rejected == expected
    base_expected = int((p["baseline_min_s"] - w["length_s"]) // w["hop_s"]) + 1
    assert f.n_baseline_windows == base_expected
    assert f.baseline_s == pytest.approx(p["baseline_min_s"], abs=0.01)
    assert f.decided_at_s == pytest.approx(p["decide_after_s"], abs=0.01)


def test_features_shape(cfg):
    f = extract_features(simulate_recording(cfg, 0.0, 0.0), cfg["eeg"])
    assert set(f.z) >= {"faa", "beta_alpha"}
    assert set(f.alpha_ln) == {"AF7", "AF8"}
    assert not f.low_confidence


def test_cumulative_tracks_running_mean(cfg):
    """누적 평균 추이의 마지막 값이 최종 지표와 같아야 한다."""
    f = extract_features(simulate_recording(cfg, 0.6, 0.3), cfg["eeg"])
    assert len(f.cumulative) == f.n_windows
    assert [c["n"] for c in f.cumulative] == list(range(1, f.n_windows + 1))
    assert f.cumulative[-1]["faa"] == pytest.approx(f.faa, abs=1e-4)
    assert f.cumulative[-1]["beta_alpha"] == pytest.approx(f.beta_alpha, abs=1e-4)
    assert f.cumulative[-1]["t"] == pytest.approx(f.decided_at_s, abs=0.01)


def test_low_confidence_when_window_too_short(cfg):
    """확정 시점을 너무 당기면 유효 윈도우가 모자라 low_confidence 가 선다."""
    short = load_config(overrides={"eeg": {"protocol": {"mode": "stimulus", "decide_after_s": 3.0}}})
    f = extract_features(simulate_recording(short, 0.0, 0.0), short["eeg"])
    assert f.n_windows < short["eeg"]["window"]["min_windows"]
    assert f.low_confidence


def test_sniff_features_shape(cfg_sniff):
    f = extract_features(simulate_recording(cfg_sniff, 0.0, 0.0), cfg_sniff["eeg"])
    assert f.n_trials + f.n_rejected == cfg_sniff["eeg"]["protocol"]["n_sniffs"]
    assert set(f.z) >= {"faa", "p300", "beta_alpha"}
    assert set(f.alpha_ln) == {"AF7", "AF8"}
    assert 0.25 <= f.p300_latency_s <= 0.60


# --------------------------------------------------------------- 방향 복원
@pytest.mark.parametrize("seed", range(3))
def test_arousal_direction(cfg, seed):
    """합성 arousal 부호가 beta/alpha 기반 arousal 로 복원되는지."""
    hi = analyze(extract_features(simulate_recording(cfg, 0.0, +1.0, seed), cfg["eeg"]), cfg)
    lo = analyze(extract_features(simulate_recording(cfg, 0.0, -1.0, seed), cfg["eeg"]), cfg)
    assert hi.arousal > lo.arousal


@pytest.mark.parametrize("seed", range(4))
def test_valence_direction(cfg, seed):
    """합성 valence 부호가 FA 와 감정 valence 부호로 복원되는지."""
    pos = analyze(extract_features(simulate_recording(cfg, +1.0, 0.0, seed), cfg["eeg"]), cfg)
    neg = analyze(extract_features(simulate_recording(cfg, -1.0, 0.0, seed), cfg["eeg"]), cfg)
    assert pos.valence > neg.valence


@pytest.mark.parametrize("seed", range(3))
def test_sniff_arousal_direction(cfg_sniff, seed):
    hi = analyze(extract_features(simulate_recording(cfg_sniff, 0.0, +1.0, seed), cfg_sniff["eeg"]), cfg_sniff)
    lo = analyze(extract_features(simulate_recording(cfg_sniff, 0.0, -1.0, seed), cfg_sniff["eeg"]), cfg_sniff)
    assert hi.arousal > lo.arousal


@pytest.mark.parametrize("seed", range(4))
def test_sniff_valence_direction(cfg_sniff, seed):
    pos = analyze(extract_features(simulate_recording(cfg_sniff, +1.0, 0.0, seed), cfg_sniff["eeg"]), cfg_sniff)
    neg = analyze(extract_features(simulate_recording(cfg_sniff, -1.0, 0.0, seed), cfg_sniff["eeg"]), cfg_sniff)
    assert pos.valence > neg.valence


def test_p300_detected(cfg_sniff):
    """합성 P300(400 ms) 은 기준선 대비 양의 z 를 가져야 한다 (구 프로토콜 회귀)."""
    f = extract_features(simulate_recording(cfg_sniff, 0.0, 0.8, seed=3), cfg_sniff["eeg"])
    assert f.z["p300"] > 2
    assert 0.3 <= f.p300_latency_s <= 0.5


def test_classify_quadrants():
    assert classify(0.0, 0.0).label == "neutral"
    assert classify(0.6, 0.6).label == "joy"
    assert classify(-0.6, -0.6).label == "melancholy"
    assert classify(0.6, -0.6).label == "calm"


# --------------------------------------------------------------- mindroom 측정 (계약 7.1)
from luvfume.eeg.features import _se_z  # noqa: E402
from luvfume.eeg.sources import BrainFlowSource, SyntheticSource  # noqa: E402
from luvfume.eeg.types import Marker  # noqa: E402
from luvfume.emotion import QUADRANTS, classify_quadrant  # noqa: E402

MR_PROTOCOL = {"stimulus_skip_s": 1.5, "decide_after_s": 4.5, "baseline_use_last_s": 30}
MR_WINDOW = {"length_s": 2.0, "hop_s": 0.5, "min_windows": 3}


@pytest.fixture(scope="module")
def cfg_mr():
    """mindroom 측정: 자극 후 1.5 s 제외, 3 s 측정 -> 윈도우 3개 (1.5 / 2.0 / 2.5 시작)."""
    return load_config(overrides={"eeg": {"protocol": MR_PROTOCOL, "window": MR_WINDOW}})


def test_mindroom_windows(cfg_mr):
    f = extract_features(simulate_recording(cfg_mr, 0.3, 0.3), cfg_mr["eeg"])
    assert f.n_windows == 3 and not f.low_confidence
    assert f.decided_at_s == pytest.approx(4.5)
    assert [c["t"] for c in f.cumulative] == [3.5, 4.0, 4.5]     # 자극 기준 윈도우 끝 시각


def _with_markers(rec, markers):
    return EEGRecording(rec.data, rec.fs, rec.channels, [Marker(t, lab) for t, lab in markers], rec.meta)


def test_last_baseline_start_and_use_last(cfg_mr):
    rec = simulate_recording(cfg_mr, 0.0, 0.0)                    # 2 s 폐기 + 15 s 기준선 + 4.5 s
    t_stim = next(m.t for m in rec.markers if m.label == "stimulus")
    marks = [(1.0, "baseline_start"), (7.0, "baseline_start"), (t_stim, "baseline_end"), (t_stim, "stimulus")]
    no_limit = load_config(overrides={"eeg": {"protocol": {**MR_PROTOCOL, "baseline_use_last_s": None},
                                              "window": MR_WINDOW}})
    f = extract_features(_with_markers(rec, marks), no_limit["eeg"])
    assert f.baseline_s == pytest.approx(t_stim - 7.0)          # 마지막 baseline_start 기준
    short = load_config(overrides={"eeg": {"protocol": {**MR_PROTOCOL, "baseline_use_last_s": 5.0},
                                           "window": MR_WINDOW}})
    f = extract_features(_with_markers(rec, marks), short["eeg"])
    assert f.baseline_s == pytest.approx(5.0)


def test_nan_window_rejected(cfg_mr):
    rec = simulate_recording(cfg_mr, 0.0, 0.0)
    t_stim = next(m.t for m in rec.markers if m.label == "stimulus")
    i = int((t_stim + 4.2) * rec.fs)                              # 마지막 윈도우(2.5~4.5)에만 걸림
    rec.data[1, i] = np.nan
    f = extract_features(rec, cfg_mr["eeg"])
    assert f.n_windows == 2 and f.n_rejected == 1
    assert f.low_confidence and all(np.isfinite(v) for v in f.z.values())


def test_all_artifact_no_exception(cfg_mr):
    rec = simulate_recording(cfg_mr, 0.0, 0.0)
    i0 = next(int(m.t * rec.fs) for m in rec.markers if m.label == "stimulus")
    rec.data[:, i0:] += 500 * np.sin(np.arange(rec.data.shape[1] - i0) / 30)
    f = extract_features(rec, cfg_mr["eeg"])
    assert f.n_windows == 0 and f.z == {} and f.low_confidence


def test_all_zero_input_is_low_confidence(cfg_mr):
    rec = simulate_recording(cfg_mr, 0.0, 0.0)
    rec.data[:] = 0.0
    f = extract_features(rec, cfg_mr["eeg"])
    assert f.low_confidence and set(f.flat_channels) == {"AF7", "AF8"}


def test_flat_frontal_channel_is_low_confidence(cfg_mr):
    rec = simulate_recording(cfg_mr, 0.5, 0.5)
    rec.data[rec.channels.index("AF7")] = 3.0                     # 접촉 불량 (DC 만)
    f = extract_features(rec, cfg_mr["eeg"])
    assert f.low_confidence and f.flat_channels == ["AF7"]


def test_se_z_rules():
    assert _se_z({"x": 1.0}, {"x": np.array([0.0, 1.0, 2.0])}, k_eff=1) == {}     # 기준선 표본 < 4
    z = _se_z({"x": 1e6}, {"x": np.array([0.0, 1.0, 2.0, 1.0])}, k_eff=3)
    assert z["x"] == 6.0                                                          # ±6 클립
    base = np.array([0.0, 1.0, 2.0, 1.0, 0.0, 2.0])
    z = _se_z({"x": 2.0}, {"x": base}, k_eff=4)
    assert z["x"] == pytest.approx((2.0 - base.mean()) / (base.std(ddof=1) / 2))


def test_null_z_is_tame(cfg_mr):
    """자극 효과가 없으면 z 가 폭주하지 않는다 (예전 부트스트랩은 std 2.3~2.8, 최악 ~5e7)."""
    feats = [extract_features(simulate_recording(cfg_mr, 0.0, 0.0, seed=s), cfg_mr["eeg"]) for s in range(16)]
    zs = np.array([[f.z["faa"], f.z["beta_alpha"]] for f in feats])
    assert np.abs(zs).max() <= 6.0
    assert zs.std(axis=0).max() < 1.8


def test_quadrants():
    assert QUADRANTS == {"flutter": "설렘", "comfort": "편안함", "clarity": "또렷함", "calm": "차분함"}
    assert classify_quadrant(0.0, 0.0) == "flutter"
    assert classify_quadrant(0.5, -0.1) == "comfort"
    assert classify_quadrant(-0.5, 0.1) == "clarity"
    assert classify_quadrant(-0.5, -0.1) == "calm"


def test_synthetic_source_session_api():
    s = SyntheticSource(256, valence=0.9, arousal=0.9, seed=1, realtime=False)
    s.generate(256)
    assert s.source_time() == pytest.approx(1.0)
    s.notify_marker(s.source_time(), "stimulus")
    s.reset(-0.5, 0.2, seed=7)
    assert s._events == [] and (s.valence, s.arousal) == (-0.5, 0.2)
    assert s.source_time() == pytest.approx(1.0)                  # 소스 시계는 유지
    s.set_state(0.1, -0.1)
    assert (s.valence, s.arousal) == (0.1, -0.1)


def test_synthetic_realism_blinks():
    x = SyntheticSource(256, seed=0, realtime=False, realism=True).generate(256 * 60)
    af7, tp9 = x[1], x[0]
    assert np.ptp(af7) > 80 and np.ptp(af7) > 2 * np.ptp(tp9)     # 전두 채널에만 큰 눈깜빡임


def test_brainflow_start_releases_on_failure():
    calls = []

    class Board:
        def prepare_session(self):
            calls.append("prepare")

        def start_stream(self, n):
            raise RuntimeError("stream failed")

        def release_session(self):
            calls.append("release")

    src = BrainFlowSource.__new__(BrainFlowSource)             # brainflow 미설치 환경: 생성자 우회
    src.board = Board()
    with pytest.raises(RuntimeError, match="stream failed"):
        src.start()
    assert calls == ["prepare", "release"]
