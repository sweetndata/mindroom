"""mindroom.metrics: 실시간 6지표 (네트워크·디스크 없음)."""
import numpy as np
import pytest

from luvfume.config import load_config
from luvfume.eeg.recorder import simulate_recording
from mindroom.metrics import METRICS, LiveScaler, raw_indices, rel_bands, segment_report


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _seg(fs=256, n_s=2.0, alpha_l=10.0, alpha_r=10.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(fs * n_s)) / fs
    x = rng.normal(0, 3, (4, t.size))
    x[1] += alpha_l * np.sin(2 * np.pi * 10 * t)
    x[2] += alpha_r * np.sin(2 * np.pi * 10 * t + 1)
    x[1:3] += 3 * np.sin(2 * np.pi * 20 * t)
    return x


def test_metric_names():
    assert list(METRICS) == ["focus", "arousal", "relax", "valence", "drowsy", "interest"]


def test_raw_indices_and_bands(cfg):
    f = cfg["eeg"]["features"]
    ch = cfg["eeg"]["channels"]
    r = raw_indices(_seg(), 256, ch, f)
    assert set(r) == set(METRICS) and all(np.isfinite(v) for v in r.values())
    # 우측(AF8) 알파가 크면 valence(+)
    assert raw_indices(_seg(alpha_r=20), 256, ch, f)["valence"] > raw_indices(_seg(alpha_l=20), 256, ch, f)["valence"]
    b = rel_bands(_seg(), 256, ch, f)
    assert set(b) == {"delta", "theta", "alpha", "beta"}
    assert sum(b.values()) == pytest.approx(1.0)
    assert max(b, key=b.get) == "alpha"
    # 평평한 입력도 예외 없이
    assert sum(rel_bands(np.zeros((4, 512)), 256, ch, f).values()) == pytest.approx(1.0)


def test_live_scaler():
    s = LiveScaler()
    first = s.scale(dict.fromkeys(METRICS, 1.0))
    assert first == dict.fromkeys(METRICS, 50)          # 기준선도 이력도 없으면 50
    base = [dict.fromkeys(METRICS, v) for v in (0.0, 1.0, 2.0, 1.0, 0.0, 2.0)]
    s.set_baseline(base)
    assert s.scale(dict.fromkeys(METRICS, 1.0)) == dict.fromkeys(METRICS, 50)
    assert s.scale(dict.fromkeys(METRICS, 100.0)) == dict.fromkeys(METRICS, 100)
    assert s.scale(dict.fromkeys(METRICS, -100.0)) == dict.fromkeys(METRICS, 0)
    # 이동 통계 (기준선 없음)
    m = LiveScaler()
    for v in (0.0, 1.0, 2.0):
        out = m.scale(dict.fromkeys(METRICS, v))
    assert all(0 <= x <= 100 for x in out.values()) and out["focus"] > 50


def test_segment_report_shape(cfg):
    rec = simulate_recording(cfg, 0.5, 0.5)
    t = {m.label: m.t for m in rec.markers}
    rep = segment_report(rec, t["stimulus"], rec.duration, cfg["eeg"], baseline=(t["baseline_start"], t["stimulus"]))
    assert set(rep) == {"duration_s", "per_second", "mean", "peak", "trend", "valid_ratio"}
    assert rep["duration_s"] == pytest.approx(rec.duration - t["stimulus"], abs=0.01)
    assert len(rep["per_second"]) >= 5 and rep["valid_ratio"] == 1.0
    for p in rep["per_second"]:
        assert set(p) == {"t", *METRICS}
        assert all(0 <= p[k] <= 100 for k in METRICS)
    assert set(rep["mean"]) == set(METRICS) and set(rep["trend"]) == set(METRICS)
    assert all({"t", "value"} == set(v) for v in rep["peak"].values())


def test_segment_report_rejects_artifacts_and_survives_empty(cfg):
    rec = simulate_recording(cfg, 0.0, 0.0)
    t0 = next(m.t for m in rec.markers if m.label == "stimulus")
    i = int((t0 + 3.2) * rec.fs)
    rec.data[1, i: i + 20] += 400.0          # 눈깜빡임 수준 아티팩트
    rec.data[2, i + 5] = np.nan
    rep = segment_report(rec, t0, rec.duration, cfg["eeg"], baseline=None)
    assert 0 < rep["valid_ratio"] < 1
    empty = segment_report(rec, 0.0, 1.0, cfg["eeg"], baseline=None)   # 2 s 윈도우가 안 들어감
    assert empty["per_second"] == [] and empty["valid_ratio"] == 0.0
    assert set(empty["mean"]) == set(METRICS)
