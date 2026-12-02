"""EEG 허브: 세션과 무관하게 계속 뇌파를 받고, 장비가 없거나 끊기면 합성 뇌파로 이어 간다.

계약: .omc/plans/mindroom-plan.md 7.1.

- 소스를 읽고 버퍼에 쓰는 것은 **허브 스레드뿐**이다. 공개 메서드는 내부 RLock 하나로 스레드 안전.
- 허브 스레드는 source.start/read/stop 을 부르는 동안 락을 쥐지 않는다 (버퍼에 쓸 때만).
- 실 소스 연결·재연결은 보조 스레드에서 한다. 그동안 허브는 합성 표본을 계속 만든다.
- 합성 소스는 항상 realtime=False 로 만들고 벽시계에 맞춰 generate(n) 한다:
    n = floor((지금 − t_anchor)·fs) − (방출 표본 − n_anchor)
  전환 시 t_anchor = 마지막 표본의 벽시계 시각 -> 공백이 메워져 표본 시계가 끊기지 않는다.
- 표본 시계(`now()`) = 세션 시작 이후 받은 표본 수 / fs (벽시계 아님).
"""
from __future__ import annotations

import math
import random
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from luvfume.eeg.preprocess import channel_quality
from luvfume.eeg.sources import EEGSource, SyntheticSource, make_source
from luvfume.eeg.types import EEGRecording, Marker

from .metrics import LiveScaler, raw_indices, rel_bands

LOOP_HZ = 50
WAVE_FS = 64
QUALITY_SECONDS = 5.0
QUALITY_REFRESH_S = 0.5
WAVE_MAX_S = 2.0          # live_frame 사이가 길게 벌어져도 파형은 최근 이만큼만 보낸다
RATE_WINDOW_S = 5.0       # 실 소스 표본 손실 감지: 최근 이만큼 동안 받은 수 / 기대 수
RATE_MIN_SPAN_S = 1.0     # 이보다 짧게 받았으면 비율을 내지 않는다 (None)
RATE_DEGRADED = 0.8       # 이 비율 미만이면 quality()["degraded"]


def _stop_async(src: EEGSource | None) -> None:
    """소스 정리는 막힐 수 있으므로 별도 스레드에서 (실패 무시)."""
    if src is None:
        return

    def run():
        try:
            src.stop()
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=run, name="eeg-src-stop", daemon=True).start()


class EEGHub:
    def __init__(self, cfg: dict, source_factory: Callable[[], EEGSource] | None = None):
        self.cfg = cfg
        e, m = cfg["eeg"], cfg["mindroom"]["eeg"]
        self._e, self._m = e, m
        self._synthetic_cfg = e["source"] == "synthetic"
        if source_factory is None:
            if self._synthetic_cfg:
                source_factory = lambda: make_source(cfg, realtime=False)  # noqa: E731
            else:
                source_factory = lambda: make_source(cfg)  # noqa: E731
        self._factory = source_factory
        self._base_origin = "sim" if self._synthetic_cfg else "real"
        self.origin: str = self._base_origin
        self.fallback_reason: str | None = None
        self.fs: float = float(e["fs"])
        self.channels: list[str] = list(e["channels"])

        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()

        # 활성 소스
        self._src: EEGSource | None = None
        self._src_is_sim = False
        self._initialized = False
        self._epoch = 0                      # 소스 교체·세션 시작마다 증가 -> 이전 소스의 늦은 청크는 버린다
        self._t_anchor = 0.0                 # 합성: 기준 벽시계
        self._n_anchor = 0                   # 합성: 그때까지 방출한 표본 수
        self._last_sample_wall = 0.0         # 버퍼에 들어간 마지막 표본의 벽시계 시각
        self._last_real_wall = 0.0           # 실 소스에서 마지막으로 표본을 받은 시각
        self._pending_reset: tuple[float, float, int] | None = None

        # 재연결 시도 (보조 스레드)
        self._attempt_id = 0
        self._attempt: dict | None = None    # {"id", "t0", "result": (src, chunk) | None, "error": str | None}
        self._attempt_thread: threading.Thread | None = None   # 버린 시도라도 살아 있으면 새 시도를 띄우지 않는다
        self._want_reconnect = False
        self._no_reconnect = False           # inject_drop 후 다음 begin_session 전까지 재연결 금지

        # 세션 버퍼
        self._chunks: list[np.ndarray] = []
        self._buf_n = 0                      # 버퍼 안 표본 수
        self._n_session = 0                  # 세션 시작 이후 받은 표본 수 (버린 것 포함)
        self._dropped_n = 0                  # ring_minutes 를 넘어 앞에서 버린 표본 수
        self._markers: list[Marker] = []
        self._session_gen = 0
        self._last_vals = np.zeros(len(self.channels))
        self._scaler = LiveScaler()

        # live_frame
        self._live_cursor = 0
        self._live_gen = -1
        self._quality_cache: tuple[float, dict] | None = None

        self._stats = {"samples": 0, "nonfinite": 0, "nonfinite_total": 0, "switches": 0}   # nonfinite 는 세션별

        # 실 소스 표본 손실 감지
        self._rate_hist: deque[tuple[float, int]] = deque()   # (받은 벽시계, 표본 수)
        self._rate_t0 = 0.0                                     # 지금 실 소스로 바뀐 시각 (0 = 실 소스 아님)

    # ------------------------------------------------------------------ 수명
    def start(self) -> None:
        """허브 스레드 시작 (멱등). 소스 연결은 스레드 안에서."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_evt.clear()
            self._thread = threading.Thread(target=self._run, name="eeg-hub", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2.0)
        with self._lock:
            src, self._src = self._src, None
            self._initialized = False
            self._attempt_id += 1
            self._attempt = None
            self._epoch += 1
        _stop_async(src)

    def alive(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    # ------------------------------------------------------------------ 세션
    def begin_session(self) -> None:
        """즉시 반환. 버퍼·마커를 비우고, 합성이면 새 상태로 reset(허브 스레드가 적용).
        sim_fallback 이면 허브 스레드가 재연결을 1회 시도한다."""
        with self._lock:
            self._session_gen += 1
            self._epoch += 1
            self._chunks, self._buf_n, self._n_session, self._dropped_n = [], 0, 0, 0
            self._markers = []
            self._scaler = LiveScaler()
            self._quality_cache = None
            self._stats["nonfinite"] = 0
            self._pending_reset = (random.uniform(-1, 1), random.uniform(-1, 1), random.randrange(2**31))
            self._no_reconnect = False
            if self.origin == "sim_fallback" and self._attempt is None:
                self._want_reconnect = True

    def now(self) -> float:
        with self._lock:
            return self._n_session / self.fs

    def mark(self, label: str) -> float:
        """소스를 읽지 않는다. 현재 표본 시계를 마커로 기록하고 돌려준다."""
        with self._lock:
            t = self._n_session / self.fs
            self._markers.append(Marker(t, label))
            if label == "stimulus" and self._src_is_sim and isinstance(self._src, SyntheticSource):
                self._src.notify_marker(self._src.source_time(), "stimulus")
            return t

    def markers(self) -> list[Marker]:
        with self._lock:
            return [Marker(m.t, m.label) for m in self._markers]

    def baseline_seconds(self) -> float:
        with self._lock:
            t0 = self._last_marker("baseline_start")
            return 0.0 if t0 is None else max(0.0, self._n_session / self.fs - t0)

    def set_baseline_now(self) -> None:
        """[max(baseline_start, now − baseline_use_last_s), now] 를 2 s/1 s 윈도우로 잘라 실시간 지표 기준선으로."""
        with self._lock:
            t1 = self._n_session / self.fs
            b0 = self._last_marker("baseline_start")
            use_last = float(self._m.get("baseline_use_last_s") or 0.0)
            t0 = max(b0 if b0 is not None else 0.0, t1 - use_last if use_last else 0.0)
            data, offset_s = self._range_locked(t0, t1)
            scaler = self._scaler
        fcfg = self._e["features"]
        reject_uv = float(self._e["preprocess"]["reject_uv"])
        n_len, n_hop = int(round(2.0 * self.fs)), int(round(1.0 * self.fs))
        raws = []
        for i0 in range(0, data.shape[1] - n_len + 1, n_hop):
            seg = data[:, i0: i0 + n_len]
            seg = seg - seg.mean(axis=1, keepdims=True)
            if float(np.ptp(seg, axis=1).max()) < reject_uv:
                raws.append(raw_indices(seg, self.fs, self.channels, fcfg))
        scaler.set_baseline(raws)

    # ------------------------------------------------------------------ 출력
    def quality(self) -> dict:
        """{"ok", "channels": {ch: {"status","std_uv"}}, "origin", "fallback_reason", "degraded"}.
        ok = AF7·AF8 모두 good. degraded = 실 소스가 최근 5 s 동안 기대 표본의 80% 미만을 보냄 (ok 와 별개)."""
        with self._lock:
            cached = self._quality_cache
            if cached is not None and time.monotonic() - cached[0] < QUALITY_REFRESH_S:
                q = cached[1]
                return {**q, "origin": self.origin, "fallback_reason": self.fallback_reason,
                        "degraded": self._degraded_locked()}
            data = self._tail_locked(int(QUALITY_SECONDS * self.fs))
            fs, chans = self.fs, list(self.channels)
        raw = channel_quality(EEGRecording(data, fs, chans), seconds=QUALITY_SECONDS)
        channels = {}
        for ch, v in raw.items():
            sd = v.get("std_uv")
            channels[ch] = {"status": v["status"],
                            "std_uv": None if sd is None or not math.isfinite(sd) else float(sd)}
        fl, fr = self._e["features"]["fa_left"], self._e["features"]["fa_right"]
        ok = all(channels.get(c, {}).get("status") == "good" for c in (fl, fr))
        q = {"ok": ok, "channels": channels}
        with self._lock:
            self._quality_cache = (time.monotonic(), q)
            degraded = self._degraded_locked()
        return {**q, "origin": self.origin, "fallback_reason": self.fallback_reason, "degraded": degraded}

    def live_frame(self) -> dict | None:
        """비주얼라이저 frame 의 t/origin/wave/bands/metrics/quality. 호출자는 하나(tick_loop)여야 한다.
        wave 는 마지막 호출 이후 새로 들어온 구간 (64 Hz 로 다운샘플)."""
        lw = float(self._m.get("live_window_s", 2.0))
        with self._lock:
            if self._live_gen != self._session_gen:
                self._live_gen, self._live_cursor = self._session_gen, 0
            n_now = self._n_session
            if n_now < int(0.5 * self.fs):
                return None
            factor = max(1, int(round(self.fs / WAVE_FS)))
            start = max(self._live_cursor, self._dropped_n, n_now - int(WAVE_MAX_S * self.fs))
            k = ((n_now - start) // factor) * factor
            self._live_cursor = start + k
            n_need = max(int(lw * self.fs), n_now - start)
            tail = self._tail_locked(n_need)
            t = n_now / self.fs
            scaler = self._scaler
            origin = self.origin
        fcfg = self._e["features"]
        win = tail[:, -int(lw * self.fs):]
        new = tail[:, tail.shape[1] - (n_now - start):][:, :k] if k else tail[:, :0]
        wave = new.reshape(new.shape[0], -1, factor).mean(axis=2) if k else new
        metrics = scaler.scale(raw_indices(win, self.fs, self.channels, fcfg))
        bands = {b: round(v, 3) for b, v in rel_bands(win, self.fs, self.channels, fcfg).items()}
        q = self.quality()
        return {
            "t": round(t, 3), "origin": origin,
            "wave": {"fs": self.fs / factor,
                     "channels": {ch: np.round(wave[i], 1).tolist() for i, ch in enumerate(self.channels)}},
            "bands": bands, "metrics": metrics,
            "quality": {ch: v["status"] for ch, v in q["channels"].items()},
        }

    def recording(self) -> EEGRecording:
        """세션 시작부터의 복사본 (마커 포함). 버퍼 앞을 버렸으면 마커를 그만큼 당긴다."""
        with self._lock:
            chunks = list(self._chunks)
            markers = list(self._markers)
            dropped_s = self._dropped_n / self.fs
            meta = {"origin": self.origin, "fallback_reason": self.fallback_reason, "dropped_s": dropped_s,
                    "nonfinite": self._stats["nonfinite"]}
            fs, chans = self.fs, list(self.channels)
        data = np.concatenate(chunks, axis=1) if chunks else np.zeros((len(chans), 0))
        ms = [Marker(m.t - dropped_s, m.label) for m in markers if m.t - dropped_s >= 0]
        return EEGRecording(data, fs, chans, ms, meta)

    def stats(self) -> dict:
        with self._lock:
            t = self._attempt_thread
            return {**self._stats, "origin": self.origin, "session_samples": self._n_session,
                    "rate_ratio": self._rate_ratio_locked(),
                    "connect_thread_alive": t is not None and t.is_alive()}

    # ------------------------------------------------------------------ 폴백 제어
    def force_sim(self, reason: str) -> None:
        """합성 뇌파로 전환 (origin = sim_fallback). 진행 중인 재연결은 버린다(다음 세션에 다시)."""
        with self._lock:
            self._abandon_attempt_locked()
            old = self._switch_to_sim_locked(reason)
        _stop_async(old)

    def inject_drop(self) -> None:
        """장애 주입: origin 과 무관하게 즉시 새 합성 소스로. 다음 begin_session 전까지 재연결하지 않는다."""
        with self._lock:
            self._abandon_attempt_locked()
            self._no_reconnect = True
            self._want_reconnect = False
            old = self._switch_to_sim_locked("injected")
            self._initialized = True
        _stop_async(old)

    def set_sim_state(self, valence: float, arousal: float) -> None:
        with self._lock:
            if self._src_is_sim and isinstance(self._src, SyntheticSource):
                self._src.set_state(valence, arousal)

    # ------------------------------------------------------------------ 내부: 락 안에서만
    def _last_marker(self, label: str) -> float | None:
        ts = [m.t for m in self._markers if m.label == label]
        return ts[-1] if ts else None

    def _tail_locked(self, n: int) -> np.ndarray:
        parts, got = [], 0
        for c in reversed(self._chunks):
            if got >= n:
                break
            parts.append(c)
            got += c.shape[1]
        if not parts:
            return np.zeros((len(self.channels), 0))
        data = np.concatenate(parts[::-1], axis=1)
        return data[:, -n:] if n > 0 else data[:, :0]

    def _range_locked(self, t0: float, t1: float) -> tuple[np.ndarray, float]:
        """세션 시계 [t0, t1] 구간의 복사본."""
        i0 = max(int(round(t0 * self.fs)), self._dropped_n) - self._dropped_n
        i1 = min(int(round(t1 * self.fs)), self._n_session) - self._dropped_n
        if i1 <= i0 or not self._chunks:
            return np.zeros((len(self.channels), 0)), t0
        data = np.concatenate(self._chunks, axis=1)
        return data[:, i0:i1].copy(), (i0 + self._dropped_n) / self.fs

    def _new_sim(self, valence: float | None = None, arousal: float | None = None) -> SyntheticSource:
        return SyntheticSource(fs=self.fs, channels=list(self.channels),
                               valence=random.uniform(-1, 1) if valence is None else valence,
                               arousal=random.uniform(-1, 1) if arousal is None else arousal,
                               seed=random.randrange(2**31), realtime=False)

    def _switch_to_sim_locked(self, reason: str) -> EEGSource | None:
        """새 합성 소스로 교체하고 이전 소스를 돌려준다 (호출측이 락 밖에서 정리)."""
        old = self._src
        sim = self._new_sim()
        wall = time.perf_counter()
        anchor = self._last_sample_wall if self._last_sample_wall > 0 else wall
        self._src, self._src_is_sim = sim, True
        self._t_anchor, self._n_anchor = min(anchor, wall), sim._n_emitted
        self._epoch += 1
        self.origin, self.fallback_reason = "sim_fallback", reason
        self._stats["switches"] += 1
        self._rate_t0 = 0.0
        self._rate_hist.clear()
        return old if old is not sim else None

    def _rate_ratio_locked(self) -> float | None:
        """실 소스: 최근 RATE_WINDOW_S 동안 받은 표본 / 기대 표본. 실 소스가 아니거나 너무 짧으면 None."""
        if self._src_is_sim or self._rate_t0 <= 0:
            return None
        now = time.perf_counter()
        span = min(RATE_WINDOW_S, now - self._rate_t0)
        if span < RATE_MIN_SPAN_S:
            return None
        while self._rate_hist and self._rate_hist[0][0] < now - RATE_WINDOW_S:
            self._rate_hist.popleft()
        got = sum(n for t, n in self._rate_hist if t >= now - span)
        return round(got / (self.fs * span), 3)

    def _degraded_locked(self) -> bool:
        r = self._rate_ratio_locked()
        return r is not None and r < RATE_DEGRADED

    def _abandon_attempt_locked(self) -> None:
        self._attempt_id += 1      # 늦게 끝난 시도는 id 가 달라 버려진다 (스레드는 _attempt_thread 로 계속 추적)
        self._attempt = None

    def _launch_attempt_locked(self) -> bool:
        """새 연결 시도. 이전 시도 스레드가 아직 살아 있으면(start() 가 막힘 등) 띄우지 않고
        _want_reconnect 로 미뤄 둔다 -> 그 스레드가 끝난 뒤 허브 루프가 다시 시도한다.
        한 헤드밴드에 prepare_session 이 겹치면 서로 깨뜨리기 때문."""
        t = self._attempt_thread
        if t is not None and t.is_alive():
            self._want_reconnect = True
            return False
        self._attempt_id += 1
        aid = self._attempt_id
        self._attempt = {"id": aid, "t0": time.perf_counter(), "result": None, "error": None}
        t = threading.Thread(target=self._attempt_run, args=(aid,), name="eeg-connect", daemon=True)
        self._attempt_thread = t
        t.start()
        return True

    def _attempt_current(self, aid: int) -> bool:
        with self._lock:
            return self._attempt is not None and self._attempt["id"] == aid and not self._stop_evt.is_set()

    def _attempt_run(self, aid: int) -> None:
        """보조 스레드: source_factory() -> start() -> 첫 표본까지. 결과는 허브 스레드가 가져간다."""
        src = None
        try:
            src = self._factory()
            src.start()
            if isinstance(src, SyntheticSource):
                self._deliver(aid, src, None)
                return
            timeout = float(self._m.get("connect_timeout_s", 20))
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < timeout and self._attempt_current(aid):
                chunk = np.asarray(src.read(), dtype=float)
                if chunk.ndim == 2 and chunk.shape[1] > 0:
                    self._deliver(aid, src, chunk)
                    return
                time.sleep(0.05)
            raise TimeoutError("connect_timeout")
        except Exception as e:  # noqa: BLE001
            with self._lock:
                if self._attempt is not None and self._attempt["id"] == aid:
                    self._attempt["error"] = f"{type(e).__name__}: {e}"[:200]
            _stop_async(src)

    def _deliver(self, aid: int, src: EEGSource, chunk: np.ndarray | None) -> None:
        with self._lock:
            if self._attempt is not None and self._attempt["id"] == aid:
                self._attempt["result"] = (src, chunk)
                return
        _stop_async(src)          # 이미 버린 시도

    # ------------------------------------------------------------------ 허브 스레드
    def _init_locked(self) -> None:
        """첫 시작: 합성 설정이면 그대로 sim, 실 소스면 합성으로 화면을 살려 두고 보조 스레드가 연결."""
        self._initialized = True
        wall = time.perf_counter()
        if self._synthetic_cfg:
            try:
                src = self._factory()
            except Exception as e:  # noqa: BLE001
                src = None
                self.fallback_reason = f"factory_error: {e}"[:200]
            if isinstance(src, SyntheticSource):
                src.realtime = False
                self._src, self._src_is_sim = src, True
                self._t_anchor, self._n_anchor = wall, src._n_emitted
                self.origin = "sim"
                return
            _stop_async(src)
        self._switch_to_sim_locked("connecting")
        self._t_anchor = wall
        self._stats["switches"] -= 1      # 첫 연결 대기는 전환으로 세지 않는다
        if not self._no_reconnect:
            self._launch_attempt_locked()

    def _service_locked(self) -> list[EEGSource]:
        """루프 시작마다: 세션 reset 적용, 재연결 결과 반영. 정리할 소스 목록을 돌려준다."""
        to_stop: list[EEGSource] = []
        if not self._initialized and self._src is None:
            self._init_locked()
        if self._pending_reset is not None:
            v, a, seed = self._pending_reset
            self._pending_reset = None
            if self._src_is_sim and isinstance(self._src, SyntheticSource):
                self._src.reset(v, a, seed)
        if self._want_reconnect and self._attempt is None and not self._no_reconnect:
            self._want_reconnect = False
            self._launch_attempt_locked()     # 이전 시도 스레드가 살아 있으면 다시 미룬다
        att = self._attempt
        if att is not None:
            timeout = float(self._m.get("connect_timeout_s", 20))
            if att["result"] is not None:
                src, chunk = att["result"]
                self._attempt = None
                if self._last_marker("baseline_start") is not None:
                    # 이번 세션은 이미 기준선을 재는 중 -> 섞지 않는다. 다음 세션에 다시
                    to_stop.append(src)
                    self.fallback_reason = "reconnect_deferred"
                else:
                    to_stop.append(self._swap_in_locked(src, chunk))
            elif att["error"] is not None:
                self._attempt = None
                self.fallback_reason = att["error"]
            elif time.perf_counter() - att["t0"] > timeout + 0.5:
                self._abandon_attempt_locked()
                self.fallback_reason = "connect_timeout"
        return [s for s in to_stop if s is not None]

    def _swap_in_locked(self, src: EEGSource, chunk: np.ndarray | None) -> EEGSource | None:
        old = self._src
        wall = time.perf_counter()
        self._epoch += 1
        is_sim = isinstance(src, SyntheticSource)
        if not is_sim and (float(src.fs) != self.fs or list(src.channels) != self.channels):
            # 실 소스의 fs/채널이 설정과 다르면 버퍼를 새로 시작한다 (기준선 전이므로 잃을 것이 없다)
            self.fs, self.channels = float(src.fs), list(src.channels)
            self._chunks, self._buf_n, self._n_session, self._dropped_n = [], 0, 0, 0
            self._markers = []
            self._last_vals = np.zeros(len(self.channels))
        self._src, self._src_is_sim = src, is_sim
        self.origin, self.fallback_reason = self._base_origin, None
        if is_sim:
            src.realtime = False
            anchor = self._last_sample_wall if self._last_sample_wall > 0 else wall
            self._t_anchor, self._n_anchor = min(anchor, wall), src._n_emitted
        else:
            self._last_real_wall = wall
            self._rate_t0 = wall              # 첫 청크(연결 전에 쌓인 것)는 비율에 넣지 않는다
            self._rate_hist.clear()
            if chunk is not None and chunk.size:
                self._append_locked(chunk, self._epoch, wall)
        self._stats["switches"] += 1
        return old if old is not src else None

    def _append_locked(self, chunk: np.ndarray, epoch: int, wall_end: float) -> None:
        if epoch != self._epoch:
            return                                   # 교체·세션 시작 전에 만든 청크
        x = self._clean_chunk(chunk)
        if x.shape[1] == 0:
            return
        self._chunks.append(x)
        self._buf_n += x.shape[1]
        self._n_session += x.shape[1]
        self._stats["samples"] += x.shape[1]
        self._last_sample_wall = wall_end
        max_n = int(float(self._m.get("ring_minutes", 20)) * 60 * self.fs)
        slack = min(int(10 * self.fs), max(1, max_n // 10))   # 매번 잘라내지 않도록 조금 모아서
        if self._buf_n > max_n + slack:
            data = np.concatenate(self._chunks, axis=1)
            cut = data.shape[1] - max_n
            self._chunks = [data[:, cut:].copy()]
            self._buf_n = max_n
            self._dropped_n += cut

    def _clean_chunk(self, chunk: np.ndarray) -> np.ndarray:
        """채널 수를 맞추고 NaN/Inf 를 직전 값(없으면 0)으로 바꾼다."""
        x = np.asarray(chunk, dtype=float)
        n_ch = len(self.channels)
        if x.ndim != 2:
            return np.zeros((n_ch, 0))
        if x.shape[0] != n_ch:
            y = np.zeros((n_ch, x.shape[1]))
            y[: min(n_ch, x.shape[0])] = x[:n_ch]
            x = y
        else:
            x = x.copy()
        bad = ~np.isfinite(x)
        if bad.any():
            self._stats["nonfinite"] += int(bad.sum())
            self._stats["nonfinite_total"] += int(bad.sum())
            n = x.shape[1]
            ar = np.arange(n)
            for i in range(n_ch):
                b = bad[i]
                if not b.any():
                    continue
                idx = np.where(b, -1, ar)
                np.maximum.accumulate(idx, out=idx)
                x[i] = np.where(idx >= 0, x[i][np.clip(idx, 0, None)], self._last_vals[i])
        if x.shape[1]:
            self._last_vals = x[:, -1].copy()
        return x

    def _run(self) -> None:
        period = 1.0 / LOOP_HZ
        while not self._stop_evt.is_set():
            t_loop = time.perf_counter()
            try:
                self._step()
            except Exception as e:  # noqa: BLE001 - 허브 스레드는 죽지 않는다
                try:
                    self.force_sim(f"hub_error: {type(e).__name__}: {e}"[:200])
                except Exception:  # noqa: BLE001
                    pass
            dt = period - (time.perf_counter() - t_loop)
            if dt > 0:
                self._stop_evt.wait(dt)

    def _step(self) -> None:
        with self._lock:
            to_stop = self._service_locked()
            src, is_sim, epoch = self._src, self._src_is_sim, self._epoch
            t_anchor, n_anchor = self._t_anchor, self._n_anchor
            last_real = self._last_real_wall
        for s in to_stop:
            _stop_async(s)
        if src is None:
            return
        now = time.perf_counter()
        if is_sim:
            emitted = src._n_emitted - n_anchor
            n = int(math.floor((now - t_anchor) * self.fs)) - emitted
            if n <= 0:
                return
            chunk = src.generate(n)
            wall_end = t_anchor + (emitted + n) / self.fs
            with self._lock:
                self._append_locked(chunk, epoch, wall_end)
            return
        # 실 소스: 락 없이 읽는다
        try:
            chunk = np.asarray(src.read(), dtype=float)
        except Exception as e:  # noqa: BLE001
            with self._lock:
                if self._epoch == epoch:
                    self._abandon_attempt_locked()
                    old = self._switch_to_sim_locked(f"read_error: {type(e).__name__}: {e}"[:200])
                else:
                    old = None
            _stop_async(old)
            return
        now = time.perf_counter()
        with self._lock:
            if chunk.ndim == 2 and chunk.shape[1] > 0:
                if self._src is src and not self._src_is_sim:
                    self._rate_hist.append((now, int(chunk.shape[1])))   # 세션 시작(epoch 변경)과 무관하게 센다
                if self._epoch == epoch:
                    self._last_real_wall = now
                self._append_locked(chunk, epoch, now)
                return
            stall = float(self._m.get("stall_timeout_s", 3))
            if self._epoch == epoch and now - last_real > stall:
                old = self._switch_to_sim_locked("stall")
            else:
                old = None
        _stop_async(old)
