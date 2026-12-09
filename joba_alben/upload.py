"""Resumable uploads and ingest (docs/spec-upload.md §2, §3)."""

from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import time
from pathlib import Path

from . import media, sidecar
from .album import album_description, append_photos_to_pages
from .config import Config
from .db import Database
from .importer import library_target

log = logging.getLogger("joba_alben.upload")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def album_context(cfg: Config, db: Database, note: str = "", uploader: str = "") -> str:
    """Background for Joba_Fotoarchiv's describe prompt: fixed facts from the config, the album
    description the members maintain (English preferred - the prompt is English), the
    uploader's note and name."""
    desc = album_description(db)
    parts = [cfg["instance"].get("context", "").strip(), desc.get("en") or desc.get("de") or "",
             (note or "").strip(), f"Uploaded by {uploader}." if uploader else ""]
    return " ".join(" ".join(p.split()) for p in parts if p)


class UploadError(Exception):
    def __init__(self, code: str, status: int = 400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


class Uploads:
    def __init__(self, cfg: Config, db: Database):
        self.cfg = cfg
        self.db = db
        self.incoming = cfg.data_dir / "incoming"
        self.incoming.mkdir(parents=True, exist_ok=True)
        # Joba_Fotoarchiv works on its whole target tree: uploads get their own subtree so a
        # run never touches seeded photos (their curated texts and faces stay as they are)
        self.uploads_root = cfg.data_dir / "library" / "uploads"
        self.uploads_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ limits
    def _count_reserved(self, c) -> int:
        photos = c.execute("SELECT count(*) FROM photo WHERE deleted_at IS NULL").fetchone()[0]
        open_ = c.execute("SELECT count(*) FROM upload WHERE state='open'").fetchone()[0]
        return photos + open_

    def part(self, uid: str) -> Path:
        return self.incoming / f"{uid}.part"

    # ------------------------------------------------------------ protocol
    def create(self, owner: str, d: dict) -> dict:
        u = self.cfg["upload"]
        name = str(d.get("name", ""))[:255].replace("/", "_").replace("\\", "_") or "photo"
        try:
            size = int(d.get("size"))
        except (TypeError, ValueError):
            raise UploadError("bad_size")
        sha = str(d.get("sha256", "")).lower()
        if not SHA_RE.match(sha):
            raise UploadError("bad_sha")
        if size <= 0:
            raise UploadError("bad_size")
        if size > u["max_file_mb"] * 1024 * 1024:
            raise UploadError("too_large", 413)
        loc = d.get("location") if d.get("location") in ("keep", "remove") else u["default_location"]
        if loc not in ("keep", "remove"):
            raise UploadError("location_required")  # the uploader must decide (spec-upload §1)
        note = str(d.get("note", ""))[:300]
        batch = str(d.get("batch", ""))[:40]
        now = time.time()
        with self.db.tx() as c:
            dup = c.execute("SELECT id, page_id, deleted_at FROM photo WHERE sha256=?", (sha,)).fetchone()
            if not dup or dup["deleted_at"]:  # GPS-stripped upload: stored hash differs from the uploaded one
                dup = c.execute("SELECT p.id, p.page_id, p.deleted_at FROM upload u JOIN photo p ON p.id=u.photo_id"
                                " WHERE u.sha256=? AND u.state='complete' AND p.deleted_at IS NULL", (sha,)).fetchone()
            if dup and not dup["deleted_at"]:
                page = c.execute("SELECT position FROM page WHERE id=?", (dup["page_id"],)).fetchone()
                return {"duplicate": dup["id"], "page": page["position"] + 1 if page else None}
            # resume: same owner, same content, still open
            ex = c.execute("SELECT id, offset FROM upload WHERE owner=? AND sha256=? AND state='open'",
                           (owner, sha)).fetchone()
            if ex:
                return {"id": ex["id"], "offset": self._real_offset(ex["id"], ex["offset"])}
            if self._count_reserved(c) >= u["max_photos"]:
                raise UploadError("limit_reached", 409, max=u["max_photos"])
            uid = secrets.token_urlsafe(16)
            c.execute("INSERT INTO upload(id, owner, name, size, mtime, sha256, location_policy, note, batch,"
                      " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (uid, owner, name, size, int(d.get("mtime") or 0), sha, loc, note, batch, now, now))
        self.part(uid).touch()
        return {"id": uid, "offset": 0}

    def _real_offset(self, uid: str, stored: int) -> int:
        p = self.part(uid)
        return p.stat().st_size if p.exists() else 0

    def get(self, uid: str, owner: str):
        row = self.db.q1("SELECT * FROM upload WHERE id=? AND owner=?", (uid, owner))
        if not row:
            raise UploadError("not_found", 404)
        return row

    def offset(self, uid: str, owner: str) -> int:
        row = self.get(uid, owner)
        return self._real_offset(uid, row["offset"])

    def append(self, uid: str, owner: str, offset: int, data: bytes) -> int:
        row = self.get(uid, owner)
        if row["state"] != "open":
            raise UploadError("not_open", 409)
        cur = self._real_offset(uid, row["offset"])
        if offset != cur:
            raise UploadError("offset_mismatch", 409, offset=cur)
        if cur + len(data) > row["size"]:
            raise UploadError("too_much_data", 400)
        with open(self.part(uid), "ab") as f:
            f.write(data)
        new = cur + len(data)
        with self.db.tx() as c:
            c.execute("UPDATE upload SET offset=?, updated_at=? WHERE id=?", (new, time.time(), uid))
        return new

    def abort(self, uid: str, owner: str) -> None:
        row = self.get(uid, owner)
        if row["state"] == "complete":   # the photo is in the album already: nothing to abort
            raise UploadError("already_complete", 409, photo_id=row["photo_id"])
        self.part(uid).unlink(missing_ok=True)
        with self.db.tx() as c:
            c.execute("UPDATE upload SET state='aborted', updated_at=? WHERE id=?", (time.time(), uid))

    def mine(self, owner: str) -> list[dict]:
        rows = self.db.q("SELECT id, name, size, sha256, mtime, offset, state FROM upload WHERE owner=? AND state='open'",
                         (owner,))
        return [{**dict(r), "offset": self._real_offset(r["id"], r["offset"])} for r in rows]

    def cleanup(self, max_age_s: int = 7 * 86400) -> None:
        cutoff = time.time() - max_age_s
        for r in self.db.q("SELECT id FROM upload WHERE state='open' AND updated_at<?", (cutoff,)):
            self.part(r["id"]).unlink(missing_ok=True)
            with self.db.tx() as c:
                c.execute("UPDATE upload SET state='aborted' WHERE id=?", (r["id"],))

    # ------------------------------------------------------------ ingest
    def complete(self, uid: str, owner: str) -> dict:
        row = self.get(uid, owner)
        if row["state"] != "open":
            if row["photo_id"]:
                return {"photo_id": row["photo_id"]}
            raise UploadError("not_open", 409)
        part = self.part(uid)
        if not part.exists() or part.stat().st_size != row["size"]:
            raise UploadError("incomplete", 409, offset=self._real_offset(uid, 0))
        if media.sha256_file(part) != row["sha256"]:
            part.unlink(missing_ok=True)
            with self.db.tx() as c:
                c.execute("UPDATE upload SET offset=0 WHERE id=?", (uid,))
            raise UploadError("sha_mismatch", 409, offset=0)
        try:
            ext, w, h = media.probe(part)
        except Exception as e:
            self.abort(uid, owner)
            raise UploadError("not_an_image", 415, detail=str(e)[:200])
        if row["location_policy"] == "remove":
            media.strip_location(part)  # before anything else sees the file (spec-upload §3.2)
        exif = media.read_exif(part)
        if row["location_policy"] == "remove":
            exif.pop("lat", None)
            exif.pop("lon", None)
        taken, prec = sidecar.taken_to_iso(str(exif["datetime"]) if exif.get("datetime") else None)
        lib = self.cfg.data_dir / "library"
        name = row["name"] if Path(row["name"]).suffix else f"{row['name']}.{ext}"
        target = library_target(self.uploads_root, taken, name)
        shutil.move(part, target)
        target.chmod(0o640)
        stored_sha = media.sha256_file(target) if row["location_policy"] == "remove" else row["sha256"]
        uploader_name = (self.cfg.user(owner).name if self.cfg.user(owner) else owner)
        ctx = album_context(self.cfg, self.db, row["note"], uploader_name)
        target.with_name(target.name + ".txt").write_text(
            f"## File\n\n{target.relative_to(self.uploads_root)}\n\n## Context\n\n{ctx}\n", encoding="utf-8")
        pps = self.cfg["ui"]["photos_per_new_page"]
        now = time.time()
        with self.db.tx() as c:
            # a stripped file may collide with an existing photo's hash only in theory; guard anyway
            dup = c.execute("SELECT id FROM photo WHERE sha256=?", (stored_sha,)).fetchone()
            if dup:
                target.unlink(missing_ok=True)
                target.with_name(target.name + ".txt").unlink(missing_ok=True)
                c.execute("UPDATE upload SET state='complete', photo_id=?, updated_at=? WHERE id=?", (dup["id"], now, uid))
                return {"photo_id": dup["id"], "duplicate": True}
            pid = c.execute(
                "INSERT INTO photo(sha256, rel_path, orig_name, ext, width, height, bytes, taken_at, taken_precision,"
                " exif_json, uploader, location_policy, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'new')",
                (stored_sha, str(target.relative_to(lib)), row["name"], ext, w, h, target.stat().st_size, taken, prec,
                 json.dumps(exif), owner, row["location_policy"])).lastrowid
            c.execute("UPDATE upload SET state='complete', photo_id=?, updated_at=? WHERE id=?", (pid, now, uid))
            self._place(c, pid, row["batch"], owner, pps)
            c.execute("INSERT INTO job(kind, payload_json, created_at, updated_at) VALUES ('derive', ?, ?, ?)",
                      (json.dumps({"photo": pid}), now, now))
        return {"photo_id": pid}

    def _place(self, c, pid: int, batch: str, owner: str, per_page: int) -> None:
        """Photos of one batch fill the batch's last page before a new page is started."""
        last = c.execute("SELECT p.page_id, count(*) n FROM upload u JOIN photo p ON p.id=u.photo_id"
                         " WHERE u.batch=? AND u.owner=? AND u.photo_id<>? AND p.page_id IS NOT NULL"
                         " GROUP BY p.page_id ORDER BY max(p.id) DESC LIMIT 1", (batch, owner, pid)).fetchone() if batch else None
        if last:
            n_on_page = c.execute("SELECT count(*) FROM photo WHERE page_id=? AND deleted_at IS NULL",
                                  (last["page_id"],)).fetchone()[0]
            last_pos = c.execute("SELECT max(position) FROM page").fetchone()[0]
            page_pos = c.execute("SELECT position FROM page WHERE id=?", (last["page_id"],)).fetchone()[0]
            if n_on_page < per_page and page_pos == last_pos:
                c.execute("UPDATE photo SET page_id=?, position=? WHERE id=?", (last["page_id"], n_on_page, pid))
                rev = int(c.execute("SELECT value FROM meta WHERE key='album_rev'").fetchone()[0]) + 1
                c.execute("UPDATE meta SET value=? WHERE key='album_rev'", (str(rev),))
                return
        append_photos_to_pages(c, [pid], per_page)

