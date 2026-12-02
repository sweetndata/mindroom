"""공평 선택: "가장 덜 쓰인 것 우선".

UsageCounter 는 {namespace: {key: count}} 를 JSON 으로 영속화한다.
FairSelector 는 분면·이미지·프롬프트·오브젝트·폴백 영상을 고르고, 실제로 쓴 것만 commit 으로 센다.
pick 은 메모리에 '예약(+1 대기)'을 남겨, 겹치는 두 세션이 같은 후보를 고르지 않게 한다.
예약은 commit 때 실제 횟수로 바뀌고, release 로 버리며, 10 분이 지나면 무시된다 (죽은 세션 대비).
불변식: pick → commit 을 반복하면 같은 후보 집합 안에서 어떤 두 키의 횟수 차도 1 이하.
"""
from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .assets import QUADRANTS, AssetLibrary, ImageAsset, PromptAsset

log = logging.getLogger(__name__)

SAVE_RETRIES = 3
LOAD_RETRIES = 5
RETRY_SLEEP_S = 0.05
PENDING_TTL_S = 600.0        # 이보다 오래된 예약은 무시 (commit/release 없이 죽은 세션)


class UsageCounter:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.degraded = False                 # 기존 파일을 읽지 못해 빈 상태로 시작했으면 True
        self.degraded_reason: str | None = None
        self._save_path = self.path           # degraded 면 usage.json.recovered (원본은 덮어쓰지 않는다)
        self._pending: dict[tuple[str, str], list[float]] = {}   # 예약: (ns, key) → [monotonic 시각]
        self._data: dict[str, dict[str, int]] = self._load()
        self.dirty = False   # 마지막 저장이 실패했으면 True (다음 bump 때 다시 저장)

    def _load(self) -> dict[str, dict[str, int]]:
        text = ""
        for attempt in range(LOAD_RETRIES):
            try:
                if not self.path.exists():
                    return {}
                text = self.path.read_text(encoding="utf-8")
                break
            except OSError as e:              # 잠깐 잠긴 파일 등 → 잠시 뒤 다시
                if attempt == LOAD_RETRIES - 1:
                    self.degraded = True
                    self.degraded_reason = f"read_error: {type(e).__name__}: {e}"[:200]
                    self._save_path = self.path.with_name(self.path.name + ".recovered")
                    log.warning("usage 파일을 읽지 못해 빈 상태로 시작합니다 (원본 보존, 저장은 %s): %s",
                                self._save_path, e)
                    return {}
                time.sleep(RETRY_SLEEP_S * (attempt + 1))
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("최상위가 dict 가 아님")
            return {str(ns): {str(k): int(v) for k, v in keys.items()} for ns, keys in raw.items()}
        except (ValueError, TypeError, AttributeError) as e:
            bad = self.path.with_name(f"{self.path.name}.bad-{datetime.now():%Y%m%d-%H%M%S}")
            log.warning("usage 파일이 깨져 %s 로 옮기고 새로 시작합니다: %s", bad, e)
            try:
                os.replace(self.path, bad)
            except OSError:
                log.exception("깨진 usage 파일을 옮기지 못했습니다")
            return {}

    def _save(self) -> None:
        text = json.dumps(self._data, ensure_ascii=False, indent=1, sort_keys=True)
        target = self._save_path
        tmp = target.with_name(target.name + ".tmp")
        for attempt in range(SAVE_RETRIES):
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, target)
                self.dirty = False
                return
            except OSError as e:
                if attempt == SAVE_RETRIES - 1:
                    log.warning("usage 저장 실패(메모리에서 계속 셉니다): %s", e)
                else:
                    time.sleep(RETRY_SLEEP_S)
        self.dirty = True

    def count(self, ns: str, key: str) -> int:
        with self._lock:
            return self._data.get(ns, {}).get(key, 0)

    def bump(self, ns: str, key: str) -> None:
        with self._lock:
            d = self._data.setdefault(ns, {})
            d[key] = d.get(key, 0) + 1
            self._save()

    # ---------------------------------------------------------------- 예약 (메모리 전용)
    def _pending_locked(self, ns: str, key: str) -> int:
        lst = self._pending.get((ns, key))
        if not lst:
            return 0
        cutoff = time.monotonic() - PENDING_TTL_S
        lst[:] = [t for t in lst if t >= cutoff]
        if not lst:
            del self._pending[(ns, key)]
        return len(lst)

    def reserve(self, ns: str, key: str) -> None:
        """고른 순간 +1 대기. least_used 가 순위를 매길 때 포함한다."""
        with self._lock:
            self._pending.setdefault((ns, key), []).append(time.monotonic())

    def unreserve(self, ns: str, key: str) -> bool:
        """가장 오래된 예약 하나를 지운다. 지웠으면 True."""
        with self._lock:
            if self._pending_locked(ns, key) == 0:
                return False
            lst = self._pending[(ns, key)]
            lst.pop(0)
            if not lst:
                del self._pending[(ns, key)]
            return True

    def pending(self, ns: str, key: str) -> int:
        with self._lock:
            return self._pending_locked(ns, key)

    def least_used(self, ns: str, keys: list[str], rng) -> str:
        if not keys:
            raise ValueError(f"후보가 없습니다 (ns={ns})")
        with self._lock:
            d = self._data.get(ns, {})
            counts = {k: d.get(k, 0) + self._pending_locked(ns, k) for k in keys}
        low = min(counts.values())
        return rng.choice(sorted(k for k, c in counts.items() if c == low))

    def snapshot(self) -> dict:
        with self._lock:
            return {ns: dict(keys) for ns, keys in self._data.items()}


@dataclass
class PromptPick:
    prompt: PromptAsset
    objects: list[str]   # [slot1, slot2]
    text: str


class FairSelector:
    def __init__(self, lib: AssetLibrary, usage: UsageCounter, seed: int | None = None, prompt_style: str = ""):
        self.lib = lib
        self.usage = usage
        self.rng = random.Random(seed)
        self.prompt_style = (prompt_style or "").strip()

    def _take(self, ns: str, keys: list[str]) -> str:
        """가장 덜 쓰인 것(예약 포함)을 고르고 예약한다."""
        key = self.usage.least_used(ns, keys, self.rng)
        self.usage.reserve(ns, key)
        return key

    def least_used_quadrant(self, world_id: str) -> str:
        return self._take(f"quadrant:{world_id}", list(QUADRANTS))

    def pick_image(self, world_id: str, quadrant: str) -> ImageAsset | None:
        cands = self.lib.images(world_id, quadrant)
        if not cands:
            cands = [img for q in QUADRANTS for img in self.lib.images(world_id, q)]
        if not cands:
            cands = self.lib.all_images()
        if not cands:
            return None
        by_id = {img.image_id: img for img in cands}
        return by_id[self._take("image", list(by_id))]

    def _pick_object(self, world_id: str, slot: int) -> str:
        objs = self.lib.objects(world_id, slot)
        return self._take(f"object{slot}:{world_id}", objs) if objs else ""

    def pick_prompt(self, world_id: str, quadrant: str) -> PromptPick:
        cands = self.lib.prompts(quadrant) or [t for q in QUADRANTS for t in self.lib.prompts(q)]
        if not cands:
            raise ValueError("프롬프트 템플릿이 없습니다")
        by_id = {t.id: t for t in cands}
        prompt = by_id[self._take("prompt", list(by_id))]
        objs = [self._pick_object(world_id, 1), self._pick_object(world_id, 2)]
        text = (prompt.text.replace("{world_style}", self.lib.world_style(world_id))
                .replace("{slot1}", objs[0]).replace("{slot2}", objs[1]))
        if self.prompt_style:
            text = f"{text} {self.prompt_style}"
        return PromptPick(prompt, objs, text)

    def _fallback_key(self, path: Path) -> str:
        root = self.lib.fallback_root
        try:
            # 키 = media.root 기준 상대 경로 (fallback_root = media.root/<fallback_dir>)
            return Path(path).relative_to(root.parent).as_posix() if root is not None else Path(path).as_posix()
        except ValueError:
            return Path(path).as_posix()

    def pick_fallback(self, world_id: str) -> Path | None:
        cands = self.lib.fallback_videos(world_id) or self.lib.fallback_videos(None)
        if not cands:
            return None
        by_key = {self._fallback_key(p): p for p in cands}
        return by_key[self._take("fallback", list(by_key))]

    def _entries(self, world_id: str, quadrant: str | None, image: ImageAsset | None,
                 pick: PromptPick | None, fallback: Path | None) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if quadrant is not None:
            out.append((f"quadrant:{world_id}", quadrant))
        if image is not None:
            out.append(("image", image.image_id))
        if pick is not None:
            out.append(("prompt", pick.prompt.id))
            for slot, obj in enumerate(pick.objects[:2], start=1):
                if obj:
                    out.append((f"object{slot}:{world_id}", obj))
        if fallback is not None:
            out.append(("fallback", self._fallback_key(fallback)))
        return out

    def commit(self, *, world_id: str, quadrant: str | None = None, image: ImageAsset | None = None,
               pick: PromptPick | None = None, fallback: Path | None = None) -> None:
        """실제로 쓴 것만 센다. 해당 예약이 있으면 실제 횟수로 바꾼다 (예약이 없어도 센다)."""
        for ns, key in self._entries(world_id, quadrant, image, pick, fallback):
            self.usage.unreserve(ns, key)
            self.usage.bump(ns, key)

    def release(self, *, world_id: str, quadrant: str | None = None, image: ImageAsset | None = None,
                pick: PromptPick | None = None, fallback: Path | None = None) -> None:
        """고르기만 하고 쓰지 않은 것의 예약을 센 횟수 없이 버린다 (commit 과 같은 인자)."""
        for ns, key in self._entries(world_id, quadrant, image, pick, fallback):
            self.usage.unreserve(ns, key)
