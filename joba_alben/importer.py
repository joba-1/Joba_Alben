"""Seed import of photos that already carry Joba_Fotoarchiv sidecars (docs/spec-images.md §2)."""

from __future__ import annotations

import json
import logging
import re
import shutil
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import media, sidecar
from .album import append_photos_to_pages
from .config import Config
from .db import Database

log = logging.getLogger("joba_alben.import")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".avif", ".tif", ".tiff"}


def safe_name(name: str) -> str:
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.") or "photo"
    ext = re.sub(r"[^A-Za-z0-9]", "", ext).lower()
    return f"{stem[:80]}.{ext}" if ext else stem[:80]


def library_target(lib: Path, taken_iso: str | None, name: str) -> Path:
    if taken_iso and re.match(r"^\d{4}-\d{2}", taken_iso):
        d = lib / taken_iso[:4] / taken_iso[5:7]
    elif taken_iso and re.match(r"^\d{4}$", taken_iso):
        d = lib / taken_iso
    else:
        d = lib / "undated"
    d.mkdir(parents=True, exist_ok=True)
    base = safe_name(name)
    t = d / base
    n = 1
    while t.exists():
        stem, _, ext = base.rpartition(".")
        t = d / f"{stem}-{n}.{ext}"
        n += 1
    return t


def _derive_job(args):
    src, outdir, sizes, quality, force = args
    return media.make_derivatives(Path(src), Path(outdir), sizes, quality, force)


def derive_many(cfg: Config, items: list[tuple[int, Path, str]], force: bool = False, workers: int = 4) -> dict[int, str]:
    """items: (photo_id, src, sha). Returns {photo_id: dominant colour}."""
    im = cfg["images"]
    sizes = {"thumb": im["thumb"], "display": im["display"], "large": im["large"]}
    jobs = [(str(src), str(cfg.data_dir / "derived" / sha), sizes, im["quality"], force) for _, src, sha in items]
    out: dict[int, str] = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for (pid, _, _), dom in zip(items, ex.map(_derive_job, jobs)):
            out[pid] = dom
    return out


def import_folder(cfg: Config, db: Database, folder: Path, uploader: str, per_page: int = 4,
                  workers: int = 4) -> list[int]:
    files = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT)
    lib = cfg.data_dir / "library"
    new: list[tuple[int, Path, str, str]] = []  # (id, path, sha, sort key)
    for f in files:
        sha = media.sha256_file(f)
        if db.q1("SELECT id FROM photo WHERE sha256=?", (sha,)):
            log.info("skip %s (already imported)", f.name)
            continue
        ext, w, h = media.probe(f)
        sc_path = f.with_name(f.name + ".txt")
        sc = sidecar.parse(sc_path.read_text(encoding="utf-8")) if sc_path.exists() else sidecar.Sidecar()
        exif = media.read_exif(f)
        taken_raw = sc.taken or exif.get("datetime")
        taken, prec = sidecar.taken_to_iso(str(taken_raw) if taken_raw else None)
        target = library_target(lib, taken, f.name)
        shutil.copyfile(f, target)
        target.chmod(0o640)
        sc_target = target.with_name(target.name + ".txt")
        if sc_path.exists():
            shutil.copyfile(sc_path, sc_target)
        with db.tx() as c:
            pid = c.execute(
                "INSERT INTO photo(sha256, rel_path, orig_name, ext, width, height, bytes, taken_at, taken_precision,"
                " exif_json, location_json, people_json, keywords_json, uploader, location_policy, ai_model,"
                " status, sidecar_mtime) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'keep', ?, 'processing', ?)",
                (sha, str(target.relative_to(lib)), f.name, ext, w, h, f.stat().st_size, taken, prec,
                 json.dumps(exif), json.dumps(sc.location) if sc.location else None,
                 json.dumps(sc.people), json.dumps(sc.keywords), uploader, sc.model,
                 # mtime of the library copy: the worker re-reads a sidecar only when it is newer
                 sc_target.stat().st_mtime if sc_target.exists() else None),
            ).lastrowid
            for field, d in (("title", sc.title), ("description", sc.description)):
                for lang, body in d.items():
                    if body:
                        c.execute("INSERT INTO text_version(photo_id, field, lang, body, author, source)"
                                  " VALUES (?,?,?,?,?, 'import')", (pid, field, lang, body, f"ai:{sc.model or 'import'}"))
        new.append((pid, target, sha, f"{taken or '9999'}|{f.name}"))
        log.info("imported %s -> %s", f.name, target.relative_to(lib))
    if not new:
        return []
    doms = derive_many(cfg, [(pid, p, sha) for pid, p, sha, _ in new], workers=workers)
    new.sort(key=lambda x: x[3])
    with db.tx() as c:
        for pid, dom in doms.items():
            c.execute("UPDATE photo SET dominant_rgb=?, status='ready' WHERE id=?", (dom, pid))
        append_photos_to_pages(c, [pid for pid, *_ in new], per_page)
    return [pid for pid, *_ in new]
