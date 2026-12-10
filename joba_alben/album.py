"""Album state, arrangement operations with undo, versioned texts (docs/spec-data.md)."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass

from .db import Database

LANGS = ("de", "en")
MAX_TEXT = {"title": 200, "description": 5000, "page_title": 200, "album_description": 3000}


class OpError(Exception):
    """Invalid or refused operation; message is a stable code for the UI."""


@dataclass
class OpResult:
    rev: int
    op: dict
    log_id: int


# ---------------------------------------------------------------- reading
def current_texts(db: Database, photo_ids: list[int] | None = None) -> dict[int, dict]:
    """{photo_id: {"title": {"de":..., "en":...}, "description": {...}}} (newest version wins)."""
    sql = ("SELECT tv.photo_id, tv.field, tv.lang, tv.body, tv.id FROM text_version tv"
           " JOIN (SELECT photo_id, field, lang, max(id) mid FROM text_version"
           "       WHERE photo_id IS NOT NULL GROUP BY photo_id, field, lang) m ON tv.id = m.mid")
    out: dict[int, dict] = {}
    for r in db.q(sql):
        if photo_ids is not None and r["photo_id"] not in photo_ids:
            continue
        out.setdefault(r["photo_id"], {}).setdefault(r["field"], {})[r["lang"]] = r["body"]
    return out


def page_titles(db: Database) -> dict[int, dict]:
    sql = ("SELECT tv.page_id, tv.lang, tv.body FROM text_version tv"
           " JOIN (SELECT page_id, lang, max(id) mid FROM text_version WHERE page_id IS NOT NULL"
           "       GROUP BY page_id, lang) m ON tv.id = m.mid")
    out: dict[int, dict] = {}
    for r in db.q(sql):
        out.setdefault(r["page_id"], {})[r["lang"]] = r["body"]
    return out


def album_description(db: Database) -> dict:
    """{lang: body} of the current album description (versioned like every text)."""
    out = {}
    for r in db.q("SELECT tv.lang, tv.body FROM text_version tv JOIN (SELECT lang, max(id) mid FROM text_version"
                  " WHERE field='album_description' GROUP BY lang) m ON tv.id=m.mid"):
        if r["body"]:
            out[r["lang"]] = r["body"]
    return out


def album_state(db: Database, names: dict[str, str]) -> dict:
    """Everything the client needs to render the album (small: a few KB per 100 photos)."""
    rev = db.album_rev()
    texts = current_texts(db)
    ptitles = page_titles(db)
    pages = []
    for p in db.q("SELECT id, position FROM page ORDER BY position"):
        photos = []
        for ph in db.q("SELECT id, sha256, width, height, dominant_rgb, status, uploader, taken_at,"
                       " taken_precision FROM photo WHERE page_id=? AND deleted_at IS NULL AND status<>'new'"
                       " ORDER BY position",
                       (p["id"],)):
            t = texts.get(ph["id"], {})
            photos.append({
                "id": ph["id"], "sha": ph["sha256"], "w": ph["width"], "h": ph["height"],
                "color": ph["dominant_rgb"], "status": ph["status"],
                "title": t.get("title", {}),
                "uploader": names.get(ph["uploader"], ph["uploader"].split("@")[0]),
                "uploader_email": ph["uploader"],
                "taken": ph["taken_at"], "taken_precision": ph["taken_precision"],
            })
        pages.append({"id": p["id"], "title": ptitles.get(p["id"], {}), "photos": photos})
    return {"rev": rev, "pages": pages, "description": album_description(db)}


def photo_detail(db: Database, photo_id: int, names: dict[str, str]) -> dict | None:
    ph = db.q1("SELECT * FROM photo WHERE id=?", (photo_id,))
    if not ph:
        return None
    t = current_texts(db, [photo_id]).get(photo_id, {})
    cur_ids = {}
    for r in db.q("SELECT field, lang, max(id) mid FROM text_version WHERE photo_id=? GROUP BY field, lang",
                  (photo_id,)):
        cur_ids.setdefault(r["field"], {})[r["lang"]] = r["mid"]
    loc = json.loads(ph["location_json"]) if ph["location_json"] and ph["location_policy"] == "keep" else None
    exif = json.loads(ph["exif_json"] or "{}")
    if ph["location_policy"] != "keep":
        exif.pop("lat", None)
        exif.pop("lon", None)
    page = db.q1("SELECT position FROM page WHERE id=?", (ph["page_id"],)) if ph["page_id"] else None
    return {
        "id": ph["id"], "sha": ph["sha256"], "w": ph["width"], "h": ph["height"],
        "ext": ph["ext"], "bytes": ph["bytes"], "orig_name": ph["orig_name"],
        "taken": ph["taken_at"], "taken_precision": ph["taken_precision"],
        "title": t.get("title", {}), "description": t.get("description", {}),
        "version_ids": cur_ids,
        "people": json.loads(ph["people_json"]), "keywords": json.loads(ph["keywords_json"]),
        "location": loc, "exif": exif, "status": ph["status"], "ai_model": ph["ai_model"],
        "uploader": names.get(ph["uploader"], ph["uploader"].split("@")[0]),
        "uploader_email": ph["uploader"], "location_policy": ph["location_policy"],
        "page": page["position"] if page else None, "deleted": bool(ph["deleted_at"]),
    }


def text_history(db: Database, photo_id: int | None, page_id: int | None, field: str, lang: str,
                 names: dict[str, str]) -> list[dict]:
    if field == "album_description":
        rows = db.q("SELECT id, body, author, source, created_at, parent_id FROM text_version"
                    " WHERE field=? AND lang=? ORDER BY id DESC", (field, lang))
        return [{**dict(r), "author_name": names.get(r["author"], r["author"])} for r in rows]
    col, val = ("photo_id", photo_id) if photo_id is not None else ("page_id", page_id)
    rows = db.q(f"SELECT id, body, author, source, created_at, parent_id FROM text_version"
                f" WHERE {col}=? AND field=? AND lang=? ORDER BY id DESC", (val, field, lang))
    return [{**dict(r), "author_name": names.get(r["author"], r["author"])} for r in rows]


# ---------------------------------------------------------------- texts
def save_text(db: Database, *, photo_id: int | None, page_id: int | None, field: str, lang: str,
              body: str, author: str, parent_id: int | None, source: str = "user") -> dict:
    """Append a version. Raises OpError('conflict') if parent_id is not the current version."""
    if lang not in LANGS or field not in MAX_TEXT:
        raise OpError("bad_field")
    if field == "album_description":
        if photo_id is not None or page_id is not None:
            raise OpError("bad_target")
        return _save_album_text(db, lang, body, author, parent_id, source)
    if (photo_id is None) == (page_id is None):
        raise OpError("bad_target")
    if field == "page_title" and page_id is None or field != "page_title" and photo_id is None:
        raise OpError("bad_field")
    body = (body or "").replace("\r\n", "\n").strip()
    if len(body) > MAX_TEXT[field]:
        raise OpError("too_long")
    col, val = ("photo_id", photo_id) if photo_id is not None else ("page_id", page_id)
    with db.tx() as c:
        exists = c.execute(f"SELECT 1 FROM {'photo' if photo_id is not None else 'page'} WHERE id=?",
                           (val,)).fetchone()
        if not exists:
            raise OpError("not_found")
        cur = c.execute(f"SELECT id, body FROM text_version WHERE {col}=? AND field=? AND lang=?"
                        f" ORDER BY id DESC LIMIT 1", (val, field, lang)).fetchone()
        cur_id = cur["id"] if cur else None
        if cur_id != parent_id:
            raise OpError("conflict")
        if cur and cur["body"] == body:
            return {"id": cur_id, "unchanged": True}
        vid = c.execute(f"INSERT INTO text_version({col}, field, lang, body, author, source, parent_id)"
                        f" VALUES (?,?,?,?,?,?,?)", (val, field, lang, body, author, source, parent_id)).lastrowid
    return {"id": vid, "unchanged": False}


def _save_album_text(db: Database, lang: str, body: str, author: str, parent_id, source: str) -> dict:
    body = (body or "").replace("\r\n", "\n").strip()
    if len(body) > MAX_TEXT["album_description"]:
        raise OpError("too_long")
    with db.tx() as c:
        cur = c.execute("SELECT id, body FROM text_version WHERE field='album_description' AND lang=?"
                        " ORDER BY id DESC LIMIT 1", (lang,)).fetchone()
        if (cur["id"] if cur else None) != parent_id:
            raise OpError("conflict")
        if cur and cur["body"] == body:
            return {"id": cur["id"], "unchanged": True}
        vid = c.execute("INSERT INTO text_version(field, lang, body, author, source, parent_id)"
                        " VALUES ('album_description', ?, ?, ?, ?, ?)", (lang, body, author, source, parent_id)).lastrowid
    return {"id": vid, "unchanged": False}


def add_ai_text(c: sqlite3.Connection, photo_id: int, field: str, lang: str, body: str, model: str) -> bool:
    """Insert an AI text; never displaces a human edit (spec-data §2). Returns True if it became current."""
    cur = c.execute("SELECT id, body, source, created_at FROM text_version WHERE photo_id=? AND field=?"
                    " AND lang=? ORDER BY id DESC LIMIT 1", (photo_id, field, lang)).fetchone()
    if cur and cur["body"] == body:
        return False
    if cur and cur["source"] == "user":
        # store as history only: give it an older id slot by re-inserting the user's version on top
        c.execute("INSERT INTO text_version(photo_id, field, lang, body, author, source, created_at, parent_id)"
                  " VALUES (?,?,?,?,?, 'ai', ?, ?)",
                  (photo_id, field, lang, body, f"ai:{model}", cur["created_at"], cur["id"]))
        c.execute("INSERT INTO text_version(photo_id, field, lang, body, author, source, created_at, parent_id)"
                  " SELECT photo_id, field, lang, body, author, source, created_at, id FROM text_version WHERE id=?",
                  (cur["id"],))
        return False
    c.execute("INSERT INTO text_version(photo_id, field, lang, body, author, source, parent_id)"
              " VALUES (?,?,?,?,?, 'ai', ?)", (photo_id, field, lang, body, f"ai:{model}", cur["id"] if cur else None))
    return True


# ---------------------------------------------------------------- arrangement
def _renumber(c: sqlite3.Connection, page_id: int) -> None:
    ids = [r[0] for r in c.execute("SELECT id FROM photo WHERE page_id=? AND deleted_at IS NULL"
                                   " ORDER BY position, id", (page_id,))]
    for i, pid in enumerate(ids):
        c.execute("UPDATE photo SET position=? WHERE id=?", (i, pid))


def _renumber_pages(c: sqlite3.Connection) -> None:
    ids = [r[0] for r in c.execute("SELECT id FROM page ORDER BY position, id")]
    for i, pid in enumerate(ids):
        c.execute("UPDATE page SET position=? WHERE id=?", (i, pid))


def _photo_place(c, photo_id: int):
    r = c.execute("SELECT page_id, position, deleted_at FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not r:
        raise OpError("not_found")
    return r


def _insert_at(c, photo_id: int, page_id: int, index: int) -> int:
    n = c.execute("SELECT count(*) FROM photo WHERE page_id=? AND deleted_at IS NULL AND id<>?",
                  (page_id, photo_id)).fetchone()[0]
    index = max(0, min(int(index), n))
    c.execute("UPDATE photo SET position=position+1 WHERE page_id=? AND deleted_at IS NULL AND position>=? AND id<>?",
              (page_id, index, photo_id))
    c.execute("UPDATE photo SET page_id=?, position=? WHERE id=?", (page_id, index, photo_id))
    _renumber(c, page_id)
    return index


def _apply(c: sqlite3.Connection, op: dict, actor: str) -> dict:
    """Apply one op inside a transaction; return its inverse."""
    k = op.get("op")
    if k == "move":
        pid, to_page = int(op["photo"]), int(op["to_page"])
        cur = _photo_place(c, pid)
        if cur["deleted_at"]:
            raise OpError("deleted")
        if not c.execute("SELECT 1 FROM page WHERE id=?", (to_page,)).fetchone():
            raise OpError("no_page")
        old_page, old_idx = cur["page_id"], cur["position"]
        c.execute("UPDATE photo SET page_id=NULL WHERE id=?", (pid,))
        _renumber(c, old_page)
        new_idx = _insert_at(c, pid, to_page, op.get("to_index", 10**6))
        return {"op": "move", "photo": pid, "to_page": old_page, "to_index": old_idx,
                "_expect": {"page": to_page, "index": new_idx}}
    if k == "page.add":
        n = c.execute("SELECT count(*) FROM page").fetchone()[0]
        at = max(0, min(int(op.get("at_position", n)), n))
        c.execute("UPDATE page SET position=position+1 WHERE position>=?", (at,))
        new_id = c.execute("INSERT INTO page(position) VALUES (?)", (at,)).lastrowid
        op["page"] = new_id
        return {"op": "page.remove", "page": new_id}
    if k == "page.remove":
        pg = int(op["page"])
        row = c.execute("SELECT position FROM page WHERE id=?", (pg,)).fetchone()
        if not row:
            raise OpError("no_page")
        if c.execute("SELECT count(*) FROM photo WHERE page_id=? AND deleted_at IS NULL", (pg,)).fetchone()[0]:
            raise OpError("page_not_empty")
        if c.execute("SELECT count(*) FROM page").fetchone()[0] <= 1:
            raise OpError("last_page")
        # keep the row id stable for undo: re-add uses the same id
        c.execute("DELETE FROM page WHERE id=?", (pg,))  # page-title history keeps its page_id
        _renumber_pages(c)
        return {"op": "page.readd", "page": pg, "at_position": row["position"]}
    if k == "page.readd":  # inverse of page.remove (internal)
        pg, at = int(op["page"]), int(op["at_position"])
        c.execute("UPDATE page SET position=position+1 WHERE position>=?", (at,))
        c.execute("INSERT INTO page(id, position) VALUES (?,?)", (pg, at))
        return {"op": "page.remove", "page": pg}
    if k == "page.move":
        pg = int(op["page"])
        row = c.execute("SELECT position FROM page WHERE id=?", (pg,)).fetchone()
        if not row:
            raise OpError("no_page")
        n = c.execute("SELECT count(*) FROM page").fetchone()[0]
        to = max(0, min(int(op["to_position"]), n - 1))
        ids = [r[0] for r in c.execute("SELECT id FROM page ORDER BY position")]
        ids.remove(pg)
        ids.insert(to, pg)
        for i, x in enumerate(ids):
            c.execute("UPDATE page SET position=? WHERE id=?", (i, x))
        return {"op": "page.move", "page": pg, "to_position": row["position"]}
    if k == "photo.delete":
        pid = int(op["photo"])
        cur = _photo_place(c, pid)
        if cur["deleted_at"]:
            raise OpError("deleted")
        c.execute("UPDATE photo SET deleted_at=datetime('now'), deleted_by=?, page_id=NULL WHERE id=?", (actor, pid))
        _renumber(c, cur["page_id"])
        return {"op": "photo.restore", "photo": pid, "to_page": cur["page_id"], "to_index": cur["position"]}
    if k == "photo.restore":
        pid = int(op["photo"])
        cur = _photo_place(c, pid)
        if not cur["deleted_at"]:
            raise OpError("not_deleted")
        to_page = op.get("to_page")
        if not to_page or not c.execute("SELECT 1 FROM page WHERE id=?", (to_page,)).fetchone():
            to_page = c.execute("SELECT id FROM page ORDER BY position DESC LIMIT 1").fetchone()[0]
        c.execute("UPDATE photo SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (pid,))
        _insert_at(c, pid, int(to_page), op.get("to_index", 10**6))
        return {"op": "photo.delete", "photo": pid}
    raise OpError("bad_op")


PUBLIC_OPS = {"move", "page.add", "page.remove", "page.move", "photo.delete", "photo.restore"}


def apply_op(db: Database, op: dict, author: str, *, base_rev: int | None = None,
             _internal: bool = False) -> OpResult:
    if not _internal and op.get("op") not in PUBLIC_OPS:
        raise OpError("bad_op")
    with db.tx() as c:
        inverse = _apply(c, op, author)  # may add ids to op (page.add)
        rev = db.album_rev(c) + 1
        c.execute("UPDATE meta SET value=? WHERE key='album_rev'", (str(rev),))
        log_id = c.execute("INSERT INTO arrange_log(rev, author, op_json, inverse_json) VALUES (?,?,?,?)",
                           (rev, author, json.dumps(op), json.dumps(inverse))).lastrowid
    return OpResult(rev=rev, op=op, log_id=log_id)


def undo_last(db: Database, author: str) -> OpResult:
    """Undo the author's newest not-yet-undone change (spec-data §3)."""
    row = None
    for r in db.q("SELECT * FROM arrange_log WHERE author=? AND undone_by IS NULL ORDER BY id DESC LIMIT 50",
                  (author,)):
        o = json.loads(r["op_json"])
        if "undo_of" not in o and "rollback_of" not in o:
            row = r
            break
    if not row:
        raise OpError("nothing_to_undo")
    inv = json.loads(row["inverse_json"])
    expect = inv.pop("_expect", None)
    if expect:  # refuse if someone moved the photo since
        cur = db.q1("SELECT page_id, position FROM photo WHERE id=?", (inv["photo"],))
        if not cur or cur["page_id"] != expect["page"]:
            raise OpError("moved_since")
        for r in db.q("SELECT op_json FROM arrange_log WHERE id>?", (row["id"],)):
            if json.loads(r["op_json"]).get("photo") == inv["photo"]:
                raise OpError("moved_since")
    inv["undo_of"] = row["id"]
    res = apply_op(db, inv, author, _internal=True)
    with db.tx() as c:
        c.execute("UPDATE arrange_log SET undone_by=? WHERE id=?", (res.log_id, row["id"]))
    return res


def rollback_to(db: Database, rev: int, author: str) -> int:
    """Admin: apply inverses newest-first down to rev+1. Returns the new rev."""
    rows = db.q("SELECT * FROM arrange_log WHERE rev>? ORDER BY id DESC", (rev,))
    last = db.album_rev()
    for row in rows:
        inv = json.loads(row["inverse_json"])
        inv.pop("_expect", None)
        inv["rollback_of"] = row["id"]
        try:
            last = apply_op(db, inv, author, _internal=True).rev
        except OpError:
            continue
    return last


def append_photos_to_pages(c: sqlite3.Connection, photo_ids: list[int], per_page: int) -> None:
    """New photos go onto new pages at the end of the album, per_page each."""
    n_pages = c.execute("SELECT count(*) FROM page").fetchone()[0]
    for i in range(0, len(photo_ids), per_page):
        chunk = photo_ids[i:i + per_page]
        pg = c.execute("INSERT INTO page(position) VALUES (?)", (n_pages,)).lastrowid
        n_pages += 1
        for j, pid in enumerate(chunk):
            c.execute("UPDATE photo SET page_id=?, position=? WHERE id=?", (pg, j, pid))
    rev = int(c.execute("SELECT value FROM meta WHERE key='album_rev'").fetchone()[0]) + 1
    c.execute("UPDATE meta SET value=? WHERE key='album_rev'", (str(rev),))


# ---------------------------------------------------------------- regroup (admin CLI)
GROUP_RADIUS_M = 400


def _img_number(name: str) -> int | None:
    m = re.match(r"(?i)IMG_(\d+)", name or "")
    return int(m.group(1)) if m else None


def regroup_plan(db: Database, per_page: int = 4) -> list[list[int]]:
    """Pages for all visible photos: in time order, loosely grouped by place.

    - Photos without a date take the date of the photo with the nearest camera number
      (IMG_5709 sits between IMG_5708 and IMG_5710); others without a date go last.
    - A group is a run of photos of one day within GROUP_RADIUS_M of the group's first located
      photo; photos without coordinates stay with their neighbours.
    - Neighbouring groups of the same day share a page while they fit on it together ("loosely").
    - A larger group is spread evenly over as few pages as possible (7 photos: 4 + 3).
    """
    from .routemap import distance_m

    rows = [dict(r) for r in db.q("SELECT ph.id, ph.orig_name, ph.taken_at, ph.exif_json FROM photo ph"
                                  " JOIN page pg ON pg.id=ph.page_id WHERE ph.deleted_at IS NULL"
                                  " ORDER BY pg.position, ph.position")]
    for r in rows:
        e = json.loads(r["exif_json"] or "{}")
        r["ll"] = (float(e["lat"]), float(e["lon"])) if e.get("lat") is not None and e.get("lon") is not None else None
    numbered = [r for r in rows if r["taken_at"] and _img_number(r["orig_name"]) is not None]
    for r in rows:
        n = _img_number(r["orig_name"])
        if not r["taken_at"] and n is not None and numbered:
            r["taken_at"] = min(numbered, key=lambda d: abs(_img_number(d["orig_name"]) - n))["taken_at"]
    rows.sort(key=lambda r: (r["taken_at"] is None, r["taken_at"] or "", _img_number(r["orig_name"]) or 0))

    groups: list[dict] = []
    for r in rows:
        day = (r["taken_at"] or "")[:10]
        g = groups[-1] if groups else None
        if g and g["day"] == day and (r["ll"] is None or g["ll"] is None
                                      or distance_m(g["ll"], r["ll"]) <= GROUP_RADIUS_M):
            g["ids"].append(r["id"])
            g["ll"] = g["ll"] or r["ll"]
        else:
            groups.append({"day": day, "ll": r["ll"], "ids": [r["id"]]})

    pages: list[list[int]] = []
    shared_day = None   # day of the last page if further small groups may join it
    for g in groups:
        ids = g["ids"]
        if shared_day == g["day"] and len(pages[-1]) + len(ids) <= per_page:
            pages[-1].extend(ids)
            continue
        n = -(-len(ids) // per_page)
        size, extra = divmod(len(ids), n)
        at = 0
        for i in range(n):
            k = size + (i < extra)
            pages.append(ids[at:at + k])
            at += k
        shared_day = g["day"] if len(pages[-1]) < per_page else None
    return pages


def apply_layout(db: Database, pages: list[list[int]], author: str) -> int:
    """Put the photos onto pages as planned, through logged ops (rollback-able). Returns the new rev."""
    current = [r["id"] for r in db.q("SELECT id FROM page ORDER BY position")]
    while len(current) < len(pages):
        op = {"op": "page.add", "at_position": len(current)}
        apply_op(db, op, author)
        current.append(op["page"])
    for page_id, ids in zip(current, pages):
        for i, pid in enumerate(ids):
            cur = db.q1("SELECT page_id, position FROM photo WHERE id=?", (pid,))
            if cur["page_id"] != page_id or cur["position"] != i:
                apply_op(db, {"op": "move", "photo": pid, "to_page": page_id, "to_index": i}, author)
    for page_id in current[len(pages):]:
        apply_op(db, {"op": "page.remove", "page": page_id}, author)
    return db.album_rev()
