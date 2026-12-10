"""Open items for the admin: `todo`, `requests`, `feedback --done`, `instances` (docs/admin.md)."""
import time

import pytest
import yaml

from joba_alben.cli import main
from joba_alben.mailer import Mailer
from joba_alben.todo import counts, items, open_requests


@pytest.fixture
def cfg_file(cfg, state, tmp_path):
    path = tmp_path / "test.yaml"
    path.write_text(yaml.safe_dump(cfg.raw), encoding="utf-8")
    return str(path)


@pytest.fixture
def sent(monkeypatch):
    mails = []
    monkeypatch.setattr(Mailer, "send", lambda self, to, subject, body, reply_to=None: mails.append((to, subject, body)))
    return mails


def add_request(state, name, email, message=""):
    with state.db.tx() as c:
        return c.execute("INSERT INTO access_request(name, email, message, ts) VALUES (?,?,?,?)",
                         (name, email, message, time.time())).lastrowid


def test_todo_lists_everything_open_with_reactions(cfg, state, cfg_file, capsys):
    rid = add_request(state, "Eve", "eve@example.org", "Ich war auch am Gardasee")
    add_request(state, "Ute", "ute@example.org")                       # already a member, not invited
    with state.db.tx() as c:
        c.execute("INSERT INTO feedback(author, category, body) VALUES ('ute@example.org', 'bug', 'Pfeil fehlt')")
        c.execute("INSERT INTO job(kind, state, last_error, created_at, updated_at) VALUES ('derive', 'failed', 'boom', 1, 1)")
    main(["--config", cfg_file, "todo"])
    out = capsys.readouterr().out
    assert f"Access request #{rid} from Eve <eve@example.org>" in out and "Ich war auch am Gardasee" in out
    assert '- {email: "eve@example.org", name: "Eve"}' in out
    assert "invite --to eve@example.org" in out and f"requests --decline {rid}" in out
    assert "already on users:, not invited yet" in out
    assert "2 member(s) on users: not invited yet" in out
    assert "Feedback #1 from ute@example.org [bug]" in out and "feedback --done 1" in out
    assert "1 failed derive job(s)" in out and "--instance test derive" in out
    assert counts(cfg, state.db.conn) == {"request": 2, "invite": 2, "feedback": 1, "job": 1}


def test_dismiss_and_decline_close_requests(cfg, state, cfg_file, sent, capsys):
    a = add_request(state, "Spam", "spam@example.org")
    b = add_request(state, "Max", "max@example.org")
    main(["--config", cfg_file, "requests", "--dismiss", str(a)])
    assert sent == [] and "dismissed" in capsys.readouterr().out
    main(["--config", cfg_file, "requests", "--decline", str(b), "--dry-run"])
    assert sent == [] and "would mail max@example.org" in capsys.readouterr().out
    assert len(open_requests(state.db.conn)) == 1
    main(["--config", cfg_file, "requests", "--decline", str(b), "--note", "Das Album ist nur für die Familie."])
    assert [(to, subj) for to, subj, _ in sent] == [("max@example.org", "Deine Anfrage: Test")]
    assert "Hallo Max" in sent[0][2] and "nur für die Familie" in sent[0][2] and "Leider" not in sent[0][2]
    assert open_requests(state.db.conn) == []
    main(["--config", cfg_file, "requests", "--decline", str(b)])           # second time: nothing happens
    assert len(sent) == 1 and "declined (mail sent)" in capsys.readouterr().out
    main(["--config", cfg_file, "requests"])
    assert "no open access requests" in capsys.readouterr().out
    main(["--config", cfg_file, "requests", "--all"])
    out = capsys.readouterr().out
    assert "(dismissed " in out and "(declined (mail sent) " in out


def test_feedback_done(state, cfg_file, capsys):
    with state.db.tx() as c:
        c.execute("INSERT INTO feedback(author, category, body) VALUES ('ute@example.org', 'idea', 'Mehr Fotos')")
    main(["--config", cfg_file, "feedback"])
    assert "Mehr Fotos" in capsys.readouterr().out
    main(["--config", cfg_file, "feedback", "--done", "1"])
    main(["--config", cfg_file, "feedback"])
    assert "no open feedback" in capsys.readouterr().out
    main(["--config", cfg_file, "feedback", "--all"])
    assert "(done " in capsys.readouterr().out


def test_derive_closes_failed_derive_jobs(state, cfg_file, capsys):
    with state.db.tx() as c:
        c.execute("INSERT INTO job(kind, state, created_at, updated_at) VALUES ('derive', 'failed', 1, 1)")
    main(["--config", cfg_file, "derive", "--workers", "1"])
    assert "closed 1 failed derive job(s)" in capsys.readouterr().out
    assert state.db.q1("SELECT state FROM job")[0] == "resolved"


def test_open_requests_on_a_database_before_v6(cfg, state):
    """The start page reads albums whose service may still run the previous version."""
    import sqlite3
    add_request(state, "Eve", "eve@example.org")
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE access_request (id INTEGER PRIMARY KEY, name, email, message, ip, ts, notified_at, granted_at)")
    con.execute("INSERT INTO access_request(name, email, ts) VALUES ('Eve', 'eve@example.org', 1)")
    assert len(open_requests(con)) == 1


def test_instances_lists_albums_with_open_counts(cfg, state, tmp_path, capsys):
    etc = tmp_path / "etc"
    etc.mkdir()
    raw = {k: v for k, v in cfg.raw.items() if k != "portal"}   # merged defaults; a portal: key marks the start page
    raw["server"] = dict(raw["server"], root_path="/album/test", port=8199)
    (etc / "test.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    (etc / "test.fotoarchiv.yaml").write_text("x: 1\n")
    add_request(state, "Eve", "eve@example.org")
    main(["instances", "--dir", str(etc)])
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith("test "))
    assert "public" in line and "8199" in line and "1 access request(s), 2 not invited" in line
    assert "fotoarchiv" not in out


def test_request_of_a_member_who_logged_in_only_needs_dismissing(cfg, state, capsys):
    rid = add_request(state, "Bea", "bea@example.org")
    with state.sdb.tx() as c:
        c.execute("INSERT INTO session(email, token_hash, csrf, remember, created_at, last_seen_at, expires_at,"
                  " absolute_expires_at) VALUES ('bea@example.org', 'h', 'c', 1, 1, ?, 9e9, 9e9)", (time.time(),))
    it = next(i for i in items(cfg, state.db.conn) if i.kind == "request")
    assert "logged in" in it.detail and [a for a, _ in it.actions] == ["dismiss"]
    assert f"requests --dismiss {rid}" in it.actions[0][1]


def test_todo_nothing_open(cfg, state, cfg_file, capsys):
    with state.db.tx() as c:
        for e in ("ute@example.org", "bea@example.org"):
            c.execute("INSERT INTO invitation(email, first_sent_at, last_sent_at) VALUES (?, 1, 1)", (e,))
    assert items(cfg, state.db.conn) == []
    main(["--config", cfg_file, "todo"])
    assert "nothing open" in capsys.readouterr().out
