import json

import pytest

from joba_alben import album, sidecar
from joba_alben.album import OpError


def layout(db):
    return [[p["id"] for p in pg["photos"]] for pg in album.album_state(db, {})["pages"]]


def page_ids(db):
    return [r[0] for r in db.q("SELECT id FROM page ORDER BY position")]


def dense(db):
    for pg in page_ids(db):
        pos = [r[0] for r in db.q("SELECT position FROM photo WHERE page_id=? AND deleted_at IS NULL ORDER BY position", (pg,))]
        assert pos == list(range(len(pos)))
    assert [r[0] for r in db.q("SELECT position FROM page ORDER BY position")] == list(range(len(page_ids(db))))


def test_import_placement(state):
    assert layout(state.db) == [[1, 2, 3], [4, 5, 6]]
    d = album.photo_detail(state.db, 1, {})
    assert d["title"] == {"de": "Titel 0", "en": "Title 0"}
    assert d["people"] == ["Anna", "Max"]
    assert d["location"]["likely"] is True and d["location"]["city"] == "Malcesine"
    assert d["taken"] == "2024-07" and d["taken_precision"] == "month"
    assert "Hafen" in d["keywords"]


def test_move_between_pages_and_undo(state):
    db = state.db
    p1, p2 = page_ids(db)
    album.apply_op(db, {"op": "move", "photo": 2, "to_page": p2, "to_index": 0}, "ute@x")
    assert layout(db) == [[1, 3], [2, 4, 5, 6]]
    dense(db)
    album.undo_last(db, "ute@x")
    assert layout(db) == [[1, 2, 3], [4, 5, 6]]
    dense(db)


def test_undo_refused_after_concurrent_move(state):
    db = state.db
    p1, p2 = page_ids(db)
    album.apply_op(db, {"op": "move", "photo": 2, "to_page": p2, "to_index": 0}, "ute@x")
    album.apply_op(db, {"op": "move", "photo": 2, "to_page": p2, "to_index": 3}, "bea@x")
    with pytest.raises(OpError, match="moved_since"):
        album.undo_last(db, "ute@x")


def test_pages_add_remove_move(state):
    db = state.db
    r = album.apply_op(db, {"op": "page.add", "at_position": 1}, "ute@x")
    new = r.op["page"]
    assert page_ids(db)[1] == new
    p1 = page_ids(db)[0]
    with pytest.raises(OpError, match="page_not_empty"):
        album.apply_op(db, {"op": "page.remove", "page": p1}, "ute@x")
    album.apply_op(db, {"op": "page.move", "page": new, "to_position": 2}, "ute@x")
    assert page_ids(db)[2] == new
    album.apply_op(db, {"op": "page.remove", "page": new}, "ute@x")
    assert new not in page_ids(db)
    album.undo_last(db, "ute@x")  # re-adds the page with the same id
    assert page_ids(db)[2] == new
    dense(db)


def test_delete_restore(state):
    db = state.db
    album.apply_op(db, {"op": "photo.delete", "photo": 1}, "admin@x")
    assert layout(db) == [[2, 3], [4, 5, 6]]
    album.undo_last(db, "admin@x")
    assert layout(db) == [[1, 2, 3], [4, 5, 6]]


def test_rollback(state):
    db = state.db
    p1, p2 = page_ids(db)
    rev0 = db.album_rev()
    album.apply_op(db, {"op": "move", "photo": 1, "to_page": p2, "to_index": 1}, "ute@x")
    album.apply_op(db, {"op": "move", "photo": 6, "to_page": p1, "to_index": 0}, "bea@x")
    album.apply_op(db, {"op": "page.add", "at_position": 0}, "bea@x")
    album.rollback_to(db, rev0, "admin@x")
    assert layout(db) == [[1, 2, 3], [4, 5, 6]]


def test_text_versions_conflict_and_restore(state):
    db = state.db
    cur = album.text_history(db, 1, None, "title", "de", {})[0]
    r = album.save_text(db, photo_id=1, page_id=None, field="title", lang="de", body="Neu", author="ute@x", parent_id=cur["id"])
    with pytest.raises(OpError, match="conflict"):
        album.save_text(db, photo_id=1, page_id=None, field="title", lang="de", body="Anders", author="bea@x", parent_id=cur["id"])
    album.save_text(db, photo_id=1, page_id=None, field="title", lang="de", body=cur["body"], author="bea@x", parent_id=r["id"])
    hist = album.text_history(db, 1, None, "title", "de", {})
    assert [h["body"] for h in hist] == ["Titel 0", "Neu", "Titel 0"]


def test_ai_text_never_displaces_human_edit(state):
    db = state.db
    cur = album.text_history(db, 1, None, "description", "en", {})[0]
    album.save_text(db, photo_id=1, page_id=None, field="description", lang="en", body="Human", author="ute@x", parent_id=cur["id"])
    with db.tx() as c:
        became = album.add_ai_text(c, 1, "description", "en", "AI v2", "m")
    assert not became
    assert album.photo_detail(db, 1, {})["description"]["en"] == "Human"
    assert any(h["body"] == "AI v2" for h in album.text_history(db, 1, None, "description", "en", {}))


def test_api_delete_only_by_uploader_or_admin(ute):
    r = ute.post("/api/op", json={"op": "photo.delete", "photo": 1})
    assert r.status_code == 403


def test_api_op_and_undo(ute, state):
    p2 = page_ids(state.db)[1]
    r = ute.post("/api/op", json={"op": "move", "photo": 1, "to_page": p2, "to_index": 0})
    assert r.status_code == 200
    assert ute.post("/api/undo").status_code == 200
    assert layout(state.db)[0] == [1, 2, 3]
    assert ute.post("/api/undo").json()["error"] == "nothing_to_undo"


def test_api_text_conflict_returns_current(ute, state):
    cur = ute.get("/api/history?photo=2&field=title&lang=de").json()[0]["id"]
    assert ute.post("/api/text", json={"photo": 2, "field": "title", "lang": "de", "body": "A", "parent": cur}).status_code == 200
    r = ute.post("/api/text", json={"photo": 2, "field": "title", "lang": "de", "body": "B", "parent": cur})
    assert r.status_code == 409 and r.json()["current"]["body"] == "A"


def test_download_original(ute, state):
    r = ute.get("/dl/1")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert "2024-07_Titel-0.jpg" in r.headers["content-disposition"]


def test_feedback_mailed(ute, state):
    r = ute.post("/api/feedback", json={"category": "idea", "body": "Toll!", "context": {"page": "3"}})
    assert r.status_code == 200
    m = state.mailer.outbox[-1]
    assert m["To"] == "admin@example.org" and "Toll!" in m.get_content() and m["Reply-To"] == "ute@example.org"


def test_sidecar_parser_year_only():
    sc = sidecar.parse("## Technical Data\n\n- Date taken: 2024\n\n## Title\n\nX\n")
    assert sidecar.taken_to_iso(sc.taken) == ("2024", "year")
    assert sc.title == {"en": "X"}


def test_import_and_upload_work_without_fotoarchiv(cfg, tmp_path):
    """Joba_Fotoarchiv is optional: no sidecars, fotoarchiv disabled -> photos import, texts stay empty."""
    from PIL import Image
    from joba_alben.db import Database
    from joba_alben.importer import import_folder
    src = tmp_path / "plain"
    src.mkdir()
    exif = Image.Exif()
    exif[0x0132] = "2024:07:14 12:00:00"      # DateTime (fallback when no sidecar)
    Image.new("RGB", (64, 48), (1, 2, 3)).save(src / "a.jpg", exif=exif)
    db = Database(tmp_path / "plain.sqlite3")
    assert cfg["fotoarchiv"]["enabled"] is False
    ids = import_folder(cfg, db, src, "admin@example.org", per_page=4, workers=1)
    d = album.photo_detail(db, ids[0], {})
    assert d["status"] == "ready" and d["title"] == {} and d["people"] == []


def test_trash_admin_only_and_restore(cfg, state, client):
    from conftest import ORIGIN, login
    from fastapi.testclient import TestClient
    admin = TestClient(client.app, base_url=ORIGIN)
    csrf = login(admin, state, "admin@example.org")
    admin.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    assert admin.post("/api/op", json={"op": "photo.delete", "photo": 3}).status_code == 200
    trash = admin.get("/api/trash").json()
    assert [t["id"] for t in trash] == [3] and trash[0]["deleted_by"] == "Admin"
    ute = TestClient(client.app, base_url=ORIGIN)
    login(ute, state, "ute@example.org")
    assert ute.get("/api/trash").status_code == 403
    assert admin.post("/api/op", json={"op": "photo.restore", "photo": 3}).status_code == 200
    assert admin.get("/api/trash").json() == []
