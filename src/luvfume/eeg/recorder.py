"""녹화 + 측정 프로토콜.

두 가지 프로토콜을 지원한다 (`eeg.protocol.mode`, docs/02 참고).

  stimulus (기본, 개정) : 신호 검출 -> [초기 N s 폐기] -> 가변 기준선 -> '시작' 입력과 동시에
                          자극 1회 투여 -> decide_after_s 경과 후 확정.
                          마커: signal_ok, baseline_start, stimulus(=baseline_end), decided
  sniff    (구, 연구용)  : 고정 기준선 -> 시향 n회. 마커: baseline_start, baseline_end, sniff

타이밍 주의: BLE 전송 지연(수십 ms) 때문에 마커는 '마커 시점까지 받은 샘플 수' 로 근사한다.
후각 자극은 투여 시작 자체의 지터(수백 ms)가 훨씬 크므로 현 단계에선 충분하다.
개정 프로토콜은 ERP 가 아니라 구간 밴드파워를 쓰므로 이 지터에 더 둔감하다.
정밀도가 필요하면 호흡 센서/버튼 하드웨어 트리거를 LSL 마커 스트림으로 받는 방식으로 확장.
"""
from __future__ import annotations

import sys
import time
from typing import Callable, Protocol

import numpy as np

from .sources import EEGSource, SyntheticSource
from .types import EEGRecording, Marker


class Recorder:
    def __init__(self, source: EEGSource):
        self.source = source
        self._chunks: list[np.ndarray] = []
        self._n = 0
        self.markers: list[Marker] = []

    def start(self) -> None:
        self.source.start()

    def pump(self) -> None:
        chunk = self.source.read()
        if chunk.size:
            self._chunks.append(chunk)
            self._n += chunk.shape[1]

    @property
    def t(self) -> float:
        return self._n / self.source.fs

    def mark(self, label: str) -> Marker:
        self.pump()
        m = Marker(self.t, label)
        self.markers.append(m)
        self.source.notify_marker(m.t, label)
        return m

    def wait(self, seconds: float, until: Callable[[], bool] | None = None) -> bool:
        """seconds 동안 데이터를 받는다. until() 이 True 가 되면 조기 종료 후 True 반환."""
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.pump()
            if until is not None and until():
                return True
            time.sleep(0.01)
        self.pump()
        return False

    def snapshot(self, meta: dict | None = None) -> EEGRecording:
        data = np.concatenate(self._chunks, axis=1) if self._chunks else np.zeros((len(self.source.channels), 0))
        return EEGRecording(data, self.source.fs, list(self.source.channels), list(self.markers), meta or {})

    def stop(self, meta: dict | None = None) -> EEGRecording:
        self.pump()
        self.source.stop()
        return self.snapshot(meta)


class ProtocolUI(Protocol):
    def say(self, msg: str) -> None: ...
    def key_pressed(self) -> bool: ...


class ConsoleUI:
    """운영자 콘솔. Windows 에서는 아무 키(스페이스 권장)로 시향 시점 마킹."""

    def say(self, msg: str) -> None:
        print(f"[protocol] {msg}", flush=True)

    def key_pressed(self) -> bool:
        if sys.platform == "win32":
            import msvcrt

            if msvcrt.kbhit():
                msvcrt.getwch()
                return True
        return False


def run_protocol(source: EEGSource, protocol: dict, ui: ProtocolUI | None = None) -> EEGRecording:
    """`protocol.mode` 에 따라 분기. 기본은 개정 프로토콜(stimulus)."""
    if protocol.get("mode", "stimulus") == "sniff":
        return run_sniff_protocol(source, protocol, ui)
    return run_stimulus_protocol(source, protocol, ui)


def run_stimulus_protocol(source: EEGSource, protocol: dict, ui: ProtocolUI | None = None) -> EEGRecording:
    """가변 기준선 + 단일 자극 (docs/02).

    기준선은 '신호가 잡힌 순간 + baseline_discard_s' 부터 '시작' 입력까지로, 길이가 가변이다.
    너무 짧으면 z-score 분모가 불안정하므로 baseline_min_s 전에는 '시작' 입력을 받지 않는다.
    """
    ui = ui or ConsoleUI()
    rec = Recorder(source)
    rec.start()
    try:
        ui.say("장비 착용 후 신호 검출 대기 중 ...")
        if not rec.wait(protocol.get("signal_timeout_s", 60.0), until=lambda: rec.t > 0):
            raise RuntimeError("EEG 신호가 들어오지 않습니다 (연결/접촉 확인)")
        rec.mark("signal_ok")

        # 연결 직후 과도 구간은 기준선에서 제외
        rec.wait(protocol["baseline_discard_s"])
        rec.mark("baseline_start")

        # baseline_min_s 동안은 입력을 무시한다 ('시작' 버튼 비활성화에 해당)
        ui.say(f"기준선 수집 중 ... {protocol['baseline_min_s']:.0f} s 후 '시작' 입력 가능")
        rec.wait(protocol["baseline_min_s"])
        while ui.key_pressed():    # 그 사이 눌린 키는 버린다
            pass

        ui.say("'시작' 키를 누르는 순간 자극을 투여하세요")
        if not rec.wait(protocol["baseline_max_s"], until=ui.key_pressed):
            ui.say("입력 없음 -> 자동 진행")
        m = rec.mark("stimulus")
        rec.markers.append(Marker(m.t, "baseline_end"))   # 기준선은 자극 직전까지

        ui.say(f"반응 측정 {protocol['decide_after_s']:.0f} s ...")
        rec.wait(protocol["decide_after_s"])
        rec.mark("decided")
    finally:
        recording = rec.stop(meta={"protocol": protocol})
    return recording


def run_sniff_protocol(source: EEGSource, protocol: dict, ui: ProtocolUI | None = None) -> EEGRecording:
    """구 프로토콜: 고정 기준선 + 시향 n회 (연구/회귀 비교용)."""
    ui = ui or ConsoleUI()
    rec = Recorder(source)
    rec.start()
    try:
        ui.say(f"기준선 {protocol['baseline_s']} s: 편안히 정면 응시, 눈 깜빡임 최소화")
        rec.mark("baseline_start")
        rec.wait(protocol["baseline_s"])
        rec.mark("baseline_end")
        for i in range(protocol["n_sniffs"]):
            if protocol["marker_mode"] == "keyboard":
                ui.say(f"[{i + 1}/{protocol['n_sniffs']}] 시향지를 코에 대고 들이마시는 순간 키 입력")
                if not rec.wait(30.0, until=ui.key_pressed):
                    ui.say("키 입력 없음 -> 자동 마킹")
            else:
                ui.say(f"[{i + 1}/{protocol['n_sniffs']}] 지금 들이마시세요")
            rec.mark("sniff")
            rec.wait(protocol["inter_sniff_s"])
    finally:
        recording = rec.stop(meta={"protocol": protocol})
    return recording


def simulate_recording(cfg: dict, valence: float = 0.4, arousal: float = 0.3, seed: int = 0) -> EEGRecording:
    """하드웨어/실시간 대기 없이 프로토콜 전체를 즉시 합성 (테스트/연구용).

    `eeg.protocol.mode` 에 따라 개정(stimulus)/구(sniff) 프로토콜의 마커 구조를 그대로 흉내낸다.
    """
    e = cfg["eeg"]
    p = e["protocol"]
    src = SyntheticSource(e["fs"], e["channels"], valence, arousal, seed=seed, realtime=False)
    fs = e["fs"]
    chunks, markers, t = [], [], 0.0

    def emit(seconds: float):
        nonlocal t
        n = int(round(seconds * fs))
        chunks.append(src.generate(n))
        t += n / fs

    def mark(label: str):
        markers.append(Marker(t, label))
        src.notify_marker(t, label)

    if p.get("mode", "stimulus") == "sniff":
        mark("baseline_start")
        emit(p["baseline_s"])
        mark("baseline_end")
        for _ in range(p["n_sniffs"]):
            emit(1.0)
            mark("sniff")
            emit(p["inter_sniff_s"])
    else:
        mark("signal_ok")
        emit(p["baseline_discard_s"])        # 연결 직후 과도 구간 (기준선에서 제외)
        mark("baseline_start")
        emit(p["baseline_min_s"])            # 현장에선 '시작' 입력까지의 가변 구간
        mark("stimulus")
        markers.append(Marker(t, "baseline_end"))   # 기준선은 자극 직전까지
        emit(p["decide_after_s"])
        mark("decided")
    return EEGRecording(np.concatenate(chunks, axis=1), fs, list(e["channels"]), markers,
                        {"synthetic": {"valence": valence, "arousal": arousal, "seed": seed}})
