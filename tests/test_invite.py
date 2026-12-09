import time

import pytest

from joba_alben.cli import main
from joba_alben.invite import album_url, invitation_text, send_invitations, targets


def test_invite_everyone_once(cfg, state):
    users = targets(cfg, state.db, None, False)
    assert [u.name for u in users] == ["Bea", "Ute"]          # the admin is never invited
    assert send_invitations(cfg, state.db, state.mailer, users, "admin@example.org") == 2
    sent = {m["To"]: m for m in list(state.mailer.outbox)[-2:]}
    assert set(sent) == {"ute@example.org", "bea@example.org"}
    body = sent["ute@example.org"].get_content()
    assert album_url(cfg) in body and "Hallo Ute" in body and "6-stelligen Code" in body
    assert "Alle deine Alben findest du unter http://testserver/" in body
    assert sent["ute@example.org"]["Reply-To"] == "admin@example.org"
    assert targets(cfg, state.db, None, False) == []          # second run: nobody
    assert len(targets(cfg, state.db, None, True)) == 2       # --resend


def test_invite_selected_and_unknown(cfg, state):
    assert [u.email for u in targets(cfg, state.db, ["UTE@example.org"], False)] == ["ute@example.org"]
    with pytest.raises(SystemExit):
        targets(cfg, state.db, ["stranger@example.org"], False)


def test_invite_answers_access_request(cfg, state):
    with state.db.tx() as c:
        c.execute("INSERT INTO access_request(name, email, message, ts) VALUES ('Eve', 'eve@googlemail.com', '', ?)",
                  (time.time(),))
    cfg.raw["users"].append({"email": "eve@gmail.com", "name": "Eve"})   # admin accepted her (other spelling)
    users = targets(cfg, state.db, ["eve@gmail.com"], False)
    send_invitations(cfg, state.db, state.mailer, users, "admin@example.org")
    assert state.db.q1("SELECT granted_at FROM access_request WHERE email='eve@googlemail.com'")[0] is not None


def test_invitation_mentions_album_description(cfg, state):
    from joba_alben import album
    album.save_text(state.db, photo_id=None, page_id=None, field="album_description", lang="de",
                    body="Zwei Wochen am Gardasee.", author="ute@example.org", parent_id=None)
    u = targets(cfg, state.db, ["ute@example.org"], False)[0]
    subject, body = invitation_text(cfg, state.db, u)
    assert subject == f"Einladung: {cfg['instance']['title']}" and "Zwei Wochen am Gardasee." in body


def test_cli_preview_and_dry_run_record_nothing(cfg, state, tmp_path, capsys, monkeypatch):
    import yaml
    path = tmp_path / "inst.yaml"
    path.write_text(yaml.safe_dump(cfg.raw), encoding="utf-8")
    main(["--config", str(path), "invite", "--dry-run"])
    assert "would invite Bea" in capsys.readouterr().out
    main(["--config", str(path), "invite", "--preview", "admin@example.org"])
    assert "preview for Bea sent to admin@example.org" in capsys.readouterr().out
    assert state.db.q1("SELECT count(*) FROM invitation")[0] == 0


def test_own_template_note_subject_and_placeholder_check(cfg, state, tmp_path):
    from joba_alben.config import Config
    from joba_alben.invite import load_template
    import yaml
    path = tmp_path / "garda.yaml"
    raw = dict(cfg.raw); raw["instance"] = {**cfg.raw["instance"], "name": "garda"}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    c = Config.load(path)
    assert load_template(c)[1] == "built-in default"
    (tmp_path / "garda.invite.txt").write_text(
        "Subject: Komm ins Album, {name}!\n\nHallo {name},{note}\nhier ist {url} – Gruß, {admin}. {{nicht ersetzt}}\n",
        encoding="utf-8")
    u = targets(c, state.db, ["ute@example.org"], False)[0]
    subject, body = invitation_text(c, state.db, u, note="Schön, dass du dabei bist!")
    assert subject == "Komm ins Album, Ute!"
    assert body.startswith("Hallo Ute,\nSchön, dass du dabei bist!\n")
    assert album_url(c) in body and "Gruß, Admin." in body and "{nicht ersetzt}" in body
    (tmp_path / "garda.invite.txt").write_text("Hallo {nmae}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="nmae"):
        invitation_text(c, state.db, u)


def test_default_template_has_no_empty_note_line(cfg, state):
    u = targets(cfg, state.db, ["ute@example.org"], False)[0]
    subject, body = invitation_text(cfg, state.db, u)
    assert subject.startswith("Einladung: ") and body.startswith("Hallo Ute,\n\n") and "{" not in body
