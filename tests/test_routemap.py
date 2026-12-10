"""Travel route (routemap.py): stops, order, privacy, tile proxy."""

import json

from PIL import Image

from joba_alben import routemap

KOPENHAGEN = (55.6761, 12.5683)
NYHAVN = (55.6800, 12.5910)          # ~1.5 km from KOPENHAGEN: its own stop
NEAR = (55.6770, 12.5690)            # ~110 m from KOPENHAGEN: same stop


def place(state, pid, latlon, taken, policy="keep", prec=None, city="København"):
    exif = {"lat": latlon[0], "lon": latlon[1]} if latlon else {}
    prec = prec or ("second" if taken and "T" in taken else "day")
    with state.db.tx() as c:
        c.execute("UPDATE photo SET exif_json=?, taken_at=?, taken_precision=?, location_policy=?, location_json=?"
                  " WHERE id=?", (json.dumps(exif), taken, prec, policy, json.dumps({"city": city}), pid))


def guess(state, pid, latlon, place_name, confidence="medium"):
    with state.db.tx() as c:
        c.execute("INSERT OR REPLACE INTO place_guess(photo_id, lat, lon, place, source, confidence, created_at)"
                  " VALUES (?,?,?,?,'ai',?,0)", (pid, *(latlon or (None, None)), place_name, confidence))


def ids(stops, key="photos"):
    return [[p["id"] for p in s.get(key, [])] for s in stops]


def test_route_groups_orders_and_respects_removed_locations(state):
    place(state, 1, NYHAVN, "2026-05-02T10:00:00")
    place(state, 2, KOPENHAGEN, "2026-05-01T09:00:00")
    place(state, 3, NEAR, "2026-05-01T11:00:00")
    place(state, 4, KOPENHAGEN, "2026-05-03T09:00:00", policy="remove")   # uploader removed the place
    place(state, 5, None, "2026-05-01T12:00:00")                           # no coordinates
    place(state, 6, None, None, prec="day")                                # no date, no place
    stops = routemap.route(state.db)
    assert ids(stops) == [[2, 3], [1]]
    assert ids(stops, "after") == [[5, 6], []]    # no place: ride along with the stop before them (6: undated, follows 5)
    assert 4 not in [p["id"] for s in stops for p in s["photos"] + s["after"]]   # removed: not even "on the way"
    assert stops[0]["first"].startswith("2026-05-01T09") and stops[0]["last"].startswith("2026-05-01T11")
    assert stops[0]["place"] == "København"
    assert 400 < routemap.distance_m(KOPENHAGEN, NYHAVN) / 3.5 < 500   # sanity of the haversine (~1.5 km)


def test_scans_keep_film_order_and_coarse_dates_do_not_reorder(state):
    """Scans dated only "1985-04" (or "1985") follow the album order; timed photos sort by time."""
    place(state, 1, None, "1985-04", prec="month")
    place(state, 2, KOPENHAGEN, "1985-04", prec="month")
    place(state, 3, None, "1985-04", prec="month")
    place(state, 4, NYHAVN, "1985-04", prec="month")
    place(state, 5, None, "1985-04", prec="month")
    place(state, 6, KOPENHAGEN, "1985", prec="year")       # "1985" < "1985-04" as text, but album order wins
    stops = routemap.route(state.db)
    assert ids(stops) == [[2], [4], [6]]
    assert ids(stops, "before") == [[1], [], []] and ids(stops, "after") == [[3], [5], []]
    assert [p["id"] for p in routemap.travel_order([
        {"id": 1, "taken": "2026-05-02T10:00:00", "prec": "second", "order": 0},
        {"id": 2, "taken": "2026-05-02", "prec": "day", "order": 1},       # stays right after 1
        {"id": 3, "taken": "2026-05-01T10:00:00", "prec": "second", "order": 2}])] == [3, 1, 2]


def test_guessed_places_are_likely_stops(state):
    place(state, 1, KOPENHAGEN, "1985-04", prec="month")
    place(state, 2, None, "1985-04", prec="month")
    place(state, 3, None, "1985-04", prec="month")
    place(state, 4, None, "1985-04", prec="month")
    place(state, 5, None, "1985-04", prec="month", policy="remove")
    place(state, 6, NEAR, "1985-04", prec="month")
    guess(state, 2, NYHAVN, "Nyhavn")
    guess(state, 3, NYHAVN, "Nyhavn", confidence="high")
    guess(state, 4, (48.0, 9.0), "Somewhere", confidence="low")     # too unsure: not on the map
    guess(state, 5, NYHAVN, "Nyhavn", confidence="high")            # location removed: never
    guess(state, 1, NYHAVN, "Nyhavn", confidence="high")            # real coordinates win
    stops = routemap.route(state.db)
    assert ids(stops) == [[1], [2, 3], [6]] and ids(stops, "after") == [[], [4], []]
    assert [s["likely"] for s in stops] == [False, True, False] and stops[1]["place"] == "Nyhavn"
    assert stops[1]["prec"] == "month"


def test_route_api_and_switch_off(client, ute, state, cfg):
    place(state, 2, KOPENHAGEN, "2026-05-01T09:00:00")
    r = ute.get("/api/route")
    assert r.status_code == 200 and len(r.json()["stops"]) == 1
    assert ute.get("/api/album").json()["located"] == 1
    from conftest import ORIGIN
    from fastapi.testclient import TestClient
    assert TestClient(client.app, base_url=ORIGIN).get("/api/route").status_code == 401   # not logged in
    cfg.raw["map"]["enabled"] = False
    assert ute.get("/api/route").status_code == 404
    assert ute.get("/tiles/1/0/0.png").status_code == 404


def test_tile_proxy_caches_and_validates(ute, cfg, tmp_path):
    src = tmp_path / "upstream.png"
    Image.new("RGB", (256, 256), (10, 200, 10)).save(src)
    tiles_dir = cfg.data_dir / "cache" / "tiles"
    cache = routemap.TileCache(tiles_dir, src.as_uri(), 30)
    assert cache.get(3, 2, 1) == tiles_dir / "3" / "2" / "1.png"
    src.unlink()                                   # upstream gone: the cached tile is still served
    assert cache.get(3, 2, 1).read_bytes()[:4] == b"\x89PNG"
    assert cache.get(3, 2, 2) is None              # nothing cached, nothing upstream
    assert not routemap.TileCache.valid(3, 8, 0) and not routemap.TileCache.valid(20, 0, 0)
    assert ute.get("/tiles/3/8/0.png").status_code == 404


def test_map_urls_serve_the_app(ute):
    """Reload or a shared link on /map must load the app, not 404."""
    for path in ("/map", "/map/3"):
        r = ute.get(path)
        assert r.status_code == 200 and 'id="boot"' in r.text
