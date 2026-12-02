from __future__ import annotations

import numpy as np
from scipy import signal

from .types import EEGRecording


def filter_continuous(x: np.ndarray, fs: float, notch_hz: float | None, band: tuple[float, float]) -> np.ndarray:
    y = x - x.mean(axis=-1, keepdims=True)
    if y.shape[-1] < int(fs):  # 1초 미만이면 필터 불안정
        return y
    if notch_hz:
        b, a = signal.iirnotch(notch_hz, Q=30, fs=fs)
        y = signal.filtfilt(b, a, y, axis=-1)
    sos = signal.butter(4, band, btype="bandpass", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, y, axis=-1)


def preprocess(rec: EEGRecording, pp_cfg: dict) -> EEGRecording:
    data = filter_continuous(rec.data, rec.fs, pp_cfg.get("notch_hz"), tuple(pp_cfg["bandpass"]))
    return EEGRecording(data, rec.fs, rec.channels, rec.markers, rec.meta)


def extract_segments(data: np.ndarray, fs: float, onsets: list[float], tmin: float, tmax: float):
    """onsets(초) 기준 [tmin, tmax] 구간 추출. 범위를 벗어나는 onset 은 버린다."""
    n0, n1 = int(round(tmin * fs)), int(round(tmax * fs))
    segs, kept = [], []
    for t in onsets:
        c = int(round(t * fs))
        if c + n0 >= 0 and c + n1 <= data.shape[1]:
            segs.append(data[:, c + n0: c + n1])
            kept.append(t)
    times = np.arange(n0, n1) / fs
    arr = np.stack(segs) if segs else np.zeros((0, data.shape[0], n1 - n0))
    return arr, times, kept


def baseline_correct(epochs: np.ndarray, times: np.ndarray) -> np.ndarray:
    pre = times < 0
    if not pre.any():
        return epochs
    return epochs - epochs[..., pre].mean(axis=-1, keepdims=True)


def reject(epochs: np.ndarray, reject_uv: float) -> tuple[np.ndarray, np.ndarray]:
    """피크-피크 진폭이 기준을 넘는 에폭 제거. (kept_epochs, keep_mask)"""
    if len(epochs) == 0:
        return epochs, np.zeros(0, bool)
    ptp = np.ptp(epochs, axis=-1).max(axis=-1)
    mask = ptp < reject_uv
    return epochs[mask], mask


def channel_quality(rec: EEGRecording, seconds: float = 5.0) -> dict[str, dict]:
    """최근 seconds 구간의 채널별 품질 (전극 접촉 확인용, Muse 앱의 horseshoe 대응)."""
    n = int(seconds * rec.fs)
    seg = rec.data[:, -n:] if rec.data.shape[1] >= n else rec.data
    out = {}
    if seg.shape[1] < int(rec.fs):
        return {ch: {"std_uv": float("nan"), "status": "no-data"} for ch in rec.channels}
    filt = filter_continuous(seg, rec.fs, 60.0, (1.0, 30.0))
    f, pxx = signal.welch(seg - seg.mean(-1, keepdims=True), rec.fs, nperseg=min(seg.shape[1], int(rec.fs * 2)))
    for i, ch in enumerate(rec.channels):
        sd = float(filt[i].std())
        line = float(pxx[i][(f > 58) & (f < 62)].mean() / (pxx[i][(f > 5) & (f < 30)].mean() + 1e-12))
        if sd < 1.0:
            status = "flat"          # 접촉 불량/전극 미착용
        elif sd > 60.0 or line > 50:
            status = "noisy"         # 움직임/머리카락/전원 노이즈
        else:
            status = "good"
        out[ch] = {"std_uv": round(sd, 2), "line_ratio": round(line, 2), "status": status}
    return out
