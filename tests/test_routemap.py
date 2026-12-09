"""Travel route (routemap.py): stops, order, privacy, tile proxy."""

import json

from PIL import Image

from joba_alben import routemap

KOPENHAGEN = (55.6761, 12.5683)
NYHAVN = (55.6800, 12.5910)          # ~1.5 km from KOPENHAGEN: its own stop
NEAR = (55.6770, 12.5690)            # ~110 m from KOPENHAGEN: same stop


def place(state, pid, latlon, taken, policy="keep"):
    exif = {"lat": latlon[0], "lon": latlon[1]} if latlon else {}
    with state.db.tx() as c:
        c.execute("UPDATE photo SET exif_json=?, taken_at=?, location_policy=?, location_json=? WHERE id=?",
                  (json.dumps(exif), taken, policy, json.dumps({"city": "København"}), pid))


def test_route_groups_orders_and_respects_removed_locations(state):
    place(state, 1, NYHAVN, "2026-05-02T10:00:00")
    place(state, 2, KOPENHAGEN, "2026-05-01T09:00:00")
    place(state, 3, NEAR, "2026-05-01T11:00:00")
    place(state, 4, KOPENHAGEN, "2026-05-03T09:00:00", policy="remove")   # uploader removed the place
    place(state, 5, None, "2026-05-01T12:00:00")                           # no coordinates
    stops = routemap.route(state.db)
    assert [[p["id"] for p in s["photos"]] for s in stops] == [[2, 3], [1]]
    assert stops[0]["first"].startswith("2026-05-01T09") and stops[0]["last"].startswith("2026-05-01T11")
    assert stops[0]["place"] == "København"
    assert 400 < routemap.distance_m(KOPENHAGEN, NYHAVN) / 3.5 < 500   # sanity of the haversine (~1.5 km)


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
