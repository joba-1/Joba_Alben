"""Background jobs: derivatives and Joba_Fotoarchiv runs (docs/spec-upload.md §3-§4).

One daemon thread polls the job table. Joba_Fotoarchiv jobs are coalesced: while one
is queued, new photos simply join it (the run scans the whole library tree).
"""

from __future__ import annotations

import json
import shlex
import logging
import subprocess
import threading
import time
from pathlib import Path

from . import media, sidecar
from .album import add_ai_text
from .config import Config
from .db import Database

log = logging.getLogger("joba_alben.worker")
MAX_TRIES = 3


class Worker:
    def __init__(self, cfg: Config, db: Database, notify=None, mailer=None):
        self.cfg = cfg
        self.db = db
        self.notify = notify or (lambda payload: None)
        self.mailer = mailer
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name="joba-alben-worker", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def run(self) -> None:
        with self.db.tx() as c:  # jobs interrupted by a restart run again
            c.execute("UPDATE job SET state='queued' WHERE state='running'")
        while not self._stop.is_set():
            try:
                did = self.run_once()
            except Exception:
                log.exception("worker loop")
                did = False
            if not did:
                self._wake.wait(5)
                self._wake.clear()

    def run_once(self) -> bool:
        now = time.time()
        job = self.db.q1("SELECT * FROM job WHERE state='queued' AND not_before<=? ORDER BY kind='fotoarchiv', id LIMIT 1",
                         (now,))
        if not job:
            return False
        with self.db.tx() as c:
            c.execute("UPDATE job SET state='running', updated_at=? WHERE id=?", (now, job["id"]))
        payload = json.loads(job["payload_json"])
        try:
            if job["kind"] == "derive":
                self.do_derive(payload["photo"])
            elif job["kind"] == "fotoarchiv":
                self.do_fotoarchiv()
            else:
                raise ValueError(f"unknown job kind {job['kind']}")
        except Exception as e:
            tries = job["tries"] + 1
            log.warning("job %s %s failed (try %d): %s", job["id"], job["kind"], tries, e)
            with self.db.tx() as c:
                if tries >= MAX_TRIES:
                    c.execute("UPDATE job SET state='failed', tries=?, last_error=?, updated_at=? WHERE id=?",
                              (tries, str(e)[:1000], time.time(), job["id"]))
                else:
                    c.execute("UPDATE job SET state='queued', tries=?, last_error=?, not_before=?, updated_at=? WHERE id=?",
                              (tries, str(e)[:1000], time.time() + 60 * 4 ** tries, time.time(), job["id"]))
            if tries >= MAX_TRIES:
                self._alert(job, e)
            return True
        with self.db.tx() as c:
            c.execute("UPDATE job SET state='done', updated_at=? WHERE id=?", (time.time(), job["id"]))
        return True

    def _alert(self, job, err) -> None:
        adm = self.cfg["admin"].get("email")
        if self.mailer and adm:
            try:
                self.mailer.send(adm, f"Joba_Alben {self.cfg.instance}: Job {job['kind']} fehlgeschlagen",
                                 f"Job {job['id']} ({job['kind']}) ist {MAX_TRIES}x fehlgeschlagen:\n{err}\n\n"
                                 f"Manuell: joba-alben --instance {self.cfg.instance} reprocess\n")
            except Exception:
                log.exception("alert mail")

    def enqueue_fotoarchiv(self) -> None:
        if not self.cfg["fotoarchiv"].get("enabled"):
            return
        now = time.time()
        with self.db.tx() as c:
            if not c.execute("SELECT 1 FROM job WHERE kind='fotoarchiv' AND state='queued'").fetchone():
                c.execute("INSERT INTO job(kind, created_at, updated_at, not_before) VALUES ('fotoarchiv', ?, ?, ?)",
                          (now, now, now + 20))  # small delay: let a batch of uploads finish first
        self.wake()

    # ------------------------------------------------------------ jobs
    def do_derive(self, pid: int) -> None:
        ph = self.db.q1("SELECT sha256, rel_path FROM photo WHERE id=?", (pid,))
        if not ph:
            return
        im = self.cfg["images"]
        src = self.cfg.data_dir / "library" / ph["rel_path"]
        dom = media.make_derivatives(src, self.cfg.data_dir / "derived" / ph["sha256"],
                                     {"thumb": im["thumb"], "display": im["display"], "large": im["large"]}, im["quality"])
        ps = self.cfg["fotoarchiv"].get("enabled")
        with self.db.tx() as c:
            c.execute("UPDATE photo SET dominant_rgb=?, status=? WHERE id=?", (dom, "processing" if ps else "ready", pid))
            rev = int(c.execute("SELECT value FROM meta WHERE key='album_rev'").fetchone()[0]) + 1
            c.execute("UPDATE meta SET value=? WHERE key='album_rev'", (str(rev),))
        self.notify({"t": "album.changed", "rev": rev, "op": {"op": "photo.ready", "photo": pid}})
        self.enqueue_fotoarchiv()

    def do_fotoarchiv(self) -> None:
        ps = self.cfg["fotoarchiv"]
        base = ps["cmd"] if isinstance(ps["cmd"], list) else shlex.split(ps["cmd"])
        # two passes: Joba_Fotoarchiv describes before it detects faces within one call, and a
        # face change invalidates the description - so faces first, then describe with names
        for phase in (["--geocode", "--detect-faces"], ["--describe-missing", "--translate"]):
            cmd = ["nice", "-n", "10", *base, "--config", ps["config"], *phase]
            log.info("running %s", " ".join(cmd))
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600, cwd=ps.get("cwd") or None)
            if r.returncode != 0:
                raise RuntimeError(f"joba-fotoarchiv rc={r.returncode}: {(r.stderr or r.stdout)[-800:]}")
        self.reread_sidecars()

    def reread_sidecars(self) -> int:
        """Turn changed Joba_Fotoarchiv sidecars into AI text versions and metadata. Returns photos updated."""
        lib = self.cfg.data_dir / "library"
        n = 0
        for ph in self.db.q("SELECT id, rel_path, sidecar_mtime, location_policy, status FROM photo WHERE deleted_at IS NULL"):
            sc_path = lib / (ph["rel_path"] + ".txt")
            if not sc_path.exists():
                continue
            mtime = sc_path.stat().st_mtime
            if ph["sidecar_mtime"] and mtime <= ph["sidecar_mtime"] and ph["status"] != "processing":
                continue
            sc = sidecar.parse(sc_path.read_text(encoding="utf-8"))
            changed = []
            with self.db.tx() as c:
                for field, d in (("title", sc.title), ("description", sc.description)):
                    for lang, body in d.items():
                        if body and add_ai_text(c, ph["id"], field, lang, body, sc.model or "ai"):
                            changed.append((field, lang, body))
                loc = json.dumps(sc.location) if sc.location and ph["location_policy"] == "keep" else None
                done = bool(sc.description)
                c.execute("UPDATE photo SET people_json=?, keywords_json=?, location_json=?, ai_model=?,"
                          " sidecar_mtime=?, status=CASE WHEN ? THEN 'ready' ELSE status END WHERE id=?",
                          (json.dumps(sc.people), json.dumps(sc.keywords), loc, sc.model, mtime, done, ph["id"]))
            for field, lang, body in changed:
                self.notify({"t": "text.changed", "photo": ph["id"], "field": field, "lang": lang, "body": body,
                             "user": "Joba_Fotoarchiv"})
            n += 1
        if n:
            with self.db.tx() as c:
                rev = int(c.execute("SELECT value FROM meta WHERE key='album_rev'").fetchone()[0]) + 1
                c.execute("UPDATE meta SET value=? WHERE key='album_rev'", (str(rev),))
            self.notify({"t": "album.changed", "rev": rev, "op": {"op": "texts.updated"}})
        return n
