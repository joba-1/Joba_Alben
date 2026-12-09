"""spec-auth R4, R5, R6, R11 and the access-request form."""

import time

import pytest
from fastapi.testclient import TestClient

from conftest import ORIGIN


def test_media_requires_login(client, state):
    sha = state.db.q1("SELECT sha256 FROM photo LIMIT 1")[0]
    for path in (f"/m/{sha}/thumb.webp", "/dl/1", "/api/album", "/api/photo/1"):
        assert client.get(path).status_code == 401, path


def test_media_allowlisted_variants_only(ute, state):
    sha = state.db.q1("SELECT sha256 FROM photo LIMIT 1")[0]
    r = ute.get(f"/m/{sha}/thumb.webp")
    assert r.status_code == 200 and r.headers["cache-control"].startswith("private")
    assert ute.get(f"/m/{sha}/../../joba-alben.sqlite3").status_code == 404
    assert ute.get(f"/m/{sha}/original.webp").status_code == 404
    assert ute.get("/m/" + "0" * 64 + "/thumb.webp").status_code == 404


def test_derivatives_have_no_metadata(state, cfg):
    from PIL import Image
    sha = state.db.q1("SELECT sha256 FROM photo LIMIT 1")[0]
    im = Image.open(cfg.data_dir / "derived" / sha / "display.webp")
    assert not im.getexif() and "xmp" not in im.info


def test_post_needs_same_origin(ute):
    r = ute.post("/api/op", json={"op": "page.add"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = ute.post("/api/op", json={"op": "page.add"}, headers={"Origin": ""})
    assert r.status_code == 403


def test_post_needs_csrf_token(ute):
    r = ute.post("/api/op", json={"op": "page.add"}, headers={"X-CSRF-Token": "nope"})
    assert r.status_code == 403


def test_websocket_rejects_foreign_origin(ute):
    with pytest.raises(Exception):
        with ute.websocket_connect("/ws", headers={"Origin": "https://evil.example"}) as ws:
            ws.send_json({"csrf": "x"})
            ws.receive_json()


def test_websocket_push(ute, state):
    csrf = ute.headers["X-CSRF-Token"]
    with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"csrf": csrf})
        hello = ws.receive_json()
        assert hello["t"] == "hello"
        r = ute.post("/api/op", json={"op": "page.add", "at_position": 0})
        assert r.status_code == 200
        msg = ws.receive_json()
        while msg["t"] == "shows":
            msg = ws.receive_json()
        assert msg["t"] == "album.changed" and msg["rev"] == r.json()["rev"]


def test_forwarded_for_only_from_trusted_proxy(client, state):
    # TestClient peer is "testclient": not trusted, so X-Forwarded-For must be ignored
    client.post("/login/code", data={"email": "ute@example.org"},
                headers={"Origin": ORIGIN, "X-Forwarded-For": "1.2.3.4"})
    assert state.sdb.q1("SELECT ip FROM login_code ORDER BY id DESC LIMIT 1")["ip"] != "1.2.3.4"


def test_security_headers(client):
    r = client.get("/login")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "noindex" in r.headers["x-robots-tag"]


def test_stored_text_is_not_html(ute, state):
    payload = '<img src=x onerror=alert(1)><script>alert(2)</script>'
    pid = state.db.q1("SELECT id FROM photo LIMIT 1")[0]
    cur = ute.get(f"/api/history?photo={pid}&field=title&lang=de").json()[0]["id"]
    assert ute.post("/api/text", json={"photo": pid, "field": "title", "lang": "de", "body": payload, "parent": cur}).status_code == 200
    # API returns it as data; the app shell never renders it server-side
    shell = ute.get("/").text
    assert "onerror" not in shell
    assert ute.get(f"/api/photo/{pid}").json()["title"]["de"] == payload


def test_boot_json_cannot_break_out(cfg, state):
    from joba_alben.web import create_app
    cfg.raw["instance"]["title"] = "</script><script>alert(1)</script>"
    c = TestClient(create_app(cfg, state), base_url=ORIGIN)
    from conftest import login
    login(c, state, "ute@example.org")
    assert "</script><script>alert(1)" not in c.get("/").text


# ---------------------------------------------------------------- access requests
def _form(client):
    import re
    page = client.get("/request-access").text
    return re.search(r'name="ts" value="([^"]+)"', page).group(1)


def test_access_request_flow(client, state, monkeypatch):
    ts = _form(client)
    monkeypatch.setattr(time, "time", lambda real=time.time: real() + 5)
    r = client.post("/request-access", data={"name": "Eve", "email": "eve@example.org", "message": "hi", "ts": ts},
                    headers={"Origin": ORIGIN})
    assert r.status_code == 200
    assert state.db.q1("SELECT count(*) FROM access_request")[0] == 1
    assert state.mailer.outbox[-1]["To"] == "admin@example.org"


def test_access_request_bot_traps(client, state):
    ts = _form(client)
    # too fast
    client.post("/request-access", data={"name": "Bot", "email": "b@x.org", "ts": ts}, headers={"Origin": ORIGIN})
    # honeypot
    client.post("/request-access", data={"name": "Bot", "email": "b@x.org", "ts": ts, "website": "x"}, headers={"Origin": ORIGIN})
    assert state.db.q1("SELECT count(*) FROM access_request")[0] == 0


def test_private_album_has_no_request_form(cfg, state):
    from joba_alben.web import create_app
    cfg.raw["instance"]["visibility"] = "private"
    c = TestClient(create_app(cfg, state), base_url=ORIGIN)
    assert c.get("/request-access").status_code == 404
    assert "request-access" not in c.get("/login").text
