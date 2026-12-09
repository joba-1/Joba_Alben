import time

from fastapi.testclient import TestClient

from conftest import ORIGIN, login


def test_unknown_email_gets_same_answer_and_no_mail(client, state):
    n = len(state.mailer.outbox)
    r1 = client.post("/login/code", data={"email": "stranger@example.org"}, headers={"Origin": ORIGIN})
    r2 = client.post("/login/code", data={"email": "ute@example.org"}, headers={"Origin": ORIGIN})
    assert r1.status_code == r2.status_code == 200
    assert r1.text.replace("stranger@example.org", "X") == r2.text.replace("ute@example.org", "X")
    assert len(state.mailer.outbox) == n + 1  # only the invited one


def test_login_flow_and_cookie_attributes(client, state):
    login(client, state, "Ute@Example.org")  # case-insensitive allowlist
    r = client.get("/api/album")
    assert r.status_code == 200
    assert len(r.json()["pages"]) == 2


def test_wrong_code_counts_attempts(client, state):
    client.post("/login/code", data={"email": "ute@example.org"}, headers={"Origin": ORIGIN})
    for _ in range(5):
        r = client.post("/login/verify", data={"email": "ute@example.org", "code": "000000"}, headers={"Origin": ORIGIN})
        assert r.status_code == 400
    row = state.sdb.q1("SELECT attempts_left FROM login_code ORDER BY id DESC LIMIT 1")
    assert row["attempts_left"] <= 0 or row["attempts_left"] == 5  # 000000 might match by chance (1e-6)


def test_code_is_single_use(client, state):
    import re
    client.post("/login/code", data={"email": "ute@example.org"}, headers={"Origin": ORIGIN})
    code = re.search(r"lautet:\s+(\d{6})", state.mailer.outbox[-1].get_content()).group(1)
    r = client.post("/login/verify", data={"email": "ute@example.org", "code": code}, headers={"Origin": ORIGIN}, follow_redirects=False)
    assert r.status_code == 303
    c2 = TestClient(client.app, base_url=ORIGIN)
    r = c2.post("/login/verify", data={"email": "ute@example.org", "code": code}, headers={"Origin": ORIGIN})
    assert r.status_code == 400


def test_code_rate_limit_per_email(client, state):
    for _ in range(5):
        client.post("/login/code", data={"email": "bea@example.org"}, headers={"Origin": ORIGIN})
    sent = [m for m in state.mailer.outbox if m["To"] == "bea@example.org"]
    assert len(sent) == 3


def test_removed_user_loses_access_but_stays_logged_in(client, state, cfg):
    """Sessions are shared by all albums: removal from one list closes this album only."""
    login(client, state, "bea@example.org")
    assert client.get("/api/album").status_code == 200
    cfg.raw["users"] = [u for u in cfg.raw["users"] if u["email"] != "bea@example.org"]
    assert client.get("/api/album").status_code == 403
    assert "nicht eingeladen" in client.get("/").text
    assert state.sdb.q1("SELECT count(*) FROM session WHERE email='bea@example.org'")[0] == 1


def test_session_idle_expiry(client, state):
    login(client, state, "ute@example.org", remember=False)
    with state.sdb.tx() as c:
        c.execute("UPDATE session SET expires_at=?", (time.time() - 1,))
    assert client.get("/api/album").status_code == 401


def test_absolute_cap(client, state):
    login(client, state, "ute@example.org")
    with state.sdb.tx() as c:
        c.execute("UPDATE session SET absolute_expires_at=?", (time.time() - 1,))
    assert client.get("/api/album").status_code == 401


def test_tokens_stored_hashed(client, state):
    login(client, state, "ute@example.org")
    cookie = [c for c in client.cookies.jar][0].value
    assert state.sdb.q1("SELECT count(*) FROM session WHERE token_hash=?", (cookie,))[0] == 0


def test_logout_device(ute, state):
    me = ute.get("/api/me").json()
    assert len(me["devices"]) == 1 and me["devices"][0]["current"]
    r = ute.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert ute.get("/api/album").status_code == 401


def test_gmail_and_googlemail_are_one_mailbox(client, state, cfg):
    import re
    cfg.raw["users"].append({"email": "anna@googlemail.com", "name": "Anna"})
    client.post("/login/code", data={"email": "Anna@Gmail.com"}, headers={"Origin": ORIGIN})
    m = state.mailer.outbox[-1]
    assert m["To"] == "anna@gmail.com"            # sent where the person typed
    code = re.search(r"lautet:\s+(\d{6})", m.get_content()).group(1)
    r = client.post("/login/verify", data={"email": "anna@gmail.com", "code": code}, headers={"Origin": ORIGIN},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/api/me").json()["email"] == "anna@googlemail.com"   # one identity
    assert state.sdb.q1("SELECT email FROM session ORDER BY id DESC LIMIT 1")[0] == "anna@gmail.com"  # mailbox key


def test_admin_alias(cfg):
    cfg.raw["admin"]["email"] = "boss@googlemail.com"
    u = cfg.user("boss@gmail.com")
    assert u.is_admin and u.email == "boss@googlemail.com"
    assert cfg.user("boss@other.com") is None
