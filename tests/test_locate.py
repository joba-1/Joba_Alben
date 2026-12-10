"""Guessed places for photos without GPS (locate.py): place names, AI answers, sanity checks."""

import json

import pytest

from joba_alben import locate, routemap
from test_routemap import KOPENHAGEN, ids, place

NYHAVN = (55.6800, 12.5910)
ROSKILDE = (55.6419, 12.0878)
GEO = {"Nyhavn, København, Danmark": [NYHAVN],
       "Roskilde, Denmark": [(45.0, 5.0), ROSKILDE],     # first hit far off the route: the near one wins
       "Sydney, Australia": [(-33.87, 151.21)]}


@pytest.fixture
def fake(monkeypatch, cfg, tmp_path):
    conf = tmp_path / "fa.yaml"
    conf.write_text("ollama: {server: 'http://ollama', models: {text: m1}}\nphoton: {url: 'http://photon'}\n")
    cfg.raw["fotoarchiv"]["config"] = str(conf)
    calls = {"prompts": [], "answer": []}

    def http(url, body=None, timeout=15):
        if url.startswith("http://photon/api?"):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(url).query)["q"][0]
            return {"features": [{"geometry": {"coordinates": [lon, lat]}} for lat, lon in GEO.get(q, [])]}
        assert url == "http://ollama/api/chat" and body["model"] == "m1" and body["format"] == locate.SCHEMA
        calls["prompts"].append(body["messages"][1]["content"])
        return {"message": {"content": json.dumps({"itinerary": ["København"], "photos": calls["answer"]})}}

    monkeypatch.setattr(locate, "_http_json", http)
    return calls


def test_place_names_and_ai_guesses(cfg, state, fake):
    place(state, 1, KOPENHAGEN, "1985-04", prec="month")
    place(state, 2, None, "1985-04", prec="month", city="")
    with state.db.tx() as c:   # a place name without coordinates (Joba_Fotoarchiv, "Ort sicher")
        c.execute("UPDATE photo SET location_json=? WHERE id=2",
                  (json.dumps({"name": "Nyhavn", "city": "København", "country": "Danmark", "likely": False}),))
    for pid in (3, 4, 5):
        place(state, pid, None, "1985-04", prec="month", city="")
    place(state, 6, None, "1985-04", prec="month", policy="remove")       # never located
    fake["answer"] = [
        {"id": 3, "place": "Roskilde", "query": "Roskilde, Denmark", "confidence": "medium", "reason": "itinerary"},
        {"id": 4, "place": "Sydney", "query": "Sydney, Australia", "confidence": "high", "reason": "nonsense"},
        {"id": 5, "place": None, "query": None, "confidence": "low", "reason": "no idea"},
        {"id": 6, "place": "Nyhavn", "query": "Nyhavn, København, Danmark", "confidence": "high", "reason": "x"}]
    res = {r["id"]: r for r in locate.locate(cfg, state.db)}
    assert set(res) == {2, 3, 4, 5}
    assert (res[2]["source"], res[2]["confidence"], res[2]["place"]) == ("geocode", "high", "Nyhavn")
    assert (res[3]["lat"], res[3]["lon"], res[3]["confidence"]) == (*ROSKILDE, "medium")
    assert res[4]["lat"] is None and res[4]["confidence"] == "low" and "off the route" in res[4]["reason"]
    assert res[5]["lat"] is None
    prompt = fake["prompts"][0]
    assert "id=3" in prompt and "between Nyhavn (#2) and the end" in prompt and "id=6" not in prompt
    stops = routemap.route(state.db)
    assert ids(stops) == [[1], [2], [3]] and ids(stops, "after") == [[], [], [4, 5]]
    assert [s["likely"] for s in stops] == [False, False, True]    # own place name found: not a guess
    # a second run asks nobody again; --force does
    assert locate.locate(cfg, state.db) == [] and len(fake["prompts"]) == 1
    assert len(locate.locate(cfg, state.db, force=True)) == 4 and len(fake["prompts"]) == 2


def test_dry_run_and_no_ai_and_missing_config(cfg, state, fake):
    place(state, 1, KOPENHAGEN, "1985-04", prec="month")
    fake["answer"] = [{"id": 2, "place": "Roskilde", "query": "Roskilde, Denmark", "confidence": "high", "reason": ""}]
    assert any(r["id"] == 2 for r in locate.locate(cfg, state.db, store=False))
    assert state.db.q1("SELECT count(*) FROM place_guess")[0] == 0
    assert locate.locate(cfg, state.db, ai=False) == [] and fake["prompts"] and len(fake["prompts"]) == 1
    cfg.raw["fotoarchiv"]["config"] = ""
    with pytest.raises(locate.LocateError):
        locate.locate(cfg, state.db)


def test_photo_view_shows_the_guess(cfg, state, ute):
    place(state, 1, KOPENHAGEN, "1985-04", prec="month")
    place(state, 2, None, "1985-04", prec="month", city="")
    with state.db.tx() as c:
        c.execute("INSERT INTO place_guess(photo_id, lat, lon, place, source, confidence, created_at)"
                  " VALUES (2, 55.68, 12.59, 'Nyhavn', 'ai', 'medium', 0)")
    assert ute.get("/api/photo/2").json()["place_guess"] == {"place": "Nyhavn", "likely": True}
    assert "place_guess" not in ute.get("/api/photo/1").json()      # real position: no guess
    with state.db.tx() as c:
        c.execute("UPDATE photo SET location_policy='remove' WHERE id=2")
    assert "place_guess" not in ute.get("/api/photo/2").json()      # removed location: never
