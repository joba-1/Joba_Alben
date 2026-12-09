import hashlib
import io
import json
import shutil
import subprocess

import pytest
from PIL import Image

from joba_alben.worker import Worker


def jpeg_bytes(color=(10, 200, 30), gps=False) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color).save(buf, "JPEG", quality=85)
    data = buf.getvalue()
    if gps and shutil.which("exiftool"):
        p = subprocess.run(["exiftool", "-q", "-GPSLatitude=43.27", "-GPSLatitudeRef=N", "-GPSLongitude=6.64",
                            "-GPSLongitudeRef=E", "-DateTimeOriginal=2026:07:14 12:00:00", "-o", "-", "-"],
                           input=data, capture_output=True, check=True)
        data = p.stdout
    return data


def upload(client, data: bytes, name="x.jpg", location="remove", chunk=1000, batch="b1"):
    sha = hashlib.sha256(data).hexdigest()
    r = client.post("/api/uploads", json={"name": name, "size": len(data), "sha256": sha, "location": location, "batch": batch})
    if r.status_code != 201:
        return r
    uid, off = r.json()["id"], r.json()["offset"]
    while off < len(data):
        r = client.patch(f"/api/uploads/{uid}", content=data[off:off + chunk], headers={"Upload-Offset": str(off)})
        assert r.status_code == 204, r.text
        off = int(r.headers["upload-offset"])
    return client.post(f"/api/uploads/{uid}/complete")


def run_jobs(state):
    w = Worker(state.cfg, state.db)
    while w.run_once():
        pass
    return w


def test_full_upload_appears_in_album(ute, state):
    r = upload(ute, jpeg_bytes())
    assert r.status_code == 200, r.text
    pid = r.json()["photo_id"]
    ids = [p["id"] for pg in ute.get("/api/album").json()["pages"] for p in pg["photos"]]
    assert pid not in ids  # hidden until derivatives exist
    run_jobs(state)
    ids = [p["id"] for pg in ute.get("/api/album").json()["pages"] for p in pg["photos"]]
    assert pid in ids
    d = ute.get(f"/api/photo/{pid}").json()
    assert d["uploader_email"] == "ute@example.org" and d["status"] == "ready"


def test_batch_fills_one_page(ute, state):
    pages_before = len(ute.get("/api/album").json()["pages"])
    for i in range(5):
        assert upload(ute, jpeg_bytes((i * 40, 0, 0))).status_code == 200
    run_jobs(state)
    pages = ute.get("/api/album").json()["pages"]
    assert len(pages) == pages_before + 2  # 4 per new page
    assert len(pages[-2]["photos"]) == 4 and len(pages[-1]["photos"]) == 1


def test_resume_and_offset_mismatch(ute):
    data = jpeg_bytes()
    sha = hashlib.sha256(data).hexdigest()
    r = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": sha, "location": "keep"})
    uid = r.json()["id"]
    assert ute.patch(f"/api/uploads/{uid}", content=data[:500], headers={"Upload-Offset": "0"}).status_code == 204
    r = ute.patch(f"/api/uploads/{uid}", content=data[:500], headers={"Upload-Offset": "0"})
    assert r.status_code == 409 and r.headers["upload-offset"] == "500"
    # "reload": creating again with the same content resumes the same upload
    r = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": sha, "location": "keep"})
    assert r.json() == {"id": uid, "offset": 500}
    assert ute.head(f"/api/uploads/{uid}").headers["upload-offset"] == "500"


def test_other_user_cannot_touch_upload(ute, client, state):
    data = jpeg_bytes()
    uid = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "location": "keep"}).json()["id"]
    from conftest import ORIGIN, login
    from fastapi.testclient import TestClient
    bea = TestClient(client.app, base_url=ORIGIN)
    csrf = login(bea, state, "bea@example.org")
    bea.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    assert bea.patch(f"/api/uploads/{uid}", content=b"x", headers={"Upload-Offset": "0"}).status_code == 404
    assert bea.delete(f"/api/uploads/{uid}").status_code == 404


def test_duplicate_detected(ute, state):
    data = jpeg_bytes((1, 2, 3))
    assert upload(ute, data, location="keep").status_code == 200
    r = upload(ute, data)
    assert r.status_code == 200 and "duplicate" in r.json()


def test_sha_mismatch_rejected(ute):
    data = jpeg_bytes()
    r = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": "0" * 64, "location": "remove"})
    uid = r.json()["id"]
    ute.patch(f"/api/uploads/{uid}", content=data, headers={"Upload-Offset": "0"})
    r = ute.post(f"/api/uploads/{uid}/complete")
    assert r.status_code == 409 and r.json()["error"] == "sha_mismatch"


@pytest.mark.parametrize("payload", [b"MZ\x90\x00" + b"\x00" * 2000, b'<svg xmlns="http://www.w3.org/2000/svg"/>'])
def test_non_images_rejected(ute, payload):
    r = upload(ute, payload, name="evil.jpg")
    assert r.status_code == 415


def test_limit_reached(ute, state):
    state.cfg.raw["upload"]["max_photos"] = 7  # 6 seeded
    assert upload(ute, jpeg_bytes((5, 5, 5))).status_code == 200
    r = upload(ute, jpeg_bytes((6, 6, 6)))
    assert r.status_code == 409 and r.json()["error"] == "limit_reached"


def test_too_large(ute, state):
    state.cfg.raw["upload"]["max_file_mb"] = 0.001
    r = ute.post("/api/uploads", json={"name": "a.jpg", "size": 5000, "sha256": "a" * 64, "location": "keep"})
    assert r.status_code == 413


@pytest.mark.skipif(not shutil.which("exiftool"), reason="exiftool missing")
def test_gps_removed_before_storing(ute, state):
    data = jpeg_bytes((9, 9, 9), gps=True)
    pid = upload(ute, data, location="remove").json()["photo_id"]
    row = state.db.q1("SELECT rel_path, exif_json FROM photo WHERE id=?", (pid,))
    path = state.cfg.data_dir / "library" / row["rel_path"]
    out = subprocess.run(["exiftool", "-j", "-gps:all", str(path)], capture_output=True, text=True).stdout
    assert "GPSLatitude" not in out
    assert "lat" not in json.loads(row["exif_json"])
    # date survives
    assert state.db.q1("SELECT taken_at FROM photo WHERE id=?", (pid,))[0].startswith("2026-07-14")
    # re-uploading the GPS-carrying original is still recognised as duplicate
    assert "duplicate" in upload(ute, data).json()


@pytest.mark.skipif(not shutil.which("exiftool"), reason="exiftool missing")
def test_gps_kept_and_removable_later(ute, state):
    pid = upload(ute, jpeg_bytes((8, 8, 8), gps=True), location="keep").json()["photo_id"]
    assert "lat" in json.loads(state.db.q1("SELECT exif_json FROM photo WHERE id=?", (pid,))[0])
    assert ute.post(f"/api/photo/{pid}/location").status_code == 200
    row = state.db.q1("SELECT rel_path, exif_json, location_policy FROM photo WHERE id=?", (pid,))
    assert row["location_policy"] == "remove" and "lat" not in json.loads(row["exif_json"])
    out = subprocess.run(["exiftool", "-j", "-gps:all", str(state.cfg.data_dir / "library" / row["rel_path"])],
                         capture_output=True, text=True).stdout
    assert "GPSLatitude" not in out


def test_fotoarchiv_sidecar_reread_keeps_human_edits(ute, state):
    pid = upload(ute, jpeg_bytes((7, 7, 7))).json()["photo_id"]
    run_jobs(state)
    row = state.db.q1("SELECT rel_path FROM photo WHERE id=?", (pid,))
    sc = state.cfg.data_dir / "library" / (row["rel_path"] + ".txt")
    assert "Uploaded by Ute" in sc.read_text()
    assert row["rel_path"].startswith("uploads/")  # Joba_Fotoarchiv's tree holds uploads only
    # a human writes a German title first
    ute.post("/api/text", json={"photo": pid, "field": "title", "lang": "de", "body": "Mein Titel", "parent": None})
    # Joba_Fotoarchiv writes its sidecar
    sc.write_text(sc.read_text() + "\n## Title\n\nAI title\n\n## Titel\n\nKI-Titel\n\n## Description\n\nAI text\n"
                  "\n## People\n\nKnown: Ute\n", encoding="utf-8")
    import os, time
    os.utime(sc, (time.time() + 5, time.time() + 5))
    w = Worker(state.cfg, state.db)
    assert w.reread_sidecars() >= 1
    d = ute.get(f"/api/photo/{pid}").json()
    assert d["title"] == {"de": "Mein Titel", "en": "AI title"}
    assert d["description"]["en"] == "AI text" and d["people"] == ["Ute"] and d["status"] == "ready"


def test_location_choice_is_required(ute):
    data = jpeg_bytes((3, 1, 4))
    r = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    assert r.status_code == 400 and r.json()["error"] == "location_required"


def test_abort_after_complete_is_refused(ute, state):
    data = jpeg_bytes((2, 7, 1))
    sha = hashlib.sha256(data).hexdigest()
    uid = ute.post("/api/uploads", json={"name": "a.jpg", "size": len(data), "sha256": sha, "location": "keep"}).json()["id"]
    ute.patch(f"/api/uploads/{uid}", content=data, headers={"Upload-Offset": "0"})
    pid = ute.post(f"/api/uploads/{uid}/complete").json()["photo_id"]
    r = ute.delete(f"/api/uploads/{uid}")
    assert r.status_code == 409 and r.json() == {"error": "already_complete", "photo_id": pid}
    assert state.db.q1("SELECT state FROM upload WHERE id=?", (uid,))[0] == "complete"
