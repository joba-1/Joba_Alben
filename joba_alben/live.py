"""Live shows (presenter / watchers) and chat over the WebSocket hub (docs/spec-live.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

from .db import Database
from .guests import is_guest_id
from .hub import Client, Hub

log = logging.getLogger("joba_alben.live")
MAX_CHAT = 1000
PRESENTER_GRACE_S = 600  # a show without presenter ends after this
VIEWS = ("album", "photo", "full")
# guests (guest links) may chat and present; generous limits against abuse, on top of the
# per-person ones: per guest and per link (one link can bring in many devices)
GUEST_CHAT_PER_HOUR = 300
GUEST_LINK_CHAT_PER_MIN = 120
GUEST_SHOWS_PER_10MIN = 6


@dataclass(eq=False)
class Show:
    """The presenter is a *connection* (one device/tab), not a person: the same person may
    present on the phone and watch on the TV."""
    id: int
    presenter: str            # email of the presenting person
    presenter_name: str
    presenter_conn: int | None  # connection id; None while the presenter is disconnected
    state: dict = field(default_factory=lambda: {"view": "album", "page": 0})
    seq: int = 0
    members: set = field(default_factory=set)        # Client
    following: set = field(default_factory=set)      # connection ids
    presenter_gone_at: float | None = None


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
                                         "presenter_conn": s.presenter_conn,
                                         "watchers": len(s.following),  # only those following count as watchers
                                         "presenter_gone": s.presenter_gone_at is not None}
                                        for s in self.shows.values()]}

    def members_payload(self, s: Show) -> dict:
        members = [{"conn": m.conn, "email": m.email, "name": m.name, "following": m.conn in s.following,
                    "guest": m.guest_link is not None}
                   for m in sorted(s.members, key=lambda m: m.conn)]
        return {"t": "show.members", "show": s.id, "presenter": s.presenter, "presenter_name": s.presenter_name,
                "presenter_conn": s.presenter_conn, "presenter_gone": s.presenter_gone_at is not None,
                "members": members}

    async def to_show(self, s: Show, payload: dict) -> None:
        msg = json.dumps(payload)
        for m in list(s.members):
            await self.hub._send(m, msg)

    async def send(self, c: Client, payload: dict) -> None:
        await self.hub._send(c, json.dumps(payload))

    def chat_row(self, r) -> dict:
        names = self.names()
        name = names.get(r["author"], r["author"].split("@")[0])
        if r["device"]:
            name = f"{name} ({r['device']})"
        return {"t": "chat", "id": r["id"], "show": r["show_id"], "photo": r["photo_id"], "user": r["author"],
                "name": name, "device": r["device"], "guest": is_guest_id(r["author"]),
                "text": None if r["deleted_at"] else r["body"], "ts": r["ts"],
                "edited": bool(r["edited_at"]), "deleted": bool(r["deleted_at"])}

    def device_index(self, c: Client, s: Show | None) -> int | None:
        """1-based number of this connection among the same login's connections (in the show, else
        all open ones), ordered by connection; None when the login is on one device only."""
        pool = s.members if s else self.hub.clients
        same = sorted(m.conn for m in pool if m.email == c.email)
        return same.index(c.conn) + 1 if len(same) > 1 and c.conn in same else None

    def _is_presenter(self, s: Show, c: Client) -> bool:
        return s.presenter_conn == c.conn

    # ------------------------------------------------------------ connection lifecycle
    async def on_connect(self, c: Client) -> None:
        await self.send(c, self.shows_payload())

    async def _drop(self, c: Client) -> Show | None:
        sid = self.client_show.pop(c, None)
        s = self.shows.get(sid) if sid else None
        if not s:
            return None
        s.members.discard(c)
        s.following.discard(c.conn)
        if self._is_presenter(s, c):
            s.presenter_conn = None
            s.presenter_gone_at = time.time()
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())
        return s

    async def on_disconnect(self, c: Client) -> None:
        await self._drop(c)

    async def reaper(self) -> None:
        """End shows whose presenter is gone too long."""
        while True:
            await asyncio.sleep(30)
            now = time.time()
            for s in list(self.shows.values()):
                if s.presenter_gone_at and now - s.presenter_gone_at > PRESENTER_GRACE_S:
                    await self.end(s, reason="presenter_gone")

    async def end_shows_of(self, ident: str, reason: str = "ended") -> None:
        """A guest whose access ended presents nothing any more (no 10-minute grace)."""
        for s in [s for s in self.shows.values() if s.presenter == ident]:
            await self.end(s, reason=reason)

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
        guest = c.guest_link is not None
        if t == "show.start":
            if guest and not limiter.hit("guest_show", c.email, GUEST_SHOWS_PER_10MIN, 600):
                await self.send(c, {"t": "error", "error": "rate_limited"})
                return
            await self.start(c)
        elif t == "show.join":
            await self.join(c, msg.get("show"), bool(msg.get("resume")))
        elif t == "show.leave":
            await self._drop(c)
        elif t == "show.follow":
            s = self._show_of(c)
            if s and not self._is_presenter(s, c):
                (s.following.add if msg.get("on") else s.following.discard)(c.conn)
                await self.to_show(s, self.members_payload(s))
        elif t == "show.state":
            if limiter.hit("show_state", c.email, 50, 10):
                await self.state(c, msg)
        elif t == "show.handover":
            await self.handover(c, msg.get("to"))
        elif t == "show.takeover":
            s = self._show_of(c)
            if s and s.presenter_conn is None:
                await self._make_presenter(s, c)
        elif t == "show.end":
            s = self._show_of(c)
            if s and (self._is_presenter(s, c) or is_admin):
                await self.end(s)
        elif t in ("chat", "chat.edit", "chat.delete"):
            ok = limiter.hit("chat", c.email, 20, 10)
            if ok and guest:
                ok = (limiter.hit("guest_chat", c.email, GUEST_CHAT_PER_HOUR, 3600)
                      and limiter.hit("guest_link_chat", str(c.guest_link), GUEST_LINK_CHAT_PER_MIN, 60))
            if not ok:
                await self.send(c, {"t": "error", "error": "rate_limited"})
                return
            await getattr(self, t.replace(".", "_"))(c, msg)

    def _show_of(self, c: Client) -> Show | None:
        sid = self.client_show.get(c)
        return self.shows.get(sid) if sid else None

    async def _make_presenter(self, s: Show, c: Client) -> None:
        s.presenter, s.presenter_name, s.presenter_conn, s.presenter_gone_at = c.email, c.name, c.conn, None
        s.following.discard(c.conn)
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def start(self, c: Client) -> None:
        await self._drop(c)
        # one show per person: an older show of the same person ends (orphan after a crash)
        for old in [s for s in self.shows.values() if s.presenter == c.email]:
            await self.end(old, reason="replaced")
        with self.db.tx() as cur:
            sid = cur.execute("INSERT INTO show(presenter) VALUES (?)", (c.email,)).lastrowid
        s = Show(id=sid, presenter=c.email, presenter_name=c.name, presenter_conn=c.conn)
        self.shows[sid] = s
        s.members.add(c)
        self.client_show[c] = sid
        log.info("show %s started by %s (conn %s)", sid, c.email, c.conn)
        await self.send(c, {"t": "show.joined", "show": sid, "role": "presenter", "state": s.state, "seq": s.seq, "chat": []})
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def join(self, c: Client, sid, resume: bool = False) -> None:
        s = self.shows.get(sid if isinstance(sid, int) else -1)
        if not s:
            await self.send(c, {"t": "error", "error": "no_show"})
            return
        if self.client_show.get(c) != s.id:
            await self._drop(c)
        s.members.add(c)
        self.client_show[c] = s.id
        # the presenting device reconnected: it gets its role back (same person, presenter gone)
        if resume and s.presenter_conn is None and c.email == s.presenter:
            s.presenter_conn, s.presenter_gone_at = c.conn, None
        role = "presenter" if self._is_presenter(s, c) else "watcher"
        if role == "watcher":
            s.following.add(c.conn)
        rows = self.db.q("SELECT * FROM chat_msg WHERE show_id=? ORDER BY id DESC LIMIT 50", (s.id,))
        await self.send(c, {"t": "show.joined", "show": s.id, "role": role, "conn": c.conn,
                            "state": s.state, "seq": s.seq, "chat": [self.chat_row(r) for r in reversed(rows)]})
        await self.to_show(s, self.members_payload(s))
        await self.hub.broadcast(self.shows_payload())

    async def state(self, c: Client, msg: dict) -> None:
        s = self._show_of(c)
        if not s or not self._is_presenter(s, c):
            return
        # no time-based dropping here: the newest state must always arrive (the client
        # already coalesces to ~4/s); abuse is capped by the rate limit in handle()
        view = msg.get("view") if msg.get("view") in VIEWS else "album"
        st = {"view": view}
        for k in ("page", "photo", "next"):
            v = msg.get(k)
            if isinstance(v, int) and (-1 if k == "page" else 0) <= v < 10**9:  # page -1 = title page
                st[k] = v
        s.state = st
        s.seq += 1
        await self.to_show(s, {"t": "show.state", "show": s.id, "seq": s.seq, **st})

    async def handover(self, c: Client, to) -> None:
        s = self._show_of(c)
        if not s or not self._is_presenter(s, c):
            return
        target = next((m for m in s.members if m.conn == to), None)
        if not target or target is c:
            return
        await self._make_presenter(s, target)
        s.following.add(c.conn)
        await self.to_show(s, self.members_payload(s))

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
            mid = cur.execute("INSERT INTO chat_msg(show_id, author, photo_id, body, device) VALUES (?,?,?,?,?)",
                              (s.id if s else None, c.email, photo, text, self.device_index(c, s))).lastrowid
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
