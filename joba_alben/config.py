"""Central configuration: one YAML file per instance (docs/spec.md §4).

The user allowlist lives in the same file and is re-read whenever the file's
mtime changes, so inviting or uninviting someone needs no restart.
"""

from __future__ import annotations

import copy
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Style of the AI titles and descriptions for every album without its own
# fotoarchiv.describe_instructions: written like a caption by one of the group (spec-upload §4).
# Grew out of the cette-groupe album (tested on its seed photos 2026-12-09).
ALBUM_STYLE = (
    "This text is for a private photo album shared by the people in these photos, who know each other well. "
    "Write it the way one of the group would caption their own album: personal and natural, but factual. "
    "Refer to known people by first name only and never introduce or characterise them: "
    "'Axel, a young man with curly blond hair, ...' is wrong, 'Axel laughs into the camera ...' is right. "
    "Do not describe clothes, glasses, hair, age or looks of anybody - neither of known people nor of people "
    "without a name nor of strangers. Mention people without a name only by what they do ('someone', "
    "'two of us', 'a waiter'), and leave strangers in the background out. "
    "Say what people are doing, how they relate to each other in the picture, and where they are. "
    "Keep it to 2-3 sentences. Never comment on the photo itself (image quality, scan, colours, framing, the "
    "photographer) and never mention the year, the season or the occasion of the album (the trip, the holiday, "
    "the celebration) - the whole album is about it. Do not end with a summarising sentence such as "
    "'The scene captures a relaxed moment ...'. The title follows the same rules: first names of known people "
    "instead of 'a young man' or 'a group', and no year."
)

DEFAULTS: dict[str, Any] = {
    "instance": {"name": "dev", "title": "Fotoalbum", "context": "", "visibility": "private", "blurb": ""},
    "server": {
        "host": "127.0.0.1",
        "port": 8127,
        "root_path": "",
        "public_origin": "http://127.0.0.1:8127",
        "trusted_proxies": ["127.0.0.1"],
        "cookie_secure": True,
    },
    "data": {"dir": "./data"},
    "admin": {"email": "", "name": "Admin"},
    "users": [],
    "auth": {
        "code_ttl_min": 10,
        "code_attempts": 5,
        "session_idle_days": 30,
        "session_absolute_days": 365,
        "ephemeral_idle_hours": 12,
        "codes_per_email_15min": 3,
        "codes_per_email_day": 10,
        "codes_per_ip_hour": 10,
        "codes_global_day": 100,
        "verify_per_ip_hour": 30,
    },
    # guest links (docs/spec-auth.md §3d): any member may create one, valid link_hours
    "guests": {"enabled": True, "link_hours": 24, "max_per_link": 50, "mails_per_day": 30},
    "upload": {"max_photos": 400, "max_file_mb": 60, "chunk_mb": 1, "default_location": ""},
    "fotoarchiv": {"enabled": False, "cmd": "", "cwd": "", "config": "", "describe_instructions": ""},
    "mail": {"backend": "smtp", "smtp_host": "localhost", "smtp_port": 25, "from": ""},
    "images": {"thumb": 480, "display": 1600, "large": 2560, "quality": 55},
    "ui": {"default_lang": "de", "photos_per_new_page": 4},
    # travel route on an OpenStreetMap map (routemap.py); enabled: false switches it off
    "map": {"enabled": True, "tile_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            "attribution": "© OpenStreetMap", "cache_days": 30},
    # start page of all albums (portal.yaml only)
    "portal": {"title": "Fotoalben", "intro": "", "albums_dir": "/etc/joba-alben"},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)  # never share nested dicts with DEFAULTS
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


SESSION_COOKIE = "ja_session"       # one device session for all albums under the portal path
RESERVED_NAMES = ("_", "portal")    # the portal uses /album/ and /album/_/...

# Domains that are one mailbox: Gmail delivers @googlemail.com and @gmail.com alike.
DOMAIN_ALIASES = {"googlemail.com": "gmail.com"}


def mailbox_key(email: str) -> str:
    """Canonical lookup key for an address (lower case, domain aliases folded)."""
    email = (email or "").strip().lower()
    local, at, domain = email.rpartition("@")
    if not at:
        return email
    return f"{local}@{DOMAIN_ALIASES.get(domain, domain)}"


@dataclass
class User:
    email: str
    name: str
    is_admin: bool = False
    is_guest: bool = False   # logged in through a guest link (guests.py): look, chat, present - nothing else


@dataclass
class Config:
    path: Path | None
    raw: dict
    _mtime: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # --- loading -------------------------------------------------------
    @classmethod
    def load(cls, path: str | os.PathLike | None, overrides: dict | None = None) -> "Config":
        raw: dict = {}
        mtime = 0.0
        p = Path(path) if path else None
        if p:
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            mtime = p.stat().st_mtime
        cfg = cls(path=p, raw=_merge(DEFAULTS, _merge(raw, overrides or {})), _mtime=mtime)
        cfg._overrides = overrides or {}
        cfg.validate()
        return cfg

    def reload_if_changed(self) -> bool:
        """Re-read the file when it changed on disk (allowlist edits). Returns True on reload."""
        if not self.path:
            return False
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return False
        if mtime == self._mtime:
            return False
        with self._lock:
            if mtime == self._mtime:
                return False
            try:
                raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
                new = _merge(DEFAULTS, _merge(raw, getattr(self, "_overrides", {})))
            except Exception:  # keep the old config on a broken edit
                return False
            self.raw = new
            self._mtime = mtime
            return True

    def validate(self) -> None:
        if "photosync" in self.raw:  # renamed in 1.3.0; silently ignoring it would switch the AI off
            raise ValueError("config key 'photosync:' was renamed to 'fotoarchiv:' (Joba_Alben 1.3.0)")
        for u in self.raw.get("users") or []:
            if not isinstance(u, dict) or "@" not in str(u.get("email", "")):
                raise ValueError(f"invalid user entry: {u!r}")
        if self.raw.get("_kind") != "portal" and self.raw["instance"].get("name") in RESERVED_NAMES:
            raise ValueError(f"album name {self.raw['instance']['name']!r} is reserved")
        if self.raw["instance"].get("visibility") not in ("public", "private"):
            raise ValueError("instance.visibility must be 'public' or 'private'")
        if self.raw["upload"].get("default_location") not in ("", "keep", "remove"):
            raise ValueError("upload.default_location must be '', 'keep' or 'remove'")
        rp = self.root_path
        if rp and (not rp.startswith("/") or rp.endswith("/")):
            raise ValueError("server.root_path must start with '/' and not end with '/'")

    # --- accessors -----------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    @property
    def root_path(self) -> str:
        return self.raw["server"].get("root_path") or ""

    @property
    def data_dir(self) -> Path:
        return Path(self.raw["data"]["dir"]).resolve()

    @property
    def portal_root(self) -> str:
        """URL prefix of the start page: the parent of an album's root_path ('/album'), or the
        portal's own root_path."""
        rp = self.root_path
        if self.raw.get("_kind") == "portal" or not rp:
            return rp
        return rp.rsplit("/", 1)[0]

    @property
    def cookie_path(self) -> str:
        return (self.portal_root or "") + "/"

    @property
    def shared_db_path(self) -> Path:
        """Login codes and sessions of all albums on this server."""
        override = (self.raw.get("auth") or {}).get("shared_db")
        if override:
            return Path(override)
        if self.raw.get("_kind") == "portal":
            return self.data_dir / "shared.sqlite3"
        return self.data_dir.parent / "shared.sqlite3"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "joba-alben.sqlite3"

    @property
    def instance(self) -> str:
        return self.raw["instance"]["name"]

    @property
    def is_public(self) -> bool:
        return self.raw["instance"].get("visibility") == "public"

    def users(self) -> dict[str, User]:
        """Allowlist keyed by the configured (lower-cased) email. The admin is always included."""
        return {u.email: u for u in self._by_key().values()}

    def _by_key(self) -> dict[str, User]:
        out: dict[str, User] = {}
        for u in self.raw.get("users") or []:
            em = str(u["email"]).strip().lower()
            out[mailbox_key(em)] = User(email=em, name=str(u.get("name") or em.split("@")[0]))
        adm = str(self.raw["admin"].get("email") or "").strip().lower()
        if adm:
            k = mailbox_key(adm)
            name = out[k].name if k in out else self.raw["admin"].get("name") or "Admin"
            out[k] = User(email=adm, name=name, is_admin=True)
        return out

    def user(self, email: str) -> User | None:
        """Allowlist lookup; @gmail.com and @googlemail.com are the same mailbox.
        Always returns the configured spelling, so sessions and ownership stay with one person."""
        return self._by_key().get(mailbox_key(email))
