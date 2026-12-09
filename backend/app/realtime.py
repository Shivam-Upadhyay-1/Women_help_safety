"""WebSocket hub: pushes alerts and sharing updates to signed-in users."""
import asyncio
import json
import logging
from collections import defaultdict

from fastapi import WebSocket

log = logging.getLogger("haven")


class Hub:
    def __init__(self):
        self.sockets: dict[int, set[WebSocket]] = defaultdict(set)
        self.loop: asyncio.AbstractEventLoop | None = None

    async def add(self, user_id: int, ws: WebSocket):
        self.sockets[user_id].add(ws)

    def remove(self, user_id: int, ws: WebSocket):
        self.sockets[user_id].discard(ws)

    async def _send(self, user_id: int, message: dict):
        dead = []
        for ws in list(self.sockets.get(user_id, ())):
            try:
                await ws.send_text(json.dumps(message, default=str))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.remove(user_id, ws)

    def push(self, user_id: int, message: dict) -> None:
        """Safe to call from worker threads."""
        if self.loop is None or not self.sockets.get(user_id):
            return
        asyncio.run_coroutine_threadsafe(self._send(user_id, message), self.loop)


hub = Hub()
