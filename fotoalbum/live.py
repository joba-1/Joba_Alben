"""Live shows (presenter / watchers) and chat over the WebSocket hub (docs/spec-live.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

from .db import Database
from .hub import Client, Hub

log = logging.getLogger("fotoalbum.live")
MAX_CHAT = 1000
PRESENTER_GRACE_S = 600  # a show without presenter ends after this
VIEWS = ("album", "photo", "full")


@dataclass(eq=False)
class Show:
    id: int
    presenter: str           # email
    presenter_name: str
    state: dict = field(default_factory=lambda: {"view": "album", "page": 0})
    seq: int = 0
    members: set = field(default_factory=set)        # Client
    following: set = field(default_factory=set)      # emails
    presenter_gone_at: float | None = None
    last_state_ts: float = 0.0


class Live:
    def __init__(self, db: Database, hub: Hub, names):
        self.db = db
        self.hub = hub
        self.names = names        # callable -> {email: name}
        self.shows: dict[int, Show] = {}
        self.client_show: dict[Client, int] = {}

    # ------------------------------------------------------------ helpers
    def shows_payload(self) -> dict:
        return {"t": "shows", "shows": [{"id": s.id, "presenter": s.presenter_name, "presenter_email": s.presenter,
                                         "watchers": len([m for m in s.members if m.email != s.presenter]),
                                         "presenter_gone": s.presenter_gone_at is not None}
                                        for s in self.shows.values()]}

    def members_payload(self, s: Show) -> dict:
        seen, members = set(), []
        for m in s.members:
            if m.email in seen:
                continue
            seen.add(m.email)
            members.append({"email": m.email, "name": m.name, "following": m.email in s.following})
        return {"t": "show.members", "show": s.id, "presenter": s.presenter, "presenter_name": s.presenter_name,
                "presenter_gone": s.presenter_gone_at is not None, "members": members}

    async def to_show(self, s: Show, payload: dict) -> None:
        msg = json.dumps(payload)
        for m in list(s.members):
            await self.hub._send(m, msg)

    async def send(self, c: Client, payload: dict) -> None:
        await self.hub._send(c, json.dumps(payload))

    def chat_row(self, r) -> dict:
        names = self.names()
        return {"t": "chat", "id": r["id"], "show": r["show_id"], "photo": r["photo_id"], "user": r["author"],
                "name": names.get(r["author"], r["author"].split("@")[0]),
                "text": None if r["deleted_at"] else r["body"], "ts": r["ts"],
                "edited": bool(r["edited_at"]), "deleted": bool(r["deleted_at"])}

    # ------------------------------------------------------------ connection lifecycle
    async def on_connect(self, c: Client) -> None:
        await self.send(c, self.shows_payload())

    async def on_disconnect(self, c: Client) -> None:
        sid = self.client_show.pop(c, None)
        s = self.shows.get(sid) if sid else None
        if not s:
            return
        s.members.discard(c)
        if not any(m.email == c.email for m in s.members):
            s.following.discard(c.email)
            if c.email == s.presenter:
                s.presenter_gone_at = time.time()
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def reaper(self) -> None:
        """End shows whose presenter is gone too long."""
        while True:
            await asyncio.sleep(30)
            now = time.time()
            for s in list(self.shows.values()):
                if s.presenter_gone_at and now - s.presenter_gone_at > PRESENTER_GRACE_S:
                    await self.end(s, reason="presenter_gone")

    async def end(self, s: Show, reason: str = "ended") -> None:
        self.shows.pop(s.id, None)
        with self.db.tx() as c:
            c.execute("UPDATE show SET ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (s.id,))
        await self.to_show(s, {"t": "show.ended", "show": s.id, "reason": reason})
        for m in list(s.members):
            self.client_show.pop(m, None)
        await self.hub.broadcast(self.shows_payload())

    # ------------------------------------------------------------ messages (client -> server)
    async def handle(self, c: Client, msg: dict, is_admin: bool, limiter) -> None:
        t = msg.get("t")
        if t == "show.start":
            await self.start(c)
        elif t == "show.join":
            await self.join(c, msg.get("show"))
        elif t == "show.leave":
            await self.leave(c)
        elif t == "show.follow":
            s = self._show_of(c)
            if s:
                (s.following.add if msg.get("on") else s.following.discard)(c.email)
                await self.to_show(s, self.members_payload(s))
        elif t == "show.state":
            if limiter.hit("show_state", c.email, 50, 10):
                await self.state(c, msg)
        elif t == "show.recall":
            s = self._show_of(c)
            if s and c.email == s.presenter:
                await self.to_show(s, {"t": "show.recall", "show": s.id})
        elif t == "show.handover":
            await self.handover(c, str(msg.get("to", "")))
        elif t == "show.takeover":
            s = self._show_of(c)
            if s and s.presenter_gone_at:
                s.presenter, s.presenter_name, s.presenter_gone_at = c.email, c.name, None
                await self.to_show(s, self.members_payload(s))
                await self.hub.broadcast(self.shows_payload())
        elif t == "show.end":
            s = self._show_of(c)
            if s and (c.email == s.presenter or is_admin):
                await self.end(s)
        elif t in ("chat", "chat.edit", "chat.delete"):
            if not limiter.hit("chat", c.email, 20, 10):
                await self.send(c, {"t": "error", "error": "rate_limited"})
                return
            await getattr(self, t.replace(".", "_"))(c, msg)

    def _show_of(self, c: Client) -> Show | None:
        sid = self.client_show.get(c)
        return self.shows.get(sid) if sid else None

    async def start(self, c: Client) -> None:
        await self.leave(c)
        for old in [s for s in self.shows.values() if s.presenter == c.email]:  # one show per presenter
            await self.end(old, reason="replaced")
        with self.db.tx() as cur:
            sid = cur.execute("INSERT INTO show(presenter) VALUES (?)", (c.email,)).lastrowid
        s = Show(id=sid, presenter=c.email, presenter_name=c.name)
        self.shows[sid] = s
        s.members.add(c)
        self.client_show[c] = sid
        log.info("show %s started by %s", sid, c.email)
        await self.send(c, {"t": "show.joined", "show": sid, "role": "presenter", "state": s.state, "seq": s.seq, "chat": []})
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def join(self, c: Client, sid) -> None:
        s = self.shows.get(sid if isinstance(sid, int) else -1)
        if not s:
            await self.send(c, {"t": "error", "error": "no_show"})
            return
        if self.client_show.get(c) != s.id:
            await self.leave(c)
        s.members.add(c)
        self.client_show[c] = s.id
        if c.email == s.presenter:
            s.presenter_gone_at = None
        else:
            s.following.add(c.email)
        rows = self.db.q("SELECT * FROM chat_msg WHERE show_id=? ORDER BY id DESC LIMIT 50", (s.id,))
        await self.send(c, {"t": "show.joined", "show": s.id, "role": "presenter" if c.email == s.presenter else "watcher",
                            "state": s.state, "seq": s.seq, "chat": [self.chat_row(r) for r in reversed(rows)]})
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def leave(self, c: Client) -> None:
        s = self._show_of(c)
        if not s:
            return
        self.client_show.pop(c, None)
        s.members.discard(c)
        if not any(m.email == c.email for m in s.members):
            s.following.discard(c.email)
            if c.email == s.presenter:
                s.presenter_gone_at = time.time()
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def state(self, c: Client, msg: dict) -> None:
        s = self._show_of(c)
        if not s or c.email != s.presenter:
            return
        # no time-based dropping here: the newest state must always arrive (the client
        # already coalesces to ~4/s); abuse is capped by the rate limit in handle()
        view = msg.get("view") if msg.get("view") in VIEWS else "album"
        st = {"view": view}
        for k in ("page", "photo", "next"):
            v = msg.get(k)
            if isinstance(v, int) and 0 <= v < 10**9:
                st[k] = v
        s.state = st
        s.seq += 1
        await self.to_show(s, {"t": "show.state", "show": s.id, "seq": s.seq, **st})

    async def handover(self, c: Client, to: str) -> None:
        s = self._show_of(c)
        if not s or c.email != s.presenter:
            return
        target = next((m for m in s.members if m.email == to), None)
        if not target:
            return
        s.presenter, s.presenter_name = target.email, target.name
        s.following.discard(target.email)
        s.following.add(c.email)
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    # ------------------------------------------------------------ chat / comments
    async def chat(self, c: Client, msg: dict) -> None:
        text = str(msg.get("text", "")).strip()[:MAX_CHAT]
        if not text:
            return
        s = self._show_of(c)
        photo = None
        if s:
            photo = s.state.get("photo") if s.state.get("view") in ("photo", "full") else None
        elif isinstance(msg.get("photo"), int):
            photo = msg["photo"]
        if photo is not None and not self.db.q1("SELECT 1 FROM photo WHERE id=?", (photo,)):
            photo = None
        if not s and photo is None:
            return  # outside a show a message must be a photo comment
        with self.db.tx() as cur:
            mid = cur.execute("INSERT INTO chat_msg(show_id, author, photo_id, body) VALUES (?,?,?,?)",
                              (s.id if s else None, c.email, photo, text)).lastrowid
        row = self.db.q1("SELECT * FROM chat_msg WHERE id=?", (mid,))
        await self.hub.broadcast(self.chat_row(row))

    async def chat_edit(self, c: Client, msg: dict) -> None:
        mid = msg.get("id")
        text = str(msg.get("text", "")).strip()[:MAX_CHAT]
        row = self.db.q1("SELECT * FROM chat_msg WHERE id=?", (mid if isinstance(mid, int) else -1,))
        if not row or row["author"] != c.email or row["deleted_at"] or not text:
            return
        with self.db.tx() as cur:
            cur.execute("UPDATE chat_msg SET body=?, edited_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (text, mid))
        await self.hub.broadcast(self.chat_row(self.db.q1("SELECT * FROM chat_msg WHERE id=?", (mid,))))

    async def chat_delete(self, c: Client, msg: dict) -> None:
        mid = msg.get("id")
        row = self.db.q1("SELECT * FROM chat_msg WHERE id=?", (mid if isinstance(mid, int) else -1,))
        if not row or row["author"] != c.email:
            return
        with self.db.tx() as cur:  # the text is erased, the slot stays (spec-live §3)
            cur.execute("UPDATE chat_msg SET body=NULL, deleted_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (mid,))
        await self.hub.broadcast(self.chat_row(self.db.q1("SELECT * FROM chat_msg WHERE id=?", (mid,))))
