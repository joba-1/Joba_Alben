"""In-process WebSocket hub: push updates now, live shows later (docs/spec-live.md)."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket

log = logging.getLogger("joba_alben.hub")
_conn_ids = itertools.count(1)


@dataclass(eq=False)
class Client:
    ws: WebSocket
    email: str
    name: str
    session_id: int
    guest_link: int | None = None   # a guest's link (rate limits per link); None for members
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=200))
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)
    conn: int = field(default_factory=lambda: next(_conn_ids))  # one id per open connection (device tab)


class Hub:
    def __init__(self):
        self.clients: set[Client] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def add(self, c: Client) -> None:
        self.clients.add(c)

    def remove(self, c: Client) -> None:
        self.clients.discard(c)

    async def _send(self, c: Client, msg: str) -> None:
        if asyncio.get_running_loop() is not c.loop:  # asyncio queues are not thread-safe
            c.loop.call_soon_threadsafe(self._put, c, msg)
            return
        try:
            c.queue.put_nowait(msg)
        except asyncio.QueueFull:  # a stuck client must not block the others
            log.warning("dropping slow websocket client %s", c.email)
            self.clients.discard(c)
            try:
                await c.ws.close(code=1013)
            except Exception:
                pass

    def _put(self, c: Client, msg: str) -> None:
        try:
            c.queue.put_nowait(msg)
        except asyncio.QueueFull:
            self.clients.discard(c)

    async def broadcast(self, payload: dict, exclude: Client | None = None) -> None:
        msg = json.dumps(payload)
        for c in list(self.clients):
            if c is not exclude:
                await self._send(c, msg)

    def broadcast_threadsafe(self, payload: dict) -> None:
        """For the background worker thread."""
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(payload), self.loop)

    async def kick_email(self, email: str) -> None:
        for c in [c for c in self.clients if c.email == email]:
            self.clients.discard(c)
            try:
                await c.ws.close(code=4401)
            except Exception:
                pass

    async def kick_session(self, session_id: int) -> None:
        for c in [c for c in self.clients if c.session_id == session_id]:
            self.clients.discard(c)
            try:
                await c.ws.close(code=4401)
            except Exception:
                pass
