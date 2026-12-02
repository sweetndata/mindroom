from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Marker:
    t: float              # 녹화 시작 기준 초
    label: str            # "baseline_start", "sniff", "clean_air" ...


@dataclass
class EEGRecording:
    data: np.ndarray       # (n_channels, n_samples), µV
    fs: float
    channels: list[str]
    markers: list[Marker] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.data.shape[1] / self.fs

    def ch(self, name: str) -> np.ndarray:
        return self.data[self.channels.index(name)]

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            data=self.data,
            fs=self.fs,
            channels=np.array(self.channels),
            markers=json.dumps([asdict(m) for m in self.markers]),
            meta=json.dumps(self.meta, ensure_ascii=False),
        )

    @classmethod
    def load(cls, path: str | Path) -> "EEGRecording":
        z = np.load(path, allow_pickle=False)
        return cls(
            data=z["data"],
            fs=float(z["fs"]),
            channels=[str(c) for c in z["channels"]],
            markers=[Marker(**m) for m in json.loads(str(z["markers"]))],
            meta=json.loads(str(z["meta"])),
        )
