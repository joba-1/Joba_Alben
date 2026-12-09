"""Start page and shared login across albums (spec-auth §3c)."""
import re

import pytest
import yaml
from fastapi.testclient import TestClient

from joba_alben.config import SESSION_COOKIE, Config
from joba_alben.portal import create_portal_app
from joba_alben.web import AppState, create_app

ORIGIN = "http://testserver"


def album_yaml(base, name, title, visibility, users, admin="admin@example.org"):
    d = {
        "instance": {"name": name, "title": title, "visibility": visibility, "blurb": f"about {name}"},
        "server": {"root_path": f"/album/{name}", "public_origin": ORIGIN, "cookie_secure": False},
        "data": {"dir": str(base / "data" / name)},
        "admin": {"email": admin, "name": "Admin"},
        "users": [{"email": e, "name": n} for e, n in users],
        "mail": {"backend": "log"},
    }
    (base / "etc" / f"{name}.yaml").write_text(yaml.safe_dump(d), encoding="utf-8")


@pytest.fixture
def site(tmp_path):
    (tmp_path / "etc").mkdir()
    album_yaml(tmp_path, "garda", "Gardasee", "public", [("ute@gmail.com", "Ute"), ("bea@example.org", "Bea")])
    album_yaml(tmp_path, "secret", "Geheim", "private", [("ute@googlemail.com", "Ute")])
    album_yaml(tmp_path, "other", "Andere", "public", [("bea@example.org", "Bea")], admin="bea@example.org")
    (tmp_path / "etc" / "garda.photo-sync.yaml").write_text("x: 1\n")      # must be ignored
    pcfg = Config.load(None, {"_kind": "portal", "portal": {"title": "Fotoalben", "albums_dir": str(tmp_path / "etc")},
                              "server": {"root_path": "/album", "public_origin": ORIGIN, "cookie_secure": False},
                              "data": {"dir": str(tmp_path / "data")}, "mail": {"backend": "log"},
                              "admin": {"email": "admin@example.org", "name": "Admin"}})
    papp = create_portal_app(pcfg)
    # mounted under /album like behind Apache: the session cookie has Path=/album/
    from starlette.applications import Starlette
    from starlette.routing import Mount
    portal = TestClient(Starlette(routes=[Mount("/album", app=papp)]), base_url=ORIGIN + "/album")
    return tmp_path, papp, portal


def portal_login(site, email):
    tmp, papp, portal = site
    outbox = papp.state.portal["mailer"].outbox
    n = len(outbox)
    r = portal.post("/_/login/code", data={"email": email}, headers={"Origin": ORIGIN})
    assert r.status_code == 200
    if len(outbox) == n:
        return None
    code = re.search(r"lautet:\s+(\d{6})", outbox[-1].get_content()).group(1)
    r = portal.post("/_/login/verify", data={"email": email, "code": code, "remember": "1"},
                    headers={"Origin": ORIGIN}, follow_redirects=False)
    assert r.status_code == 303
    return portal.cookies.get(SESSION_COOKIE)


def album_client(tmp, name, token):
    cfg = Config.load(tmp / "etc" / f"{name}.yaml")
    c = TestClient(create_app(cfg, AppState(cfg), start_worker=False), base_url=ORIGIN)
    c.cookies.set(SESSION_COOKIE, token)
    return c


def test_anonymous_sees_public_albums_only(site):
    _, _, portal = site
    page = portal.get("/").text
    assert "Gardasee" in page and "Andere" in page and "Geheim" not in page
    assert "request-access" in page and "Anmelden" in page


def test_one_login_for_all_my_albums(site):
    tmp, _, portal = site
    token = portal_login(site, "ute@gmail.com")
    assert token
    page = portal.get("/").text
    mine = page.split("Weitere Alben")[0]
    assert "Gardasee" in mine and "Geheim" in mine          # private album of a member: listed
    assert "Andere" in page.split("Weitere Alben")[1]       # public, not a member: under "other albums"
    # the same session opens both albums - gmail/googlemail spelling included
    assert album_client(tmp, "garda", token).get("/api/album").status_code == 200
    assert album_client(tmp, "secret", token).get("/api/album").status_code == 200
    # ...but not an album whose list does not have the address
    assert album_client(tmp, "other", token).get("/api/album").status_code == 403


def test_login_in_an_album_is_valid_at_the_portal(site):
    tmp, _, portal = site
    cfg = Config.load(tmp / "etc" / "other.yaml")
    st = AppState(cfg)
    c = TestClient(create_app(cfg, st, start_worker=False), base_url=ORIGIN)
    c.post("/login/code", data={"email": "bea@example.org"}, headers={"Origin": ORIGIN})
    code = re.search(r"lautet:\s+(\d{6})", st.mailer.outbox[-1].get_content()).group(1)
    c.post("/login/verify", data={"email": "bea@example.org", "code": code}, headers={"Origin": ORIGIN})
    portal.cookies.set(SESSION_COOKIE, c.cookies.get(SESSION_COOKIE))
    page = portal.get("/").text
    assert "Meine Alben" in page and "Andere" in page.split("Weitere Alben")[0]
    assert re.search(r"1 Mitglied\b", page) and "(mit dir)" not in page    # admin info for the album Bea administers (only her)


def test_strangers_get_no_code(site):
    assert portal_login(site, "stranger@example.org") is None


def test_portal_devices_and_csrf(site):
    tmp, _, portal = site
    portal_login(site, "ute@gmail.com")
    page = portal.get("/_/me").text
    assert "dieses Gerät" in page
    sid = int(re.search(r"/devices/(\d+)/logout", page).group(1)) if "/devices/" in page else None
    assert sid is None   # the current device has no "log out" button, only the main logout
    r = portal.post("/_/devices/1/logout", data={"csrf": "wrong"}, headers={"Origin": ORIGIN})
    assert r.status_code == 403
    r = portal.post("/_/logout", headers={"Origin": ORIGIN}, follow_redirects=False)
    assert r.status_code == 303 and "Anmelden" in portal.get("/").text


def test_reserved_album_names(tmp_path):
    with pytest.raises(ValueError):
        Config.load(None, {"instance": {"name": "portal"}})
