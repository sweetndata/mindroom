"""mindroom.eeg_hub: 연속 수집 + 합성 폴백. 실시간으로 돌므로 테스트마다 수 초 이내.

실제 장비·네트워크 없음. 실 소스는 가짜 source_factory 로 흉내낸다.
"""
import threading
import time

import numpy as np
import pytest

from luvfume.config import load_config
from luvfume.eeg.sources import EEGSource
from mindroom.eeg_hub import EEGHub
from mindroom.metrics import METRICS


def _cfg(source="synthetic", **eeg):
    m = {"connect_timeout_s": 1.0, "stall_timeout_s": 0.4}
    m.update(eeg)
    return load_config(overrides={"eeg": {"source": source}, "mindroom": {"eeg": m}})


def _wait(pred, timeout=2.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class FakeSource(EEGSource):
    """실 장비 흉내: 벽시계에 맞춰 표본을 내준다."""

    def __init__(self, *, block: threading.Event | None = None, fail: bool = False,
                 nan: bool = False, stall_after: float | None = None, rate: float = 1.0):
        self.fs = 256
        self.channels = ["TP9", "AF7", "AF8", "TP10"]
        self.block, self.fail, self.nan, self.stall_after = block, fail, nan, stall_after
        self.rate = rate                                   # 1 보다 작으면 표본을 그만큼만 보낸다 (손실 흉내)
        self.rng = np.random.default_rng(0)
        self.stopped = False

    def start(self):
        if self.block is not None:
            self.block.wait(5.0)
        if self.fail:
            raise RuntimeError("no device")
        self.t0, self.n = time.perf_counter(), 0

    def read(self):
        el = time.perf_counter() - self.t0
        if self.stall_after is not None and el > self.stall_after:
            return np.zeros((4, 0))
        due = int(el * self.fs * self.rate)
        n, self.n = due - self.n, due
        x = self.rng.normal(0, 8, (4, n))
        if self.nan and n:
            x[1, ::7] = np.nan
            x[2, 0] = np.inf
        return x

    def stop(self):
        self.stopped = True


@pytest.fixture
def hubs():
    made = []
    yield made
    for h in made:
        h.stop()


def _hub(hubs, cfg, factory=None):
    h = EEGHub(cfg, factory)
    hubs.append(h)
    return h


def test_sim_clock_follows_wall(hubs):
    hub = _hub(hubs, _cfg())
    hub.start()
    hub.start()                                    # 멱등
    hub.begin_session()
    t0 = time.perf_counter()
    time.sleep(0.6)
    assert hub.origin == "sim" and hub.alive()
    assert hub.now() == pytest.approx(time.perf_counter() - t0, abs=0.15)


def test_two_sessions_second_baseline_clean(hubs):
    hub = _hub(hubs, _cfg())
    hub.start()
    hub.begin_session()
    time.sleep(0.3)
    hub.mark("baseline_start")
    hub.mark("stimulus")
    assert _wait(lambda: hub._src._events != [])           # 합성 소스에 자극이 전달됨
    time.sleep(0.3)
    hub.begin_session()                                     # 두 번째 세션
    assert hub.markers() == []
    assert _wait(lambda: hub._src._events == [])            # 첫 세션의 자극 효과가 남지 않는다
    time.sleep(0.4)
    rec = hub.recording()
    assert rec.markers == [] and 0.2 < rec.duration < 0.8
    assert np.isfinite(rec.data).all()


def test_inject_drop_keeps_clock_and_reconnects(hubs):
    hub = _hub(hubs, _cfg())
    hub.start()
    hub.begin_session()
    time.sleep(0.4)
    hub.mark("baseline_start")
    before, t_wall = hub.now(), time.perf_counter()
    hub.inject_drop()
    assert hub.origin == "sim_fallback" and hub.fallback_reason == "injected"
    time.sleep(0.5)
    gained = hub.now() - before
    assert gained == pytest.approx(time.perf_counter() - t_wall, abs=0.15)   # 표본 시계가 끊기지 않음
    assert [m.label for m in hub.markers()] == ["baseline_start"]
    assert hub.origin == "sim_fallback"                      # begin_session 전에는 재연결하지 않는다
    hub.begin_session()
    assert _wait(lambda: hub.origin == "sim")                # 다음 세션에서 원래 origin 으로
    assert hub.stats()["switches"] >= 2


def test_real_source_nan_replaced(hubs):
    hub = _hub(hubs, _cfg("brainflow"), lambda: FakeSource(nan=True))
    hub.start()
    assert _wait(lambda: hub.origin == "real")
    hub.begin_session()
    time.sleep(0.4)
    rec = hub.recording()
    assert rec.data.shape[1] > 0 and np.isfinite(rec.data).all()
    assert hub.stats()["nonfinite"] > 0 and rec.meta["nonfinite"] > 0
    q = hub.quality()
    assert set(q) == {"ok", "channels", "origin", "fallback_reason", "degraded"}
    assert set(q["channels"]) == {"TP9", "AF7", "AF8", "TP10"}
    total = hub.stats()["nonfinite_total"]
    hub.begin_session()                                       # 세션마다 0 부터
    assert hub.stats()["nonfinite"] < 50 and hub.stats()["nonfinite_total"] >= total


def test_nonfinite_resets_per_session(hubs):
    hub = _hub(hubs, _cfg("brainflow"), lambda: FakeSource(nan=True))
    hub.start()
    assert _wait(lambda: hub.origin == "real")
    hub.begin_session()
    time.sleep(0.3)
    first = hub.stats()["nonfinite_total"]
    with hub._lock:                      # 허브 스레드가 끼어들지 못하게 한 뒤 리셋을 확인
        hub.begin_session()
        assert hub.stats()["nonfinite"] == 0 and hub.recording().meta["nonfinite"] == 0
    assert first > 0 and hub.stats()["nonfinite_total"] >= first


def test_rate_ratio_detects_sample_loss(hubs):
    full = _hub(hubs, _cfg("brainflow"), lambda: FakeSource())
    half = _hub(hubs, _cfg("brainflow"), lambda: FakeSource(rate=0.5))
    for h in (full, half):
        h.start()
    assert _wait(lambda: full.origin == "real" and half.origin == "real")
    assert half.stats()["rate_ratio"] is None                 # 받은 지 1 s 전에는 판단하지 않는다
    time.sleep(1.6)
    rf, rh = full.stats()["rate_ratio"], half.stats()["rate_ratio"]
    assert rf == pytest.approx(1.0, abs=0.12)
    assert rh == pytest.approx(0.5, abs=0.12)
    assert full.quality()["degraded"] is False
    qh = half.quality()
    assert qh["degraded"] is True and "ok" in qh               # ok 는 그대로 (별개 필드)
    sim = _hub(hubs, _cfg())
    sim.start()
    assert _wait(lambda: sim.stats()["samples"] > 0)
    assert sim.stats()["rate_ratio"] is None and sim.quality()["degraded"] is False


def test_hung_connect_never_overlaps(hubs):
    gate = threading.Event()
    made = []

    def factory():
        s = FakeSource(block=gate)
        made.append(s)
        return s

    hub = _hub(hubs, _cfg("brainflow", connect_timeout_s=0.2), factory)
    try:
        hub.start()
        assert _wait(lambda: hub.fallback_reason == "connect_timeout")
        for _ in range(10):
            hub.begin_session()
            time.sleep(0.15)
            assert hub.stats()["connect_thread_alive"]
            assert len(made) == 1                              # 막힌 시도가 살아 있는 동안 새 시도 없음
        assert hub.origin == "sim_fallback"
    finally:
        gate.set()
    # 막힌 start() 가 풀리면 그 시도는 버려지고 스레드가 끝난 뒤 다음 시도가 연결된다
    assert _wait(lambda: not hub.stats()["connect_thread_alive"] or hub.origin == "real", timeout=3.0)
    hub.begin_session()
    assert _wait(lambda: hub.origin == "real", timeout=3.0)
    assert len(made) == 2


def test_failing_source_switches_to_sim(hubs):
    hub = _hub(hubs, _cfg("brainflow"), lambda: FakeSource(fail=True))
    hub.start()
    hub.begin_session()
    assert _wait(lambda: "no device" in (hub.fallback_reason or ""))
    assert hub.origin == "sim_fallback"
    t = hub.now()
    time.sleep(0.3)
    assert hub.now() > t                                      # 합성 표본으로 계속 진행


def test_stall_switches_and_clock_continues(hubs):
    hub = _hub(hubs, _cfg("brainflow"), lambda: FakeSource(stall_after=0.3))
    hub.start()
    assert _wait(lambda: hub.origin == "real")
    hub.begin_session()
    t_wall = time.perf_counter()
    assert _wait(lambda: hub.fallback_reason == "stall", timeout=2.0)
    assert hub.origin == "sim_fallback"
    time.sleep(0.3)
    # 끊긴 동안의 공백을 합성 표본이 메워 표본 시계가 벽시계를 따라간다
    assert hub.now() == pytest.approx(time.perf_counter() - t_wall, abs=0.2)


def test_mark_fast_while_source_start_blocks(hubs):
    gate = threading.Event()
    hub = _hub(hubs, _cfg("brainflow", connect_timeout_s=10.0), lambda: FakeSource(block=gate))
    try:
        hub.start()
        hub.begin_session()
        time.sleep(0.2)
        t = time.perf_counter()
        hub.mark("baseline_start")
        assert time.perf_counter() - t < 0.05
        assert hub.origin == "sim_fallback" and hub.now() > 0      # 연결되는 동안 합성으로 살아 있다
    finally:
        gate.set()


def test_inject_drop_right_after_start_sticks(hubs):
    hub = _hub(hubs, _cfg("brainflow"), lambda: FakeSource())
    hub.start()
    hub.inject_drop()
    time.sleep(0.6)
    assert hub.origin == "sim_fallback" and hub.fallback_reason == "injected"


def test_live_frame_metrics(hubs):
    hub = _hub(hubs, _cfg())
    hub.start()
    hub.begin_session()
    hub.mark("baseline_start")
    time.sleep(3.2)
    assert not hub._scaler.has_baseline
    hub.set_baseline_now()
    assert hub._scaler.has_baseline                              # 모든 윈도우가 버려졌다면 여기서 실패
    assert hub.baseline_seconds() == pytest.approx(3.2, abs=0.3)
    f = hub.live_frame()
    assert set(f) == {"t", "origin", "wave", "bands", "metrics", "quality"}
    assert set(f["metrics"]) == set(METRICS)
    assert all(isinstance(v, int) and 0 <= v <= 100 for v in f["metrics"].values())
    assert f["wave"]["fs"] == 64 and set(f["wave"]["channels"]) == set(hub.channels)
    assert 0 < len(f["wave"]["channels"]["AF7"]) <= 2 * 64
    assert sum(f["bands"].values()) == pytest.approx(1.0, abs=0.01)
    time.sleep(0.1)
    g = hub.live_frame()
    assert len(g["wave"]["channels"]["AF7"]) <= 16              # 지난 호출 이후 구간만


def test_ring_buffer_shifts_markers(hubs):
    hub = _hub(hubs, _cfg(ring_minutes=0.01))                      # 0.6 s
    hub.start()
    hub.begin_session()
    hub.mark("early")
    time.sleep(1.1)
    t_c = hub.mark("late")
    time.sleep(0.2)
    rec = hub.recording()
    assert rec.meta["dropped_s"] > 0
    assert rec.duration < 0.8
    assert [m.label for m in rec.markers] == ["late"]
    assert rec.markers[0].t == pytest.approx(t_c - rec.meta["dropped_s"])
