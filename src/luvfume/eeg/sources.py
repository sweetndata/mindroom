"""EEG 입력 소스.

- SyntheticSource : 하드웨어 없이 파이프라인 개발/테스트 (알파 비대칭 + P300 주입)
- BrainFlowSource : Muse 2 직접 연결 (Windows 네이티브 BLE 또는 BLED112)
- LSLSource       : muselsl / BlueMuse / Petal Metrics 등이 내보내는 LSL 스트림

모든 소스는 (n_channels, n_samples) µV 청크를 반환한다.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod

import numpy as np


class EEGSource(ABC):
    fs: float
    channels: list[str]

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def read(self) -> np.ndarray:
        """마지막 호출 이후 들어온 샘플. shape (n_ch, n)."""

    @abstractmethod
    def stop(self) -> None: ...

    def notify_marker(self, t: float, label: str) -> None:  # noqa: B027 - optional hook
        """마커 발생 알림 (SyntheticSource 가 반응 신호 주입에 사용)."""

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


# --------------------------------------------------------------------- synthetic
class SyntheticSource(EEGSource):
    """1/f 배경 + 채널별 알파 + 자극 마커 후 P300 형태 양성파.

    valence: +면 우측(AF8) 알파 ↑ (= 좌측 활성 ↑, 접근/긍정 가설), -면 반대
    arousal: P300 진폭과 베타 성분 크기

    자극 마커는 두 종류를 받는다 (`eeg.protocol.mode` 에 대응):
      "sniff"    : 마커 시점부터 상태가 계단식으로 바뀐다 (구 프로토콜 동작 유지)
      "stimulus" : STATE_RAMP_S 에 걸쳐 점진적으로 바뀐다 (롤링 윈도우로 보기에 더 자연스러움)
    """

    STATE_RAMP_S = 2.0
    BLINK_EVERY_S = 6.0        # realism: 평균 눈깜빡임 간격
    BLINK_UV = (80.0, 120.0)   # realism: 전두 채널 눈깜빡임 진폭

    def __init__(self, fs: float = 256, channels: list[str] | None = None,
                 valence: float = 0.4, arousal: float = 0.3, seed: int | None = 0,
                 realtime: bool = True, realism: bool = False):
        self.fs = fs
        self.channels = channels or ["TP9", "AF7", "AF8", "TP10"]
        self.valence = valence
        self.arousal = arousal
        self.rng = np.random.default_rng(seed)
        self.realtime = realtime
        self.realism = realism
        self._t0 = 0.0
        self._n_emitted = 0
        self._events: list[tuple[float, str]] = []
        self._phase = self.rng.uniform(0, 2 * np.pi, len(self.channels))
        self._blinks: list[tuple[float, float]] = []     # (소스 시각, 진폭)
        # realism 이 꺼져 있으면 난수를 더 뽑지 않는다 (기존 합성 출력과 같게 유지)
        self._drift_phase = (self.rng.uniform(0, 2 * np.pi, (len(self.channels), 2)) if self.realism
                             else np.zeros((len(self.channels), 2)))

    def start(self) -> None:
        self._t0 = time.perf_counter()
        self._n_emitted = 0

    def stop(self) -> None:
        pass

    def notify_marker(self, t: float, label: str) -> None:
        """t 는 소스 시계(`source_time()`)."""
        if label in ("sniff", "stimulus"):
            self._events.append((t, label))

    def source_time(self) -> float:
        """지금까지 방출한 표본 수 / fs."""
        return self._n_emitted / self.fs

    def reset(self, valence: float, arousal: float, seed: int | None) -> None:
        """새 세션: 자극 이력을 지우고 상태·난수를 새로 정한다. 방출 표본 수(소스 시계)는 유지."""
        self.valence, self.arousal = valence, arousal
        self.rng = np.random.default_rng(seed)
        self._events = []
        self._blinks = []
        self._phase = self.rng.uniform(0, 2 * np.pi, len(self.channels))
        # realism 이 꺼져 있으면 난수를 더 뽑지 않는다 (기존 합성 출력과 같게 유지)
        self._drift_phase = (self.rng.uniform(0, 2 * np.pi, (len(self.channels), 2)) if self.realism
                             else np.zeros((len(self.channels), 2)))

    def set_state(self, valence: float, arousal: float) -> None:
        """다음 생성 표본부터 적용."""
        self.valence, self.arousal = valence, arousal

    def _realism(self, t: np.ndarray) -> np.ndarray:
        """느린 드리프트 + 가끔 눈깜빡임(전두 채널). shape (n_ch, n)."""
        n_ch, n = len(self.channels), t.size
        out = np.zeros((n_ch, n))
        for i in range(n_ch):   # 0.05 / 0.13 Hz 두 성분 -> 수 µV 의 느린 흔들림
            out[i] += 6.0 * np.sin(2 * np.pi * 0.05 * t + self._drift_phase[i, 0])
            out[i] += 3.0 * np.sin(2 * np.pi * 0.13 * t + self._drift_phase[i, 1])
        if n:
            t_end = t[-1] + 1 / self.fs
            for _ in range(self.rng.poisson(n / self.fs / self.BLINK_EVERY_S)):
                self._blinks.append((float(self.rng.uniform(t[0], t_end)), float(self.rng.uniform(*self.BLINK_UV))))
            self._blinks = [b for b in self._blinks if b[0] > t[0] - 1.0]
        for tb, amp in self._blinks:
            pulse = amp * np.exp(-0.5 * ((t - tb - 0.15) / 0.07) ** 2)
            for i, ch in enumerate(self.channels):
                if ch in ("AF7", "AF8"):
                    out[i] += pulse
                elif ch in ("TP9", "TP10"):
                    out[i] += 0.1 * pulse
        return out

    def generate(self, n: int) -> np.ndarray:
        """다음 n 샘플 생성 (realtime 이 아닐 때 직접 호출 가능)."""
        idx = np.arange(self._n_emitted, self._n_emitted + n)
        t = idx / self.fs
        n_ch = len(self.channels)
        # 1/f 근사 노이즈: 화이트 노이즈 누적 + 감쇠
        white = self.rng.normal(0, 1, (n_ch, n))
        pink = np.cumsum(white, axis=1) * 0.3
        pink -= pink.mean(axis=1, keepdims=True)
        out = white * 4.0 + pink * 0.5
        # 향에 대한 '상태 변화'는 첫 자극 이후에만 나타남 (기준선은 대칭) -> 기준선 z-score 가 의미를 가짐
        post = np.zeros_like(t)
        for ev, kind in self._events:
            if kind == "stimulus":
                step = np.clip((t - ev) / self.STATE_RAMP_S, 0.0, 1.0)
            else:
                step = (t >= ev).astype(float)
            post = np.maximum(post, step)
        v, a = self.valence * post, self.arousal * post
        for i, ch in enumerate(self.channels):
            amp = np.full_like(t, 10.0)
            if ch == "AF8":
                amp *= np.exp(0.06 * v)
            elif ch == "AF7":
                amp *= np.exp(-0.06 * v)
            out[i] += amp * (1 - 0.05 * a) * np.sin(2 * np.pi * 10.0 * t + self._phase[i])
            out[i] += 3.0 * (1 + 0.15 * a) * np.sin(2 * np.pi * 20.0 * t + 2 * self._phase[i])
        for ev, _kind in self._events:
            lat = t - ev - 0.40                       # 400 ms 피크
            bump = (6.0 + 6.0 * self.arousal) * np.exp(-0.5 * (lat / 0.08) ** 2)
            for i, ch in enumerate(self.channels):
                w = 1.0 if ch in ("TP9", "TP10") else 0.6
                out[i] += w * bump
        if self.realism:
            out += self._realism(t)
        self._n_emitted += n
        return out

    def read(self) -> np.ndarray:
        if not self.realtime:
            raise RuntimeError("realtime=False 이면 generate(n) 을 사용")
        due = int((time.perf_counter() - self._t0) * self.fs)
        n = max(0, due - self._n_emitted)
        return self.generate(n)


# --------------------------------------------------------------------- brainflow
class BrainFlowSource(EEGSource):
    def __init__(self, board: str = "MUSE_2_BOARD", serial_number: str = "", serial_port: str = ""):
        from brainflow.board_shim import BoardIds, BoardShim, BrainFlowInputParams

        self._BoardShim = BoardShim
        self.board_id = getattr(BoardIds, board).value
        params = BrainFlowInputParams()
        if serial_number:
            params.serial_number = serial_number
        if serial_port:
            params.serial_port = serial_port
        self.board = BoardShim(self.board_id, params)
        self.fs = BoardShim.get_sampling_rate(self.board_id)
        self._eeg_rows = BoardShim.get_eeg_channels(self.board_id)
        names = BoardShim.get_eeg_names(self.board_id)
        self.channels = list(names) if names else ["TP9", "AF7", "AF8", "TP10"]

    def start(self) -> None:
        self.board.prepare_session()
        try:
            self.board.start_stream(45000)
        except Exception:
            # 세션을 쥔 채로 두면 다음 재연결이 "이미 사용 중" 으로 실패한다
            try:
                self.board.release_session()
            except Exception:  # noqa: BLE001 - 원래 예외를 살린다
                pass
            raise

    def read(self) -> np.ndarray:
        data = self.board.get_board_data()
        return data[self._eeg_rows].astype(float)

    def stop(self) -> None:
        try:
            self.board.stop_stream()
        finally:
            self.board.release_session()


# --------------------------------------------------------------------- LSL
class LSLSource(EEGSource):
    def __init__(self, stream_type: str = "EEG", n_channels: int = 4, timeout: float = 10.0):
        from pylsl import StreamInlet, resolve_byprop

        streams = resolve_byprop("type", stream_type, timeout=timeout)
        if not streams:
            raise RuntimeError(f"LSL '{stream_type}' 스트림 없음. `muselsl stream` 실행 여부 확인")
        self.inlet = StreamInlet(streams[0], max_chunklen=12)
        info = self.inlet.info()
        self.fs = info.nominal_srate()
        self.n_channels = n_channels
        ch = info.desc().child("channels").child("channel")
        names = []
        for _ in range(info.channel_count()):
            names.append(ch.child_value("label"))
            ch = ch.next_sibling()
        self.channels = names[:n_channels] if all(names) else ["TP9", "AF7", "AF8", "TP10"]

    def start(self) -> None:
        self.inlet.open_stream()

    def read(self) -> np.ndarray:
        chunk, _ = self.inlet.pull_chunk(timeout=0.0, max_samples=4096)
        if not chunk:
            return np.zeros((self.n_channels, 0))
        return np.asarray(chunk, dtype=float).T[: self.n_channels]

    def stop(self) -> None:
        self.inlet.close_stream()


def make_source(cfg: dict, **synthetic_kwargs) -> EEGSource:
    e = cfg["eeg"]
    kind = e["source"]
    if kind == "synthetic":
        return SyntheticSource(fs=e["fs"], channels=e["channels"], **synthetic_kwargs)
    if kind == "brainflow":
        b = e["brainflow"]
        return BrainFlowSource(b["board"], b.get("serial_number", ""), b.get("serial_port", ""))
    if kind == "lsl":
        return LSLSource(e["lsl"]["stream_type"], n_channels=len(e["channels"]))
    raise ValueError(f"unknown eeg.source: {kind}")
