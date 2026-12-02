"""LED 화면 진행 (서버 타이머 기준).

- play(): 항목을 보내고 화면의 `ended` 또는 (길이 + 2 s) 타이머 중 먼저 오는 것까지 기다린다.
  화면이 하나도 없어도 타이머로 진행한다.
- show(): 기다리지 않고 바꾼다 (idle / loading / black / end).
- 화면이 다시 붙으면(`hello`) 지금 항목을 **같은 seq** 와 `offset_s = 경과 시간` 으로 다시 보낸다.
- `started`/`ended` 는 지금 seq 에 대해서만, 한 번만 받는다.
"""
from __future__ import annotations

import asyncio
import logging
import time

from .wsbus import WsBus

log = logging.getLogger(__name__)

ENDED_GRACE_S = 2.0
PLAYBACK_ITEMS = ("idle", "ad", "intro", "loading", "personal", "end")


class LedDirector:
    def __init__(self, bus: WsBus, cfg: dict):
        self.bus = bus
        self.cfg = cfg
        self._seq = 0
        self._cur: dict | None = None        # {"seq", "item": {...}, "t0", "duration_s"}
        self._ended: asyncio.Event | None = None
        self._ended_seq: int | None = None
        self.errors: list[str] = []          # 화면이 보낸 error (최근 몇 개)
        self.on_error = None                 # 콜백(message) — 세션 경고로 올린다

    # ------------------------------------------------------------------ 보내기
    def _item(self, kind: str, url: str | None, loop: bool, fade_in_s: float, fade_out_s: float) -> dict:
        return {"kind": kind, "url": url, "loop": bool(loop), "fade_in_s": float(fade_in_s),
                "fade_out_s": float(fade_out_s), "offset_s": 0, "muted": True}

    def _begin(self, item: dict, duration_s: float | None) -> int:
        self._seq += 1
        self._cur = {"seq": self._seq, "item": item, "t0": time.monotonic(), "duration_s": duration_s}
        self._ended = asyncio.Event()
        self._ended_seq = None
        return self._seq

    def _message(self, offset: bool = False) -> dict | None:
        c = self._cur
        if c is None:
            return None
        item = dict(c["item"])
        if offset:
            item["offset_s"] = round(max(0.0, time.monotonic() - c["t0"]), 2)
        return {"type": "play", "seq": c["seq"], "item": item}

    async def play(self, kind: str, url: str | None, *, duration_s: float, fade_in_s: float = 0.4,
                   fade_out_s: float = 0.0) -> None:
        """보내고 ended 또는 duration_s + 2 s 까지 기다린다."""
        duration_s = max(0.0, float(duration_s or 0.0))
        self._begin(self._item(kind, url, False, fade_in_s, fade_out_s), duration_s)
        ev = self._ended
        await self.bus.send("led", self._message())
        try:
            await asyncio.wait_for(ev.wait(), timeout=duration_s + ENDED_GRACE_S)
        except asyncio.TimeoutError:
            pass

    async def show(self, kind: str, url: str | None = None, loop: bool = True) -> None:
        """기다리지 않고 전환."""
        self._begin(self._item(kind, url, loop, 0.4, 0.0), None)
        await self.bus.send("led", self._message())

    # ------------------------------------------------------------------ 받기
    async def on_client_message(self, msg: dict, ws=None) -> None:
        """hello → 지금 항목을 같은 seq 와 offset_s 로 재전송. ended → 기다리던 play 를 끝낸다."""
        if not isinstance(msg, dict):
            return
        typ = msg.get("type")
        c = self._cur
        if typ == "hello":
            m = self._message(offset=True)
            if m is None:
                return
            if ws is not None:
                await self.bus.send_to("led", ws, m)
            else:
                await self.bus.send("led", m)
        elif typ == "ended":
            if c is not None and msg.get("seq") == c["seq"] and self._ended_seq != c["seq"]:
                self._ended_seq = c["seq"]
                if self._ended is not None:
                    self._ended.set()
        elif typ == "error":
            text = f"LED 재생 오류(seq {msg.get('seq')}): {str(msg.get('message') or '')[:120]}"
            self.errors = (self.errors + [text])[-5:]
            log.warning(text)
            if self.on_error and c is not None and msg.get("seq") == c["seq"]:
                try:
                    self.on_error(text)
                except Exception:  # noqa: BLE001
                    pass

    def current(self) -> dict:
        """{"item", "remaining_s", "total_s"}. 반복 항목·길이 모름은 remaining/total = null."""
        c = self._cur
        if c is None:
            return {"item": "idle", "remaining_s": None, "total_s": None}
        kind = c["item"]["kind"]
        item = kind if kind in PLAYBACK_ITEMS else "idle"
        total = c["duration_s"]
        if total is None:
            return {"item": item, "remaining_s": None, "total_s": None}
        left = max(0.0, total - (time.monotonic() - c["t0"]))
        return {"item": item, "remaining_s": round(left, 1), "total_s": round(total, 1)}

    @property
    def seq(self) -> int:
        return self._seq
