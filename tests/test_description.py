from fotoalbum import album
from fotoalbum.redescribe import strip_texts
from fotoalbum.upload import album_context


def test_album_description_versions_and_api(ute, state):
    assert ute.get("/api/album").json()["description"] == {}
    r = ute.post("/api/text", json={"field": "album_description", "lang": "de", "body": "Ostern 2024", "parent": None})
    assert r.status_code == 200
    first = r.json()["id"]
    assert ute.get("/api/album").json()["description"] == {"de": "Ostern 2024"}
    r = ute.post("/api/text", json={"field": "album_description", "lang": "de", "body": "anders", "parent": None})
    assert r.status_code == 409 and r.json()["current"]["body"] == "Ostern 2024"
    ute.post("/api/text", json={"field": "album_description", "lang": "de", "body": "Ostern 2024 in der Lake Garda", "parent": first})
    hist = ute.get("/api/history?field=album_description&lang=de").json()
    assert [h["body"] for h in hist] == ["Ostern 2024 in der Lake Garda", "Ostern 2024"]
    # an album text never targets a photo or page
    r = ute.post("/api/text", json={"photo": 1, "field": "album_description", "lang": "de", "body": "x", "parent": None})
    assert r.status_code == 400


def test_album_description_feeds_upload_context(state, cfg):
    album.save_text(state.db, photo_id=None, page_id=None, field="album_description", lang="en",
                    body="Easter trip of the group.", author="ute@example.org", parent_id=None)
    ctx = album_context(cfg, state.db, "Day 3", "Ute")
    assert "Easter trip of the group." in ctx and "Day 3" in ctx and ctx.endswith("Uploaded by Ute.")


def test_strip_texts_keeps_facts_and_merges_context():
    sc = ("## File\n\n2024/04/x.png\n\n## People\n\nKnown: Max\n\n## Context\n\nSlide from 2024.\n\n"
          "## Title\n\nOld\n\n## Description\n\nOld text\n\n## Titel\n\nAlt\n\n## Beschreibung\n\nAlter Text\n")
    out = strip_texts(sc, "Album: Easter trip.")
    assert "Known: Max" in out and "Old" not in out and "Alt" not in out
    assert "## Context\n\nAlbum: Easter trip. Slide from 2024." in out


def test_strip_texts_translate_only_keeps_english():
    sc = "## Title\n\nOld\n\n## Description\n\nOld text\n\n## Titel\n\nAlt\n\n## Beschreibung\n\nAlter Text\n"
    out = strip_texts(sc, "ctx", translate_only=True)
    assert "Old text" in out and "Alt" not in out
