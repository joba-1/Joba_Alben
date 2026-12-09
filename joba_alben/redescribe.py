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
    rows = db.q("SELECT id, rel_path FROM photo WHERE deleted_at IS NULL AND rel_path NOT LIKE 'uploads/%' ORDER BY id")
    if photo_ids:
        rows = [r for r in rows if r["id"] in set(photo_ids)]
    for r in rows:
        src = lib / r["rel_path"]
        dst = tmp / r["rel_path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        sc = src.with_name(src.name + ".txt")
        old = sc.read_text(encoding="utf-8") if sc.exists() else f"## File\n\n{r['rel_path']}\n\n"
        dst.with_name(dst.name + ".txt").write_text(strip_texts(old, ctx, translate_only), encoding="utf-8")
    conf = yaml.safe_load(Path(ps["config"]).read_text(encoding="utf-8"))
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
