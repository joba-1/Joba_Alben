"""Travel route: the album's photos with a location, in the order they were taken, on an
OpenStreetMap map (docs/spec-ui.md §9).

Photos whose location the uploader removed are left out. Neighbouring photos taken at the same
place (within STOP_RADIUS_M of the previous stop) form one stop, so a day in one town is one
point and not fifty. Photos without coordinates get the place `joba-alben locate` guessed for
them (place_guess, shown as "likely"), or else ride along with the stop before them ("on the way").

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
TIMED = {"second", "minute"}             # precisions that order photos by their date
SHOWN_CONFIDENCE = {"high", "medium"}    # guessed places shown on the map (place_guess)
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


def _coords(exif_json: str | None) -> tuple[float, float] | None:
    try:
        exif = json.loads(exif_json or "{}")
        lat, lon = float(exif["lat"]), float(exif["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def travel_order(photos: list[dict]) -> list[dict]:
    """Photos (in album order, with "taken" and "prec") in the order they were taken.

    Photos with a time of day are sorted by it. A photo with only a day, month or year (scans,
    old photos) or no date cannot be placed among them by its date, so it stays where the album
    has it: right after the photo before it in the album. An album of scans dated "1985-04" thus
    keeps its film order instead of being shuffled by equal dates."""
    timed = [p for p in photos if p["taken"] and p["prec"] in TIMED]
    timed_ids = {p["id"] for p in timed}
    followers: dict[int | None, list[dict]] = {}
    anchor = None
    for p in photos:
        if p["id"] in timed_ids:
            anchor = p["id"]
        else:
            followers.setdefault(anchor, []).append(p)
    out = list(followers.get(None, []))
    for p in sorted(timed, key=lambda p: (p["taken"], p["order"])):
        out.append(p)
        out.extend(followers.get(p["id"], []))
    return out


def travel_photos(db: Database) -> list[dict]:
    """All photos that may appear on the route, in travel order, each with lat/lon (None when
    nothing is known) and likely=True when the place is a guess (place_guess, `locate`).

    Photos whose location the uploader removed are left out entirely, also from the "on the way"
    photos: their position between two stops would give the place away."""
    rows = db.q("SELECT ph.id, ph.sha256, ph.width, ph.height, ph.taken_at, ph.taken_precision, ph.exif_json,"
                " ph.location_json, g.lat glat, g.lon glon, g.place gplace, g.confidence gconf, g.source gsrc"
                " FROM photo ph JOIN page pg ON pg.id=ph.page_id LEFT JOIN place_guess g ON g.photo_id=ph.id"
                " WHERE ph.deleted_at IS NULL AND ph.status<>'new' AND ph.location_policy='keep'"
                " ORDER BY pg.position, ph.position")
    out = []
    for order, r in enumerate(rows):
        ll, likely, place = _coords(r["exif_json"]), False, _place(r["location_json"])
        if ll is None and r["glat"] is not None and r["gconf"] in SHOWN_CONFIDENCE:
            # the photo's own place name, found for sure, is as good as a position; the rest is a guess
            sure = r["gsrc"] == "geocode" and r["gconf"] == "high"
            ll, likely, place = (r["glat"], r["glon"]), not sure, r["gplace"] or place
        out.append({"id": r["id"], "sha": r["sha256"], "w": r["width"], "h": r["height"], "taken": r["taken_at"],
                    "prec": r["taken_precision"] or ("second" if r["taken_at"] and "T" in r["taken_at"] else "day"),
                    "lat": ll[0] if ll else None, "lon": ll[1] if ll else None, "likely": likely,
                    "place": place, "order": order})
    return travel_order(out)


def located_photos(db: Database) -> list[dict]:
    """Photos with a known or guessed place, in travel order."""
    return [p for p in travel_photos(db) if p["lat"] is not None]


PREC_RANK = {"second": 0, "minute": 0, "day": 1, "month": 2, "year": 3}


def route(db: Database) -> list[dict]:
    """Stops in travel order: [{lat, lon, place, likely, first, last, prec, photos: [{id, sha, w, h,
    likely}], after: [...]}]. `after` holds the photos without a known place taken after this stop
    and before the next one ("on the way"); those before the first stop are its `before`."""
    stops: list[dict] = []
    before: list[dict] = []
    for p in travel_photos(db):
        thumb = {"id": p["id"], "sha": p["sha"], "w": p["w"], "h": p["h"]}
        if p["lat"] is None:
            (stops[-1]["after"] if stops else before).append(thumb)
            continue
        cur = stops[-1] if stops else None
        if cur and distance_m((cur["lat"], cur["lon"]), (p["lat"], p["lon"])) <= STOP_RADIUS_M:
            n = len(cur["photos"])
            cur["lat"] = (cur["lat"] * n + p["lat"]) / (n + 1)
            cur["lon"] = (cur["lon"] * n + p["lon"]) / (n + 1)
            cur["first"] = cur["first"] or p["taken"]
            cur["last"] = p["taken"] or cur["last"]
            if not p["likely"] and cur["likely"]:      # a real position names the stop
                cur["place"] = p["place"] or cur["place"]
            cur["place"] = cur["place"] or p["place"]
            cur["likely"] = cur["likely"] and p["likely"]
            if PREC_RANK.get(p["prec"], 1) > PREC_RANK.get(cur["prec"], 1):
                cur["prec"] = p["prec"]
        else:
            cur = {"lat": p["lat"], "lon": p["lon"], "place": p["place"], "likely": p["likely"],
                   "first": p["taken"], "last": p["taken"], "prec": p["prec"], "photos": [], "after": []}
            stops.append(cur)
        cur["photos"].append({**thumb, "likely": p["likely"]})
    for s in stops:
        s["lat"], s["lon"] = round(s["lat"], 6), round(s["lon"], 6)
    if stops and before:
        stops[0]["before"] = before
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
