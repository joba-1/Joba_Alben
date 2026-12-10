"""Re-describe seeded photos with the album's current style and description (admin CLI).

Seeded photos live outside Joba_Fotoarchiv's upload tree on purpose. To give them new texts we copy
them into a temporary tree, keep their People/Locations/Context/Technical sections, drop the
old texts, add the album context, and run only Joba_Fotoarchiv's describe and translate phases
(no face detection, so the shared faces DB is only read). The new sidecars replace the
library copies and are read back as AI text versions, which never displace a human edit.
"""

from __future__ import annotations

import logging
import re
import shlex
import shutil
import sqlite3
import subprocess
from pathlib import Path

import yaml

from .config import Config
from .db import Database
from .upload import album_context
from .worker import Worker

log = logging.getLogger("joba_alben.redescribe")
TEXT_SECTIONS = re.compile(r"## (Title|Description|Titel|Beschreibung)\b")
GERMAN_SECTIONS = re.compile(r"## (Titel|Beschreibung)\b")


def strip_texts(sidecar: str, context: str, translate_only: bool = False) -> str:
    """Drop the texts Joba_Fotoarchiv shall regenerate: all of them, or only the German ones."""
    drop = GERMAN_SECTIONS if translate_only else TEXT_SECTIONS
    parts = re.split(r"(?m)^(?=## )", sidecar)
    kept, had_ctx = [], False
    for p in parts:
        if drop.match(p):
            continue
        if p.startswith("## Context"):
            own = p[len("## Context"):].strip()
            p = f"## Context\n\n{context}" + (f" {own}" if own and own not in context else "") + "\n\n"
            had_ctx = True
        kept.append(p)
    if not had_ctx:
        kept.append(f"## Context\n\n{context}\n\n")
    return "".join(kept)


def people_from_faces_db(faces_db: Path, candidates: list[str]) -> str | None:
    """'## People' body for a photo the faces DB already knows (read-only lookup).

    Seeded photos come from the archive, whose sidecars may lack a People section although the
    archive's face detection ran on them. The faces DB stores them by their path in the archive
    tree; the first candidate path (or unique '*/<name>' match) with faces wins. Faces are named
    by their cluster label, unnamed ones get Joba_Fotoarchiv's placeholder (person_017), and the
    '__ignore__' cluster is left out. None when the photo is unknown or has no faces."""
    if not faces_db.exists():
        return None
    con = sqlite3.connect(f"file:{faces_db}?mode=ro", uri=True, timeout=10)
    try:
        path = None
        for c in candidates:
            if con.execute("SELECT 1 FROM processed WHERE image_path=?", (c,)).fetchone():
                path = c
                break
        if not path and candidates:
            name = candidates[-1].rsplit("/", 1)[-1]
            hits = [r[0] for r in con.execute("SELECT image_path FROM processed WHERE image_path LIKE ?",
                                              (f"%/{name}",))]
            path = hits[0] if len(hits) == 1 else None
        if not path:
            return None
        rows = con.execute("SELECT f.cluster_id, f.kind, c.label FROM faces f JOIN clusters c ON c.id=f.cluster_id"
                           " WHERE f.image_path=? ORDER BY f.bbox_x1", (path,)).fetchall()
    finally:
        con.close()
    known, unknown = [], []
    for cid, kind, label in rows:
        if label == "__ignore__":
            continue
        name, group = (label, known) if label else (f"{kind}_{cid:03d}", unknown)
        if name.lower() not in (n.lower() for n in group):
            group.append(name)
    lines = ([f"Known: {', '.join(known)}"] if known else []) + ([f"Unknown: {', '.join(unknown)}"] if unknown else [])
    return "\n".join(lines) or None


def archive_paths(rel_path: str, orig_name: str, taken: str | None) -> list[str]:
    """Where the archive probably keeps this photo: YYYY/MM/<original name>, then the library path."""
    out = []
    if taken and len(taken) >= 7:
        out.append(f"{taken[:4]}/{taken[5:7]}/{orig_name}")
    out.append(rel_path)
    return out


def add_people(sidecar: str, body: str | None) -> str:
    if not body or "## People" in sidecar:
        return sidecar
    return sidecar.rstrip("\n") + f"\n\n## People\n\n{body}\n"


def redescribe(cfg: Config, db: Database, photo_ids: list[int] | None = None, keep_tmp: bool = False,
               translate_only: bool = False) -> int:
    ps = cfg["fotoarchiv"]
    if not ps.get("config") or not ps.get("cmd"):
        raise SystemExit("fotoarchiv.cmd / fotoarchiv.config not configured")
    lib = cfg.data_dir / "library"
    tmp = cfg.data_dir / "redescribe-tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    ctx = album_context(cfg, db)
    rows = db.q("SELECT id, rel_path, orig_name, taken_at FROM photo WHERE deleted_at IS NULL"
                " AND rel_path NOT LIKE 'uploads/%' ORDER BY id")
    if photo_ids:
        rows = [r for r in rows if r["id"] in set(photo_ids)]
    conf = yaml.safe_load(Path(ps["config"]).read_text(encoding="utf-8"))
    faces_db = Path((conf.get("faces") or {}).get("db") or "/nonexistent")
    named = 0
    for r in rows:
        src = lib / r["rel_path"]
        dst = tmp / r["rel_path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        sc = src.with_name(src.name + ".txt")
        old = sc.read_text(encoding="utf-8") if sc.exists() else f"## File\n\n{r['rel_path']}\n\n"
        people = None if "## People" in old else people_from_faces_db(
            faces_db, archive_paths(r["rel_path"], r["orig_name"], r["taken_at"]))
        named += bool(people)
        dst.with_name(dst.name + ".txt").write_text(add_people(strip_texts(old, ctx, translate_only), people),
                                                    encoding="utf-8")
    if named:
        log.info("people from the faces DB for %d photo(s)", named)
    conf["source"] = str(tmp)
    conf["targets"] = {"image": str(tmp), "video": str(tmp), "audio": str(tmp)}
    (tmp / "fotoarchiv.yaml").write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding="utf-8")
    base = ps["cmd"] if isinstance(ps["cmd"], list) else shlex.split(ps["cmd"])
    phases = ["--translate"] if translate_only else ["--describe-missing", "--translate"]
    cmd = [*base, "--config", str(tmp / "fotoarchiv.yaml"), *phases]
    log.info("re-describing %d photo(s): %s", len(rows), " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600, cwd=ps.get("cwd") or None)
    if r.returncode != 0:
        raise SystemExit(f"joba-fotoarchiv failed rc={r.returncode}: {(r.stderr or r.stdout)[-1500:]}")
    done = 0
    missing_de: list[int] = []
    for row in rows:
        new = tmp / (row["rel_path"] + ".txt")
        text = new.read_text(encoding="utf-8")
        if "## Description" not in text:
            log.warning("no new description for photo %s", row["id"])
            continue
        if "## Beschreibung" not in text:  # Joba_Fotoarchiv's translation sometimes fails; it is not retried here
            missing_de.append(row["id"])
        shutil.copyfile(new, lib / (row["rel_path"] + ".txt"))
        done += 1
    Worker(cfg, db).reread_sidecars()
    if missing_de:
        ids = ",".join(map(str, missing_de))
        log.warning("no German translation for photo(s) %s - repeat with: joba-alben redescribe --photos %s%s",
                    ids, ids, " --translate-only" if translate_only else "")
    if not keep_tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    return done
