"""Email-code login and device sessions (docs/spec-auth.md).

Codes and tokens are stored only as SHA-256 hashes. Rate limits for code
mails are derived from the login_code table itself, so they survive restarts.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Callable

from .config import User, mailbox_key
from .db import Database


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@dataclass
class Session:
    """A device session (shared by all albums). `user` is filled in by the album or portal
    that looks the person up; None means: logged in, but not a member here."""
    id: int
    email: str          # mailbox key
    csrf: str
    remember: bool
    user: User | None = None
    guest_link: int | None = None    # set for a guest (guests.py): the link they came in with
    guest_until: float | None = None  # when that link, and so this guest login, ends


class RateLimiter:
    """In-memory sliding windows for chat/feedback/uploads (single process)."""

    def __init__(self):
        self._ev: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def hit(self, scope: str, key: str, limit: int, window_s: float) -> bool:
        """Record an event; False if the limit is exceeded (event not recorded)."""
        now = time.time()
        dq = self._ev[(scope, key)]
        while dq and dq[0] <= now - window_s:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


class Auth:
    """Codes and sessions live in the shared database of all albums (docs/spec-auth.md §3c).

    lookup(email) -> User | None decides who may log in: an album passes its own allowlist,
    the portal the union of all albums. Being logged in never grants access by itself; every
    album checks its own allowlist on each request."""

    def __init__(self, settings, sdb: Database, mailer, secret: bytes,
                 lookup: Callable[[str], User | None], title: str, admin_name: str | None):
        self._settings = settings   # dict, or a callable returning the current dict (config reloads)
        self.sdb = sdb
        self.mailer = mailer
        self.secret = secret
        self.lookup = lookup
        self.title = title
        self.admin_name = admin_name or "den Admin"

    @property
    def a(self) -> dict:
        return self._settings() if callable(self._settings) else self._settings

    # --- codes ---------------------------------------------------------
    def _code_allowed(self, key: str, ip: str) -> bool:
        a = self.a
        now = time.time()
        q = self.sdb.q1
        if q("SELECT count(*) FROM login_code WHERE email=? AND created_at>?", (key, now - 900))[0] >= a["codes_per_email_15min"]:
            return False
        if q("SELECT count(*) FROM login_code WHERE email=? AND created_at>?", (key, now - 86400))[0] >= a["codes_per_email_day"]:
            return False
        if q("SELECT count(*) FROM login_code WHERE ip=? AND created_at>?", (ip, now - 3600))[0] >= a["codes_per_ip_hour"]:
            return False
        if q("SELECT count(*) FROM login_code WHERE created_at>?", (now - 86400,))[0] >= a["codes_global_day"]:
            return False
        return True

    def request_code(self, email: str, ip: str, ua: str, login_url: str) -> None:
        """Send a code if the email may log in here. Same observable result either way."""
        email = (email or "").strip().lower()
        user = self.lookup(email)
        if not user:
            return
        key = mailbox_key(email)    # codes and limits per mailbox; the mail goes where it was typed
        if not self._code_allowed(key, ip):
            return
        code = f"{secrets.randbelow(10**6):06d}"
        now = time.time()
        a = self.a
        with self.sdb.tx() as c:
            # one live code per mailbox: a new code invalidates the old ones
            c.execute("UPDATE login_code SET attempts_left=0 WHERE email=? AND used_at IS NULL", (key,))
            c.execute(
                "INSERT INTO login_code(email, code_hash, created_at, expires_at, attempts_left, ip, ua)"
                " VALUES (?,?,?,?,?,?,?)",
                (key, _h(key + ":" + code), now, now + a["code_ttl_min"] * 60, a["code_attempts"], ip, ua[:300]),
            )
        title = self.title
        body = (
            f"Hallo {user.name},\n\n"
            f"dein Anmeldecode für „{title}“ lautet:\n\n    {code}\n\n"
            f"Er gilt {a['code_ttl_min']} Minuten und nur einmal.\n"
            f"Wenn du dich gerade nicht anmelden wolltest, ignoriere diese Mail einfach.\n\n"
            f"Gerät: {ua[:120]}\n{login_url}\n\n"
            f"---\nYour login code for \"{title}\" is {code} (valid {a['code_ttl_min']} min). "
            f"If you did not just try to log in, ignore this mail.\n"
        )
        self.mailer.send(email, f"{code} – Anmeldecode {title}", body)

    def verify_code(self, email: str, code: str, ip: str, limiter: RateLimiter) -> User | None:
        email = (email or "").strip().lower()
        code = "".join(ch for ch in (code or "") if ch.isdigit())
        if not limiter.hit("verify_ip", ip, self.a["verify_per_ip_hour"], 3600):
            return None
        user = self.lookup(email)
        key = mailbox_key(email)
        now = time.time()
        with self.sdb.tx() as c:
            row = c.execute(
                "SELECT id, code_hash FROM login_code WHERE email=? AND used_at IS NULL AND attempts_left>0"
                " AND expires_at>? ORDER BY id DESC LIMIT 1",
                (key, now),
            ).fetchone()
            if not row:
                return None
            if user and len(code) == 6 and hmac.compare_digest(row["code_hash"], _h(key + ":" + code)):
                c.execute("UPDATE login_code SET used_at=? WHERE id=?", (now, row["id"]))
                return user
            c.execute("UPDATE login_code SET attempts_left=attempts_left-1 WHERE id=?", (row["id"],))
        return None

    # --- sessions ------------------------------------------------------
    def create_session(self, user: User, remember: bool, ip: str, ua: str) -> tuple[str, int | None]:
        """Returns (token, cookie max_age or None for a browser-session cookie)."""
        a = self.a
        token = secrets.token_urlsafe(32)
        now = time.time()
        idle = a["session_idle_days"] * 86400 if remember else a["ephemeral_idle_hours"] * 3600
        with self.sdb.tx() as c:
            c.execute(
                "INSERT INTO session(email, token_hash, csrf, remember, created_at, last_seen_at, expires_at,"
                " absolute_expires_at, ua, ip_last) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (mailbox_key(user.email), _h(token), secrets.token_urlsafe(24), int(remember), now, now, now + idle,
                 now + a["session_absolute_days"] * 86400, ua[:300], ip),
            )
        return token, (a["session_idle_days"] * 86400 if remember else None)

    def resolve(self, token: str | None, ip: str) -> tuple[Session | None, bool]:
        """Look up a session (user still None). Returns (session, renewed) - renewed means the
        cookie should be re-set."""
        if not token or len(token) > 100:
            return None, False
        row = self.sdb.q1("SELECT * FROM session WHERE token_hash=?", (_h(token),))
        if not row:
            return None, False
        now = time.time()
        if now > row["expires_at"] or now > row["absolute_expires_at"]:
            self.revoke_session(row["id"])
            return None, False
        renewed = False
        if now - row["last_seen_at"] > 3600:  # slide at most hourly
            a = self.a
            idle = a["session_idle_days"] * 86400 if row["remember"] else a["ephemeral_idle_hours"] * 3600
            with self.sdb.tx() as c:
                c.execute("UPDATE session SET last_seen_at=?, expires_at=?, ip_last=? WHERE id=?",
                          (now, min(now + idle, row["absolute_expires_at"]), ip, row["id"]))
            renewed = bool(row["remember"])
        return Session(id=row["id"], email=row["email"], csrf=row["csrf"], remember=bool(row["remember"])), renewed

    def revoke_session(self, sid: int) -> None:
        with self.sdb.tx() as c:
            c.execute("DELETE FROM session WHERE id=?", (sid,))

    def revoke_email(self, email: str) -> int:
        with self.sdb.tx() as c:
            return c.execute("DELETE FROM session WHERE email=?", (mailbox_key(email),)).rowcount

    def session_email(self, sid: int) -> str | None:
        row = self.sdb.q1("SELECT email FROM session WHERE id=?", (sid,))
        return row["email"] if row else None

    def devices(self, email: str) -> list[dict]:
        rows = self.sdb.q("SELECT id, remember, created_at, last_seen_at, ua, ip_last FROM session"
                          " WHERE email=? ORDER BY last_seen_at DESC", (mailbox_key(email),))
        return [dict(r) for r in rows]

    def cleanup(self) -> None:
        now = time.time()
        with self.sdb.tx() as c:
            c.execute("DELETE FROM login_code WHERE expires_at < ?", (now - 86400,))
            c.execute("DELETE FROM session WHERE expires_at < ? OR absolute_expires_at < ?", (now - 7 * 86400, now))

    # --- signed form timestamps (access-request anti-bot) --------------
    def sign_ts(self) -> str:
        ts = str(int(time.time()))
        return ts + "." + hmac.new(self.secret, ts.encode(), "sha256").hexdigest()[:32]

    def check_ts(self, token: str, min_s: int = 3, max_s: int = 7200) -> bool:
        try:
            ts, sig = token.split(".", 1)
            ok = hmac.compare_digest(sig, hmac.new(self.secret, ts.encode(), "sha256").hexdigest()[:32])
            age = time.time() - int(ts)
        except (ValueError, AttributeError):
            return False
        return ok and min_s <= age <= max_s
