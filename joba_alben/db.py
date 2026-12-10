"""SQLite storage: schema, migrations, connection helper (docs/spec-data.md)."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_V1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE page (
  id         INTEGER PRIMARY KEY,
  position   INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX page_pos ON page(position);

CREATE TABLE photo (
  id              INTEGER PRIMARY KEY,
  sha256          TEXT NOT NULL UNIQUE,
  rel_path        TEXT NOT NULL,
  orig_name       TEXT NOT NULL,
  ext             TEXT NOT NULL,
  width           INTEGER NOT NULL,
  height          INTEGER NOT NULL,
  bytes           INTEGER NOT NULL,
  taken_at        TEXT,
  taken_precision TEXT,
  exif_json       TEXT NOT NULL DEFAULT '{}',
  location_json   TEXT,
  people_json     TEXT NOT NULL DEFAULT '[]',
  keywords_json   TEXT NOT NULL DEFAULT '[]',
  dominant_rgb    TEXT NOT NULL DEFAULT '#888888',
  uploader        TEXT NOT NULL,
  location_policy TEXT NOT NULL DEFAULT 'keep' CHECK (location_policy IN ('keep','remove')),
  status          TEXT NOT NULL DEFAULT 'ready',
  ai_model        TEXT,
  page_id         INTEGER REFERENCES page(id),
  position        INTEGER,
  deleted_at      TEXT,
  deleted_by      TEXT,
  sidecar_mtime   REAL,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX photo_page ON photo(page_id, position);

CREATE TABLE text_version (
  id         INTEGER PRIMARY KEY,
  photo_id   INTEGER REFERENCES photo(id),
  page_id    INTEGER,          -- no FK: a removed page keeps its title history for undo
  field      TEXT NOT NULL CHECK (field IN ('title','description','page_title')),
  lang       TEXT NOT NULL CHECK (lang IN ('de','en')),
  body       TEXT NOT NULL,
  author     TEXT NOT NULL,
  source     TEXT NOT NULL CHECK (source IN ('user','ai','import')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  parent_id  INTEGER
);
CREATE INDEX tv_photo ON text_version(photo_id, field, lang, id);
CREATE INDEX tv_page ON text_version(page_id, field, lang, id);

CREATE TABLE arrange_log (
  id           INTEGER PRIMARY KEY,
  rev          INTEGER NOT NULL,
  author       TEXT NOT NULL,
  ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  op_json      TEXT NOT NULL,
  inverse_json TEXT NOT NULL,
  undone_by    INTEGER
);

CREATE TABLE feedback (
  id           INTEGER PRIMARY KEY,
  author       TEXT NOT NULL,
  category     TEXT NOT NULL,
  body         TEXT NOT NULL,
  context_json TEXT NOT NULL DEFAULT '{}',
  ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  handled_at   TEXT
);

CREATE TABLE login_code (
  id            INTEGER PRIMARY KEY,
  email         TEXT NOT NULL,
  code_hash     TEXT NOT NULL,
  created_at    REAL NOT NULL,
  expires_at    REAL NOT NULL,
  attempts_left INTEGER NOT NULL,
  used_at       REAL,
  ip            TEXT,
  ua            TEXT
);
CREATE INDEX lc_email ON login_code(email, created_at);
CREATE INDEX lc_ip ON login_code(ip, created_at);

CREATE TABLE session (
  id                  INTEGER PRIMARY KEY,
  email               TEXT NOT NULL,
  token_hash          TEXT NOT NULL UNIQUE,
  csrf                TEXT NOT NULL,
  remember            INTEGER NOT NULL,
  created_at          REAL NOT NULL,
  last_seen_at        REAL NOT NULL,
  expires_at          REAL NOT NULL,
  absolute_expires_at REAL NOT NULL,
  ua                  TEXT,
  ip_last             TEXT
);
CREATE INDEX session_email ON session(email);

CREATE TABLE show (
  id         INTEGER PRIMARY KEY,
  presenter  TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  ended_at   TEXT
);

CREATE TABLE chat_msg (
  id         INTEGER PRIMARY KEY,
  show_id    INTEGER REFERENCES show(id),
  author     TEXT NOT NULL,
  photo_id   INTEGER REFERENCES photo(id),
  body       TEXT,
  ts         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  edited_at  TEXT,
  deleted_at TEXT
);
CREATE INDEX chat_photo ON chat_msg(photo_id);
CREATE INDEX chat_show ON chat_msg(show_id);

CREATE TABLE upload (
  id              TEXT PRIMARY KEY,
  owner           TEXT NOT NULL,
  name            TEXT NOT NULL,
  size            INTEGER NOT NULL,
  mtime           INTEGER,
  sha256          TEXT NOT NULL,
  offset          INTEGER NOT NULL DEFAULT 0,
  location_policy TEXT NOT NULL,
  note            TEXT NOT NULL DEFAULT '',
  batch           TEXT,
  state           TEXT NOT NULL DEFAULT 'open',
  created_at      REAL NOT NULL,
  updated_at      REAL NOT NULL,
  photo_id        INTEGER
);
CREATE INDEX upload_owner ON upload(owner, state);

CREATE TABLE job (
  id           INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  state        TEXT NOT NULL DEFAULT 'queued',
  tries        INTEGER NOT NULL DEFAULT 0,
  not_before   REAL NOT NULL DEFAULT 0,
  last_error   TEXT,
  created_at   REAL NOT NULL,
  updated_at   REAL NOT NULL
);

CREATE TABLE access_request (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,
  email       TEXT NOT NULL,
  message     TEXT NOT NULL DEFAULT '',
  ip          TEXT,
  ts          REAL NOT NULL,
  notified_at REAL,
  granted_at  REAL
);

INSERT INTO meta(key, value) VALUES ('album_rev', '0');
"""

# v2: album description as a versioned text (field 'album_description', no photo/page)
SCHEMA_V2 = """
CREATE TABLE text_version_v2 (
  id         INTEGER PRIMARY KEY,
  photo_id   INTEGER REFERENCES photo(id),
  page_id    INTEGER,
  field      TEXT NOT NULL CHECK (field IN ('title','description','page_title','album_description')),
  lang       TEXT NOT NULL CHECK (lang IN ('de','en')),
  body       TEXT NOT NULL,
  author     TEXT NOT NULL,
  source     TEXT NOT NULL CHECK (source IN ('user','ai','import')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  parent_id  INTEGER
);
INSERT INTO text_version_v2 SELECT id, photo_id, page_id, field, lang, body, author, source, created_at, parent_id
  FROM text_version;
DROP TABLE text_version;
ALTER TABLE text_version_v2 RENAME TO text_version;
CREATE INDEX tv_photo ON text_version(photo_id, field, lang, id);
CREATE INDEX tv_page ON text_version(page_id, field, lang, id);
CREATE INDEX tv_field ON text_version(field, lang, id);
"""

# v3: which of several devices of one login wrote a chat message (one login may be shared by guests)
SCHEMA_V3 = """
ALTER TABLE chat_msg ADD COLUMN device INTEGER;
"""

# v4: who has been sent an invitation mail (joba-alben invite)
SCHEMA_V4 = """
CREATE TABLE invitation (
  email         TEXT PRIMARY KEY,
  first_sent_at REAL NOT NULL,
  last_sent_at  REAL NOT NULL,
  count         INTEGER NOT NULL DEFAULT 1,
  sent_by       TEXT
);
"""

# v5: login codes and sessions moved to the shared database of all albums
SCHEMA_V5 = """
DROP TABLE login_code;
DROP TABLE session;
"""

# v6: an access request can be closed without granting it (`joba-alben requests --dismiss/--decline`)
SCHEMA_V6 = """
ALTER TABLE access_request ADD COLUMN dismissed_at REAL;
"""

# v7: guest links and the guests who logged in through them (guests.py)
SCHEMA_V7 = """
CREATE TABLE guest_link (
  id          INTEGER PRIMARY KEY,
  token_hash  TEXT NOT NULL UNIQUE,
  created_by  TEXT NOT NULL,
  label       TEXT NOT NULL DEFAULT '',
  created_at  REAL NOT NULL,
  expires_at  REAL NOT NULL,
  revoked_at  REAL,
  revoked_by  TEXT,
  mailed_to   TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE guest (
  id           INTEGER PRIMARY KEY,
  link_id      INTEGER NOT NULL REFERENCES guest_link(id),
  name         TEXT NOT NULL,
  token_hash   TEXT NOT NULL UNIQUE,
  csrf         TEXT NOT NULL,
  created_at   REAL NOT NULL,
  last_seen_at REAL NOT NULL,
  ended_at     REAL,
  ip           TEXT,
  ua           TEXT
);
CREATE INDEX guest_link_idx ON guest(link_id);
"""

# v8: where a photo without coordinates was probably taken (`joba-alben locate`, locate.py).
# Only for the travel route; never written into the photo or its download. lat/lon NULL = asked,
# no answer (so a later run does not ask again unless --force).
SCHEMA_V8 = """
CREATE TABLE place_guess (
  photo_id    INTEGER PRIMARY KEY REFERENCES photo(id),
  lat         REAL,
  lon         REAL,
  place       TEXT NOT NULL DEFAULT '',
  source      TEXT NOT NULL,              -- geocode (place name of the photo) | ai (from texts and album)
  confidence  TEXT NOT NULL,              -- high | medium | low
  reason      TEXT NOT NULL DEFAULT '',
  model       TEXT,
  created_at  REAL NOT NULL
);
"""

MIGRATIONS: list[str] = [SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, SCHEMA_V5, SCHEMA_V6, SCHEMA_V7, SCHEMA_V8]

# The shared database of all albums on one server (/var/lib/joba-alben/shared.sqlite3): login
# codes and device sessions, so one login is valid for every album (docs/spec-auth.md §3c).
# Emails are stored as mailbox keys (lower case, gmail/googlemail folded).
SHARED_V1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE login_code (
  id            INTEGER PRIMARY KEY,
  email         TEXT NOT NULL,
  code_hash     TEXT NOT NULL,
  created_at    REAL NOT NULL,
  expires_at    REAL NOT NULL,
  attempts_left INTEGER NOT NULL,
  used_at       REAL,
  ip            TEXT,
  ua            TEXT
);
CREATE INDEX lc_email ON login_code(email, created_at);
CREATE INDEX lc_ip ON login_code(ip, created_at);
CREATE TABLE session (
  id                  INTEGER PRIMARY KEY,
  email               TEXT NOT NULL,
  token_hash          TEXT NOT NULL UNIQUE,
  csrf                TEXT NOT NULL,
  remember            INTEGER NOT NULL,
  created_at          REAL NOT NULL,
  last_seen_at        REAL NOT NULL,
  expires_at          REAL NOT NULL,
  absolute_expires_at REAL NOT NULL,
  ua                  TEXT,
  ip_last             TEXT
);
CREATE INDEX session_email ON session(email);
"""

SHARED_MIGRATIONS: list[str] = [SHARED_V1]


class Database:
    """One connection per thread; WAL lets the web loop and the worker coexist."""

    def __init__(self, path: Path, migrations: list[str] | None = None):
        self.path = Path(path)
        self.migrations = MIGRATIONS if migrations is None else migrations
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._connect()
            self._local.conn = c
        return c

    def migrate(self) -> None:
        c = self._connect()
        try:
            cur = c.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(self.migrations[cur:], start=cur + 1):
                c.executescript("BEGIN;" + sql + f"; PRAGMA user_version={i}; COMMIT;")
        finally:
            c.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Serialised write transaction (BEGIN IMMEDIATE)."""
        with self._write_lock:
            c = self.conn
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            else:
                c.execute("COMMIT")

    def q(self, sql: str, args: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def q1(self, sql: str, args: tuple | dict = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def album_rev(self, c: sqlite3.Connection | None = None) -> int:
        row = (c or self.conn).execute("SELECT value FROM meta WHERE key='album_rev'").fetchone()
        return int(row[0])
