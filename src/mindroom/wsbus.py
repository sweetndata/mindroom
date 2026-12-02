"""웹소켓 채널 묶음: operator / visualizer / led.

- 메시지는 JSON 텍스트. 끊긴 소켓은 보낼 때 조용히 뺀다.
- 느린 화면 하나가 다른 화면을 막지 않도록 소켓마다 따로, 제한 시간을 두고 보낸다.
- 다른 스레드(생성 스레드 등)에서는 send_threadsafe 로 이벤트 루프에 넘긴다.
"""
from __future__ import annotations

import asyncio
import json
import logging

log = logging.getLogger(__name__)

CHANNELS = ("operator", "visualizer", "led")
SEND_TIMEOUT_S = 2.0


class WsBus:
    def __init__(self) -> None:
        self._clients: dict[str, set] = {ch: set() for ch in CHANNELS}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop) -> None:
        self._loop = loop

    async def connect(self, channel: str, ws) -> None:
        """소켓을 받아들이고(accept) 채널에 등록한다. 인증은 호출측이 먼저 한다."""
        await ws.accept()
        self._clients.setdefault(channel, set()).add(ws)

    def disconnect(self, channel: str, ws) -> None:
        self._clients.get(channel, set()).discard(ws)

    async def _send_one(self, channel: str, ws, text: str) -> None:
        try:
            await asyncio.wait_for(ws.send_text(text), timeout=SEND_TIMEOUT_S)
        except Exception:  # noqa: BLE001 - 끊긴 소켓·느린 소켓은 뺀다
            self.disconnect(channel, ws)

    async def send(self, channel: str, msg: dict) -> None:
        clients = list(self._clients.get(channel, ()))
        if not clients:
            return
        text = json.dumps(msg, ensure_ascii=False)
        await asyncio.gather(*(self._send_one(channel, ws, text) for ws in clients))

    async def send_to(self, channel: str, ws, msg: dict) -> None:
        """한 소켓에만 (LED 의 hello 응답처럼)."""
        await self._send_one(channel, ws, json.dumps(msg, ensure_ascii=False))

    def send_threadsafe(self, channel: str, msg: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.send(channel, msg)))

    def count(self, channel: str) -> int:
        return len(self._clients.get(channel, ()))
