"""Travel route: the album's photos with a location, in the order they were taken, on an
OpenStreetMap map (docs/spec-ui.md §9).

Photos whose location the uploader removed are left out. Neighbouring photos taken at the same
place (within STOP_RADIUS_M of the previous stop) form one stop, so a day in one town is one
point and not fifty.

Map tiles go through this server (`/tiles/z/x/y.png`) instead of being fetched by the browser:
members' addresses do not reach the tile server, the CSP stays 'self' only, and the tiles are
cached on disk as the OpenStreetMap tile usage policy asks (identifying User-Agent, caching, at
most two parallel downloads).
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from pathlib import Path

from . import __url__, __version__
from .db import Database

STOP_RADIUS_M = 500
USER_AGENT = f"Joba_Alben/{__version__} (+{__url__})"
_download_slots = threading.BoundedSemaphore(2)


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in metres (haversine)."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def _place(loc_json: str | None) -> str:
    try:
        loc = json.loads(loc_json) if loc_json else {}
    except ValueError:
        loc = {}
    return loc.get("name") or loc.get("city") or (loc.get("display") or "").split(",")[0]


def located_photos(db: Database) -> list[dict]:
    """Visible photos with coordinates, oldest first (album order breaks ties and missing dates)."""
    rows = db.q("SELECT ph.id, ph.sha256, ph.width, ph.height, ph.taken_at, ph.exif_json, ph.location_json"
                " FROM photo ph JOIN page pg ON pg.id=ph.page_id"
                " WHERE ph.deleted_at IS NULL AND ph.status<>'new' AND ph.location_policy='keep'"
                " ORDER BY pg.position, ph.position")
    out = []
    for order, r in enumerate(rows):
        exif = json.loads(r["exif_json"] or "{}")
        try:
            lat, lon = float(exif["lat"]), float(exif["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            continue
        out.append({"id": r["id"], "sha": r["sha256"], "w": r["width"], "h": r["height"], "taken": r["taken_at"],
                    "lat": lat, "lon": lon, "place": _place(r["location_json"]), "order": order})
    # dated photos by time; photos without a date follow in album order
    dated = sorted((p for p in out if p["taken"]), key=lambda p: (p["taken"], p["order"]))
    return dated + [p for p in out if not p["taken"]]


def route(db: Database) -> list[dict]:
    """Stops in travel order: [{lat, lon, place, first, last, photos: [{id, sha, w, h}]}]."""
    stops: list[dict] = []
    for p in located_photos(db):
        cur = stops[-1] if stops else None
        if cur and distance_m((cur["lat"], cur["lon"]), (p["lat"], p["lon"])) <= STOP_RADIUS_M:
            n = len(cur["photos"])
            cur["lat"] = (cur["lat"] * n + p["lat"]) / (n + 1)
            cur["lon"] = (cur["lon"] * n + p["lon"]) / (n + 1)
            cur["last"] = p["taken"] or cur["last"]
            cur["place"] = cur["place"] or p["place"]
        else:
            cur = {"lat": p["lat"], "lon": p["lon"], "place": p["place"], "first": p["taken"], "last": p["taken"],
                   "photos": []}
            stops.append(cur)
        cur["photos"].append({"id": p["id"], "sha": p["sha"], "w": p["w"], "h": p["h"]})
    for s in stops:
        s["lat"], s["lon"] = round(s["lat"], 6), round(s["lon"], 6)
    return stops


class TileCache:
    """Map tiles from an upstream tile server, cached below <data dir>/cache/tiles."""

    def __init__(self, cache_dir: Path, url_template: str, max_age_days: float):
        self.dir = Path(cache_dir)
        self.url = url_template
        self.max_age = max_age_days * 86400

    @staticmethod
    def valid(z: int, x: int, y: int) -> bool:
        return 0 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z

    def get(self, z: int, x: int, y: int) -> Path | None:
        """Path of the cached tile, downloading it when missing or old (blocking; run in a thread).
        An old tile is still served when the download fails; None when there is nothing at all."""
        p = self.dir / str(z) / str(x) / f"{y}.png"
        if p.exists() and time.time() - p.stat().st_mtime < self.max_age:
            return p
        try:
            with _download_slots:
                req = urllib.request.Request(self.url.format(z=z, x=x, y=y), headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=15) as r:
                    if (r.status or 200) != 200 or not r.headers.get("content-type", "").startswith("image/"):
                        raise OSError(f"tile server answered {r.status} {r.headers.get('content-type')}")
                    data = r.read(2_000_000)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(p)
            return p
        except OSError:
            return p if p.exists() else None
