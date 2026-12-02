"""이미지 카탈로그 (약 2,000장) 와 감정 기반 선택.

catalog.csv 컬럼:
  image_id, file, emotion, valence, arousal, prompt, tags
  - file     : images_dir 기준 상대 경로
  - valence/arousal : [-1, 1]. 비어 있으면 emotion 라벨의 원형 각도로 채움
  - prompt   : 이 이미지 전용 모션/분위기 프롬프트 (비우면 감정 기본 프롬프트 사용)

images_dir/<emotion>/*.jpg 처럼 감정별 폴더로 정리돼 있으면 build_catalog 가 자동 라벨링한다.
"""
from __future__ import annotations

import csv
import math
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .emotion import EMOTIONS, NEUTRAL

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
FIELDS = ["image_id", "file", "emotion", "valence", "arousal", "prompt", "tags"]


@dataclass
class ImageItem:
    image_id: str
    file: str
    emotion: str
    valence: float
    arousal: float
    prompt: str = ""
    tags: str = ""


def emotion_to_va(label: str, r: float = 0.7) -> tuple[float, float]:
    if label not in EMOTIONS:
        return 0.0, 0.0
    a = math.radians(EMOTIONS[label])
    return round(r * math.cos(a), 3), round(r * math.sin(a), 3)


def build_catalog(images_dir: Path, out_csv: Path) -> int:
    """폴더를 스캔해 catalog.csv 생성. 기존 CSV 가 있으면 수동 입력값(라벨/프롬프트)을 보존한다."""
    existing = {it.file: it for it in load_catalog(out_csv)} if out_csv.exists() else {}
    # 새 이미지는 기존 최대 번호 다음부터. (예전에는 img{len(rows)} 라 추가 시 기존 id 와 겹쳤다)
    used = {it.image_id for it in existing.values()}
    nums = [int(m.group(1)) for i in used if (m := re.fullmatch(r"img(\d+)", i))]
    next_no = max(nums, default=-1) + 1
    rows = []
    for p in sorted(images_dir.rglob("*")):
        if p.suffix.lower() not in IMAGE_EXT:
            continue
        rel = p.relative_to(images_dir).as_posix()
        if rel in existing:
            rows.append(existing[rel])
            continue
        folder = p.parent.name.lower() if p.parent != images_dir else ""
        emo = folder if folder in EMOTIONS else NEUTRAL
        v, a = emotion_to_va(emo)
        while f"img{next_no:05d}" in used:
            next_no += 1
        image_id = f"img{next_no:05d}"
        used.add(image_id)
        next_no += 1
        rows.append(ImageItem(image_id, rel, emo, v, a))
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for it in rows:
            w.writerow({k: getattr(it, k) for k in FIELDS})
    return len(rows)


def load_catalog(path: Path) -> list[ImageItem]:
    items = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            emo = (r.get("emotion") or NEUTRAL).strip()
            if r.get("valence") in (None, "") or r.get("arousal") in (None, ""):
                v, a = emotion_to_va(emo)
            else:
                v, a = float(r["valence"]), float(r["arousal"])
            items.append(ImageItem(r["image_id"], r["file"], emo, v, a,
                                   r.get("prompt", "") or "", r.get("tags", "") or ""))
    return items


class ImageSelector:
    """VA 공간 최근접 k 개 중 softmax(-거리/T) 로 확률 선택. 최근 사용분은 제외."""

    def __init__(self, items: list[ImageItem], k_nearest: int = 25, temperature: float = 0.15,
                 avoid_recent: int = 50, seed: int | None = None):
        if not items:
            raise ValueError("카탈로그가 비어 있습니다")
        self.items = items
        self.va = np.array([[it.valence, it.arousal] for it in items])
        self.k = k_nearest
        self.T = temperature
        self.recent: deque[str] = deque(maxlen=avoid_recent)
        self.rng = np.random.default_rng(seed)

    @classmethod
    def from_config(cls, cfg: dict, items: list[ImageItem], seed: int | None = None) -> "ImageSelector":
        s = cfg["selection"]
        return cls(items, s["k_nearest"], s["temperature"], s["avoid_recent"], seed)

    def select(self, valence: float, arousal: float, label: str | None = None) -> ImageItem:
        d = np.linalg.norm(self.va - np.array([valence, arousal]), axis=1)
        if label and label != NEUTRAL:  # 같은 라벨이면 소폭 가산점
            d = d - 0.05 * np.array([it.emotion == label for it in self.items])
        recent = set(self.recent)
        order = [i for i in np.argsort(d) if self.items[i].image_id not in recent] or list(np.argsort(d))
        cand = np.array(order[: self.k])
        w = np.exp(-(d[cand] - d[cand].min()) / max(self.T, 1e-6))
        pick = self.items[int(self.rng.choice(cand, p=w / w.sum()))]
        self.recent.append(pick.image_id)
        return pick
