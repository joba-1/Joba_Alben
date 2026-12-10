"""Guest links (spec-auth §3d): create, log in with a unique name, look/chat/present only, revoke, expire."""
import re
import time

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ORIGIN, login
from joba_alben.cli import main

H = {"Origin": ORIGIN}


def member(app, state, email):
    c = TestClient(app, base_url=ORIGIN)
    csrf = login(c, state, email)
    c.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    return c


def new_link(c, **body):
    r = c.post("/api/guest-links", json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    return d, d["url"].replace(ORIGIN, "")


def guest(app, path, name):
    """A fresh device opening the link and logging in; returns (client, csrf)."""
    g = TestClient(app, base_url=ORIGIN)
    assert "Dein Name" in g.get(path).text
    r = g.post(path, data={"name": name}, headers=H, follow_redirects=False)
    assert r.status_code == 303, r.text
    boot = g.get("/").text
    csrf = re.search(r'"csrf": "([^"]+)"', boot).group(1)
    g.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    return g, csrf


@pytest.fixture
def ute_c(app, state):
    return member(app, state, "ute@example.org")


def test_guest_can_look_but_not_change(app, state, ute_c):
    d, path = new_link(ute_c, label="Nachbarn")
    assert re.fullmatch(r"/g/[\w-]{20,}", path) and d["expires_at"] - time.time() == pytest.approx(24 * 3600, abs=60)
    g, _ = guest(app, path, "Anna")
    boot = g.get("/").text
    assert '"guest": true' in boot and '"name": "Anna"' in boot
    album = g.get("/api/album").json()
    pid = album["pages"][0]["photos"][0]["id"]
    sha = album["pages"][0]["photos"][0]["sha"]
    assert g.get(f"/api/photo/{pid}").status_code == 200
    assert g.get(f"/m/{sha}/thumb.webp").status_code == 200
    assert g.get(f"/api/history?photo={pid}&field=title&lang=de").status_code == 200
    assert g.get("/api/me").json() == {"guest": True, "name": "Anna", "until": d["expires_at"], "devices": []}
    assert g.get("/api/route").status_code == 200        # the travel route is looking, too
    assert g.post("/api/op", json={"op": "photo.delete", "photo": pid}).status_code == 403
    assert g.get("/api/trash").status_code == 403
    # nothing that changes anything, no originals, no own guest links
    assert g.post("/api/text", json={"photo": pid, "field": "title", "lang": "de", "body": "x"}).status_code == 403
    assert g.post("/api/op", json={"op": "page.add", "at": 0}).status_code == 403
    assert g.post("/api/undo").status_code == 403
    assert g.post("/api/feedback", json={"body": "hi"}).status_code == 403
    assert g.post("/api/uploads", json={"name": "a.jpg", "size": 1, "sha256": "0" * 64}).status_code == 403
    assert g.get("/api/uploads").status_code == 403
    assert g.get(f"/dl/{pid}").status_code == 403
    assert g.post(f"/api/photo/{pid}/location").status_code == 403
    assert g.get("/api/guest-links").status_code == 403
    assert g.post("/api/guest-links", json={}).status_code == 403


def test_names_must_be_unique(app, state, ute_c):
    _, path = new_link(ute_c)
    guest(app, path, "Anna")
    for name, err in (("anna", "gibt es hier schon"), ("UTE", "gibt es hier schon"), ("A", "2 bis 40"),
                      ("a@b.de", "2 bis 40")):
        r = TestClient(app, base_url=ORIGIN).post(path, data={"name": name}, headers=H, follow_redirects=False)
        assert r.status_code == 400 and err in r.text, name
    _, other = new_link(ute_c)      # unique across all links of the album
    r = TestClient(app, base_url=ORIGIN).post(other, data={"name": " Anna "}, headers=H, follow_redirects=False)
    assert r.status_code == 400


def test_link_used_by_several_devices_and_capped(app, state, ute_c, cfg):
    cfg.raw["guests"]["max_per_link"] = 2
    _, path = new_link(ute_c)
    guest(app, path, "Anna")
    guest(app, path, "Ben")
    r = TestClient(app, base_url=ORIGIN).post(path, data={"name": "Cleo"}, headers=H, follow_redirects=False)
    assert r.status_code == 403 and "zu viele Geräte" in r.text


def test_revoke_by_issuer_or_admin_only(app, state, ute_c):
    d, path = new_link(ute_c)
    g, _ = guest(app, path, "Anna")
    bea = member(app, state, "bea@example.org")
    assert bea.get("/api/guest-links").json()["links"] == []          # only one's own links
    assert bea.post(f"/api/guest-links/{d['id']}/revoke").status_code == 403
    admin = member(app, state, "admin@example.org")
    assert [l["id"] for l in admin.get("/api/guest-links").json()["links"]] == [d["id"]]
    links = ute_c.get("/api/guest-links").json()["links"]
    assert links[0]["guests"][0]["name"] == "Anna"
    assert ute_c.post(f"/api/guest-links/{d['id']}/revoke").status_code == 200
    assert g.get("/api/album").status_code == 401
    r = g.get("/")
    assert r.status_code == 403 and "beendet" in r.text
    assert TestClient(app, base_url=ORIGIN).get(path).status_code == 404
    # the admin revokes somebody else's link
    d2, path2 = new_link(ute_c)
    g2, _ = guest(app, path2, "Ben")
    assert admin.post(f"/api/guest-links/{d2['id']}/revoke").status_code == 200
    assert g2.get("/api/album").status_code == 401


def test_link_and_guest_login_expire_together(app, state, ute_c):
    d, path = new_link(ute_c)
    g, _ = guest(app, path, "Anna")
    with state.db.tx() as c:
        c.execute("UPDATE guest_link SET expires_at=? WHERE id=?", (time.time() - 1, d["id"]))
    assert g.get("/api/album").status_code == 401
    assert "abgelaufen" in TestClient(app, base_url=ORIGIN).get(path).text
    # the name is free again
    _, path2 = new_link(ute_c)
    guest(app, path2, "Anna")


def test_issuer_removed_from_users_takes_links_along(app, state, ute_c, cfg):
    _, path = new_link(ute_c)
    g, _ = guest(app, path, "Anna")
    cfg.raw["users"] = [u for u in cfg.raw["users"] if u["email"] != "ute@example.org"]
    assert g.get("/api/album").status_code == 401


def test_link_by_mail(app, state, ute_c):
    n = len(state.mailer.outbox)
    d, path = new_link(ute_c, mail_to=["Anna@Example.org", "ben@example.org"], note="Hier die Fotos vom Fest!")
    assert d["mailed_to"] == ["anna@example.org", "ben@example.org"]
    mails = list(state.mailer.outbox)[n:]
    assert {m["To"] for m in mails} == {"anna@example.org", "ben@example.org"}
    body = mails[0].get_content()
    assert ORIGIN + path in body and "Hier die Fotos vom Fest!" in body and "Ute" in mails[0]["Subject"]
    assert mails[0]["Reply-To"] == "ute@example.org"
    assert ute_c.post("/api/guest-links", json={"mail_to": ["kein-mail"]}).status_code == 400


def test_member_login_wins_and_member_skips_guest_page(app, state, ute_c):
    _, path = new_link(ute_c)
    r = ute_c.get(path, follow_redirects=False)
    assert r.status_code == 303                                          # members go straight to the album


def test_guest_logout_ends_the_device(app, state, ute_c):
    _, path = new_link(ute_c)
    g, _ = guest(app, path, "Anna")
    r = g.post("/logout")
    assert r.status_code == 200 and "abgemeldet" in r.text
    assert g.get("/api/album").status_code == 401
    guest(app, path, "Anna")                                             # name free, link still valid


def test_guest_chats_and_presents(app, state, ute_c):
    _, path = new_link(ute_c)
    g, gcsrf = guest(app, path, "Anna")
    ucsrf = ute_c.headers["X-CSRF-Token"]
    with g.websocket_connect("/ws", headers=H) as wg, ute_c.websocket_connect("/ws", headers=H) as wu:
        wg.send_json({"csrf": gcsrf})
        wu.send_json({"csrf": ucsrf})
        wg.send_json({"t": "show.start"})
        sid = next(m for m in iter(wg.receive_json, None) if m["t"] == "show.joined")["show"]
        wu.send_json({"t": "show.join", "show": sid})
        while (m := wu.receive_json())["t"] != "show.joined":
            pass
        wg.send_json({"t": "chat", "text": "Hallo zusammen"})
        while (m := wu.receive_json())["t"] != "chat":
            pass
        assert m["name"] == "Anna" and m["guest"] and m["user"].startswith("guest:")
        assert len(state.live.shows) == 1
        lid = state.db.q1("SELECT id FROM guest_link")[0]
        assert ute_c.post(f"/api/guest-links/{lid}/revoke").status_code == 200
        while (m := wu.receive_json())["t"] != "show.ended":
            pass
        assert state.live.shows == {}                                    # the revoked guest's show ends at once
    row = state.db.q1("SELECT author FROM chat_msg ORDER BY id DESC LIMIT 1")
    assert row["author"].startswith("guest:")


def test_cli_lists_and_revokes(app, state, ute_c, cfg, tmp_path, capsys):
    d, path = new_link(ute_c, label="Nachbarn")
    g, _ = guest(app, path, "Anna")
    f = tmp_path / "inst.yaml"
    f.write_text(yaml.safe_dump(cfg.raw), encoding="utf-8")
    main(["--config", str(f), "guests"])
    out = capsys.readouterr().out
    assert f"#{d['id']} active" in out and "„Nachbarn“" in out and "guest Anna" in out
    main(["--config", str(f), "guests", "--revoke", str(d["id"])])
    assert "revoked" in capsys.readouterr().out
    assert g.get("/api/album").status_code == 401
    main(["--config", str(f), "guests"])
    assert "no active guest links" in capsys.readouterr().out


def test_guest_links_can_be_switched_off(app, state, ute_c, cfg):
    cfg.raw["guests"]["enabled"] = False
    assert ute_c.post("/api/guest-links", json={}).status_code == 403
