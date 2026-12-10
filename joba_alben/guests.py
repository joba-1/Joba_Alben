"""Guest links (docs/spec-auth.md §3d).

Any member can create a link to the album for guests. It is valid for `guests.link_hours` (24 h)
and can be used by several people; each device logs in once with a name that is unique in the
album. Guests may look at everything, chat and present or follow a show, but change nothing.
The issuer and the admin can revoke a link early; a guest's login ends with its link.

Guests live in the album's own database, never in the shared login database: a guest link opens
exactly one album. Tokens (link and device) are stored as SHA-256 hashes only, like sessions.
In chat rows and live connections a guest is identified as `guest:<id>`.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import unicodedata

from .config import Config, User
from .db import Database

PREFIX = "guest:"
COOKIE = "ja_guest"
NAME_MAX = 40


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class GuestError(Exception):
    """code: name_invalid | name_taken | full | link_invalid | forbidden | not_found"""


def is_guest_id(ident: str) -> bool:
    return ident.startswith(PREFIX)


def clean_name(raw: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", raw or "").split())
    if not 2 <= len(name) <= NAME_MAX or "@" in name or any(unicodedata.category(ch)[0] == "C" for ch in name):
        raise GuestError("name_invalid")
    if not re.search(r"\w", name):
        raise GuestError("name_invalid")
    return name


class Guests:
    def __init__(self, cfg: Config, db: Database):
        self.cfg = cfg
        self.db = db

    @property
    def settings(self) -> dict:
        return self.cfg["guests"]

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("enabled", True))

    # ------------------------------------------------------------ links
    def link_valid(self, link, now: float | None = None) -> bool:
        now = now or time.time()
        return (self.enabled and link is not None and link["revoked_at"] is None and link["expires_at"] > now
                and self.cfg.user(link["created_by"]) is not None)   # an issuer removed from users: takes their links along

    def create_link(self, issuer: User, label: str = "", mailed_to: list[str] | None = None) -> tuple[int, str, float]:
        if not self.enabled or issuer.is_guest:
            raise GuestError("forbidden")
        token = secrets.token_urlsafe(18)
        now = time.time()
        expires = now + float(self.settings["link_hours"]) * 3600
        with self.db.tx() as c:
            lid = c.execute("INSERT INTO guest_link(token_hash, created_by, label, created_at, expires_at, mailed_to)"
                            " VALUES (?,?,?,?,?,?)", (_h(token), issuer.email, label.strip()[:100], now, expires,
                                                     json.dumps(mailed_to or []))).lastrowid
        return lid, token, expires

    def link_by_token(self, token: str):
        if not token or len(token) > 64:
            return None
        link = self.db.q1("SELECT * FROM guest_link WHERE token_hash=?", (_h(token),))
        return link if self.link_valid(link) else None

    def links(self, viewer: User | None, include_old: bool = False) -> list[dict]:
        """Links of `viewer` (all links for the admin or viewer None = CLI): active ones, and with
        include_old also expired and revoked ones."""
        now = time.time()
        rows = self.db.q("SELECT * FROM guest_link ORDER BY id DESC LIMIT 200")
        guests = {}
        for g in self.db.q("SELECT id, link_id, name, created_at, last_seen_at, ended_at FROM guest ORDER BY id"):
            guests.setdefault(g["link_id"], []).append(dict(g))
        names = {e: u.name for e, u in self.cfg.users().items()}
        out = []
        for r in rows:
            if viewer and not viewer.is_admin and r["created_by"] != viewer.email:
                continue
            active = self.link_valid(r, now)
            if not active and not include_old:
                continue
            state = ("active" if active else "revoked" if r["revoked_at"] else
                     "expired" if r["expires_at"] <= now else "issuer_gone")
            out.append({"id": r["id"], "label": r["label"], "created_by": r["created_by"],
                        "created_by_name": names.get(r["created_by"], r["created_by"]), "created_at": r["created_at"],
                        "expires_at": r["expires_at"], "revoked_at": r["revoked_at"], "revoked_by": r["revoked_by"],
                        "state": state, "mailed_to": json.loads(r["mailed_to"] or "[]"),
                        "guests": [{"id": g["id"], "name": g["name"], "created_at": g["created_at"],
                                    "last_seen_at": g["last_seen_at"], "ended": g["ended_at"] is not None}
                                   for g in guests.get(r["id"], [])]})
        return out

    def revoke_link(self, lid: int, by: User | None) -> list[str]:
        """Revoke (issuer or admin; by None = CLI). Returns the guest ids to disconnect."""
        link = self.db.q1("SELECT * FROM guest_link WHERE id=?", (lid,))
        if not link:
            raise GuestError("not_found")
        if by is not None and not by.is_admin and link["created_by"] != by.email:
            raise GuestError("forbidden")
        with self.db.tx() as c:
            c.execute("UPDATE guest_link SET revoked_at=?, revoked_by=? WHERE id=? AND revoked_at IS NULL",
                      (time.time(), by.email if by else "admin (cli)", lid))
        return [PREFIX + str(g[0]) for g in self.db.q("SELECT id FROM guest WHERE link_id=?", (lid,))]

    # ------------------------------------------------------------ guests
    def name_taken(self, name: str) -> bool:
        key = name.casefold()
        if any(u.name.casefold() == key for u in self.cfg.users().values()):
            return True
        now = time.time()
        for g in self.db.q("SELECT g.name, l.* FROM guest g JOIN guest_link l ON l.id=g.link_id"
                           " WHERE g.ended_at IS NULL AND l.revoked_at IS NULL AND l.expires_at>?", (now,)):
            if g["name"].casefold() == key and self.link_valid(g, now):
                return True
        return False

    def login(self, token: str, raw_name: str, ip: str, ua: str) -> tuple[str, int]:
        """A device joins with a name. Returns (device token, cookie max_age)."""
        link = self.link_by_token(token)
        if not link:
            raise GuestError("link_invalid")
        name = clean_name(raw_name)
        if self.name_taken(name):
            raise GuestError("name_taken")
        n = self.db.q1("SELECT count(*) FROM guest WHERE link_id=?", (link["id"],))[0]
        if n >= int(self.settings["max_per_link"]):
            raise GuestError("full")
        dev = secrets.token_urlsafe(32)
        now = time.time()
        with self.db.tx() as c:
            c.execute("INSERT INTO guest(link_id, name, token_hash, csrf, created_at, last_seen_at, ip, ua)"
                      " VALUES (?,?,?,?,?,?,?,?)", (link["id"], name, _h(dev), secrets.token_urlsafe(24), now, now,
                                                    ip, ua[:300]))
        return dev, max(60, int(link["expires_at"] - now))

    def resolve(self, dev_token: str | None):
        """The guest row (with link_id, name, csrf) for a device token, or None if it is no longer valid."""
        if not dev_token or len(dev_token) > 100:
            return None
        g = self.db.q1("SELECT g.id AS gid, g.name, g.csrf, g.link_id, g.last_seen_at, g.ended_at, l.*"
                       " FROM guest g JOIN guest_link l ON l.id=g.link_id WHERE g.token_hash=?", (_h(dev_token),))
        if not g or g["ended_at"] is not None or not self.link_valid(g):
            return None
        now = time.time()
        if now - g["last_seen_at"] > 3600:
            with self.db.tx() as c:
                c.execute("UPDATE guest SET last_seen_at=? WHERE id=?", (now, g["gid"]))
        return g

    def still_valid(self, ident: str) -> bool:
        """For open connections: is guest:<id> still allowed in?"""
        try:
            gid = int(ident[len(PREFIX):])
        except ValueError:
            return False
        g = self.db.q1("SELECT g.ended_at, l.* FROM guest g JOIN guest_link l ON l.id=g.link_id WHERE g.id=?", (gid,))
        return bool(g) and g["ended_at"] is None and self.link_valid(g)

    def end(self, ident: str) -> None:
        with self.db.tx() as c:
            c.execute("UPDATE guest SET ended_at=? WHERE id=? AND ended_at IS NULL", (time.time(), int(ident[len(PREFIX):])))

    def names(self) -> dict[str, str]:
        """All guests ever (chat history keeps their names)."""
        return {PREFIX + str(r[0]): r[1] for r in self.db.q("SELECT id, name FROM guest")}

    @staticmethod
    def user_of(g) -> User:
        return User(email=PREFIX + str(g["gid"]), name=g["name"], is_guest=True)
