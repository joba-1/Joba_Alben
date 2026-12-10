"""Where were the photos without coordinates taken? (`joba-alben locate`, admin CLI)

Scans and old photos often have no GPS position, yet a lot is known about them: a place name
from Joba_Fotoarchiv without coordinates, their titles and descriptions, the album description
with the itinerary, and their order on the film. Two steps use that:

1. **Place name → coordinates:** a photo whose location names a place but has no coordinates is
   looked up with the forward geocoder (Photon, the same server Joba_Fotoarchiv uses).
2. **AI:** for the rest, the local language model (Ollama, from the Joba_Fotoarchiv config) gets
   the album context and all photos in travel order, with the known places marked, and names the
   most likely place of each unknown one, with a confidence. Those places are geocoded, biased
   towards the photo's known neighbours, and rejected when they lie far off the route.

Results go into place_guess (schema v8) and only feed the travel route (routemap.py), where they
are drawn as "likely". Nothing is written into the photos, their sidecars or their downloads.
Photos whose location the uploader removed are never located.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

from . import album, routemap
from .config import Config
from .db import Database
from .upload import album_context

log = logging.getLogger("joba_alben.locate")

MAX_JUMP_KM = 300          # an AI place this far from both known neighbours is not believed
TEXT_CHARS = 350           # description excerpt per photo in the prompt
CONFIDENCE = ("high", "medium", "low")

SYSTEM = """You locate photos of a photo album on a map. The photos are listed in the order they \
were taken (film order). Some have a known place; for every photo marked "place: ?" name the \
most likely place where it was taken.

Rules:
- Use the album context (it often describes the itinerary), the photo's own title, text and \
keywords, and the order: consecutive photos are usually at the same place or on the way between \
the known places before and after them.
- Prefer places the album context or the photo texts mention. Do not invent a specific place \
that nothing points to; then give a broader place (a town or region on the way) with low \
confidence, or null.
- The trip follows the album context's itinerary in order. A photo between known place A and \
known place B was taken at A, at B, on the way from A to B, or at an itinerary place that comes \
between A and B - never at a place the itinerary visits before A or after B.
- Photos without a known place before the first known one were taken on the way there; after the \
last known one, on the way back or after the trip, as the album context says.
- "place": a short label for the map in German, e.g. "Marseille", "Campingplatz bei Arles", \
"unterwegs bei Sisteron". "query": what a geocoder should search for that point: a town, \
landmark or region with its country, e.g. "Marseille, France".
- "confidence": "high" when a text or the album context clearly names the place for this very \
photo, or it sits between photos of the same known place and fits; "medium" when the itinerary \
and order make it plausible; "low" when it is a guess.
- "reason": at most 15 words, in English.
First write "itinerary": the trip's places in the order the album context and the known places \
give, each with the photo numbers (#) that belong there or on the way to it, e.g. \
"Marseille (#15-#18: harbour, break-in)". Then "photos", consistent with it.
Answer with JSON only."""

SCHEMA = {
    "type": "object",
    "properties": {"itinerary": {"type": "array", "items": {"type": "string"}}, "photos": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "place": {"type": ["string", "null"]},
                       "query": {"type": ["string", "null"]}, "confidence": {"type": "string", "enum": list(CONFIDENCE)},
                       "reason": {"type": "string"}},
        "required": ["id", "place", "query", "confidence", "reason"]}}},
    "required": ["itinerary", "photos"],
}


class LocateError(Exception):
    pass


def services(cfg: Config, model: str | None = None) -> dict:
    """Ollama server, model and options, and the Photon URL from the album's Joba_Fotoarchiv config."""
    path = cfg["fotoarchiv"].get("config")
    if not path or not Path(path).exists():
        raise LocateError("fotoarchiv.config is not set or missing: locate needs Joba_Fotoarchiv's Ollama and Photon")
    conf = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    ol = conf.get("ollama") or {}
    model = model or (ol.get("models") or {}).get("text")
    per = (ol.get("per_model") or {}).get(model) or {}
    out = {"ollama": (ol.get("server") or "").rstrip("/"), "model": model,
           "num_ctx": min(int(per.get("num_ctx") or ol.get("num_ctx") or 32768), 32768),
           "timeout": float(per.get("timeout") or 600),
           "photon": ((conf.get("photon") or {}).get("url") or "").rstrip("/"),
           "lang": (conf.get("photon") or {}).get("lang", "de")}
    if not out["photon"]:
        raise LocateError(f"no photon.url in {path}")
    return out


def _http_json(url: str, body: dict | None = None, timeout: float = 15) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def geocode(svc: dict, query: str, near: list[tuple[float, float]] | None = None) -> tuple[float, float] | None:
    """Forward geocoding with Photon. Of the best few hits, the first one near the route (`near`:
    the photo's known neighbours) wins; a location bias instead would pull a plain "Marseille"
    to some street of that name next to the neighbours."""
    params = {"q": query, "lang": svc["lang"], "limit": 5}
    try:
        feats = _http_json(f"{svc['photon']}/api?{urllib.parse.urlencode(params)}").get("features") or []
    except (OSError, ValueError) as e:
        log.warning("geocoding %r: %s", query, e)
        return None
    hits = [(float(f["geometry"]["coordinates"][1]), float(f["geometry"]["coordinates"][0])) for f in feats]
    if not hits:
        return None
    if near:
        for ll in hits:
            if min(routemap.distance_m(ll, n) for n in near) <= MAX_JUMP_KM * 1000:
                return ll
    return hits[0]


def ask_ai(svc: dict, prompt: str) -> list[dict]:
    body = {"model": svc["model"], "stream": False, "think": False, "format": SCHEMA,
            "options": {"temperature": 0, "num_ctx": svc["num_ctx"], "num_predict": 6000},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    try:
        res = _http_json(f"{svc['ollama']}/api/chat", body, timeout=svc["timeout"])
    except (OSError, ValueError) as e:
        raise LocateError(f"Ollama at {svc['ollama']}: {e}") from e
    text = (res.get("message") or {}).get("content") or ""
    try:
        data = json.loads(text)
        log.info("itinerary: %s", " -> ".join(map(str, data.get("itinerary") or [])))
        return data.get("photos") or []
    except ValueError as e:
        raise LocateError(f"the model answered no valid JSON: {text[:300]!r}") from e


def _location(loc_json: str | None) -> dict:
    try:
        return json.loads(loc_json) if loc_json else {}
    except ValueError:
        return {}


def _name_query(loc: dict) -> list[str]:
    """Geocoder queries for a Joba_Fotoarchiv location without coordinates, most specific first."""
    city, country = loc.get("city") or "", loc.get("country") or ""
    out = []
    if loc.get("name"):
        out.append(", ".join(x for x in (loc["name"], city, country) if x))
    if city:
        out.append(", ".join(x for x in (city, loc.get("state") or "", country) if x))
    if not out and loc.get("display"):
        out.append(loc["display"].split("(")[0].strip())
    return out


def build_prompt(context: str, photos: list[dict], texts: dict, keywords: dict) -> str:
    lines = [f"Album context: {context or '(none)'}", "", "Photos in the order they were taken:"]
    for n, p in enumerate(photos, 1):
        tx = texts.get(p["id"], {})
        title = (tx.get("title") or {}).get("de") or (tx.get("title") or {}).get("en") or ""
        desc = (tx.get("description") or {}).get("de") or (tx.get("description") or {}).get("en") or ""
        desc = desc if len(desc) <= TEXT_CHARS else desc[:TEXT_CHARS].rsplit(" ", 1)[0] + " …"
        if p["lat"] is not None:
            where = f"{p['place'] or 'known coordinates'} (known)"
        else:
            b, a = _known_around(photos, n - 1)
            name = lambda j: f"{photos[j]['place'] or 'a known place'} (#{j + 1})"
            where = ("?   (between " + (name(b) if b is not None else "the start") + " and "
                     + (name(a) if a is not None else "the end") + ")")
        kw = ", ".join(keywords.get(p["id"], [])[:12])
        lines.append(f"#{n} id={p['id']} date={p['taken'] or '?'} place: {where}\n   title: {title}\n"
                     f"   text: {desc}\n   keywords: {kw}")
    return "\n".join(lines)


def _known_around(photos: list[dict], i: int) -> tuple[int | None, int | None]:
    """Positions of the nearest photo with a known place before and after position i."""
    before = next((j for j in range(i - 1, -1, -1) if photos[j]["lat"] is not None), None)
    after = next((j for j in range(i + 1, len(photos)) if photos[j]["lat"] is not None), None)
    return before, after


def _neighbours(photos: list[dict], i: int) -> list[tuple[float, float]]:
    """Coordinates of the nearest located photo before and after position i."""
    return [(photos[j]["lat"], photos[j]["lon"]) for j in _known_around(photos, i) if j is not None]


def locate(cfg: Config, db: Database, force: bool = False, ai: bool = True, model: str | None = None,
           store: bool = True) -> list[dict]:
    """Guess places for photos without coordinates; returns the results (stored unless store=False)."""
    svc = services(cfg, model)
    if force and store:
        with db.tx() as c:
            c.execute("DELETE FROM place_guess")
    asked = set() if force else {r[0] for r in db.q("SELECT photo_id FROM place_guess")}
    photos = routemap.travel_photos(db)
    if force:   # forget the old guesses for this run, too
        for p in photos:
            if p["likely"]:
                p.update(lat=None, lon=None, likely=False)
    locs = {r["id"]: _location(r["location_json"]) for r in db.q("SELECT id, location_json FROM photo")}
    results: list[dict] = []

    def keep(p: dict, ll, place: str, source: str, conf: str, reason: str, mdl: str | None = None) -> None:
        results.append({"id": p["id"], "lat": ll[0] if ll else None, "lon": ll[1] if ll else None, "place": place,
                        "source": source, "confidence": conf, "reason": reason, "model": mdl})
        if ll and conf in routemap.SHOWN_CONFIDENCE:   # later photos may lean on it
            p.update(lat=ll[0], lon=ll[1], place=place, likely=True)

    # 1. place names without coordinates
    for i, p in enumerate(photos):
        if p["lat"] is not None or p["id"] in asked:
            continue
        loc = locs.get(p["id"]) or {}
        for q in _name_query(loc):
            ll = geocode(svc, q, _neighbours(photos, i))
            if ll:
                keep(p, ll, p["place"] or q.split(",")[0], "geocode", "medium" if loc.get("likely") else "high",
                     f"place name {q!r}")
                break

    # 2. the AI for what is still unknown
    done = {r["id"] for r in results}
    todo = [p for p in photos if p["lat"] is None and p["id"] not in asked and p["id"] not in done]
    if ai and todo:
        texts = album.current_texts(db)
        keywords = {r["id"]: json.loads(r["keywords_json"] or "[]") for r in db.q("SELECT id, keywords_json FROM photo")}
        prompt = build_prompt(album_context(cfg, db), photos, texts, keywords)
        log.info("asking %s about %d photo(s)", svc["model"], len(todo))
        answers = {a.get("id"): a for a in ask_ai(svc, prompt) if isinstance(a, dict)}
        pos = {p["id"]: i for i, p in enumerate(photos)}
        for p in todo:
            a = answers.get(p["id"])
            if not a or not a.get("place") or not a.get("query"):
                keep(p, None, "", "ai", "low", (a or {}).get("reason") or "no answer", svc["model"])
                continue
            conf = a.get("confidence") if a.get("confidence") in CONFIDENCE else "low"
            near = _neighbours(photos, pos[p["id"]])
            ll = geocode(svc, a["query"], near)
            reason = (a.get("reason") or "").strip()
            if not ll:
                conf, reason = "low", f"not found: {a['query']!r}. {reason}"
            elif near and min(routemap.distance_m(ll, n) for n in near) > MAX_JUMP_KM * 1000:
                ll, conf, reason = None, "low", f"{a['query']!r} is off the route. {reason}"
            keep(p, ll, a["place"].strip(), "ai", conf, reason, svc["model"])

    if store and results:
        now = time.time()
        with db.tx() as c:
            c.executemany("INSERT OR REPLACE INTO place_guess(photo_id, lat, lon, place, source, confidence, reason,"
                          " model, created_at) VALUES (:id, :lat, :lon, :place, :source, :confidence, :reason, :model, :now)",
                          [{**r, "now": now} for r in results])
    return results
