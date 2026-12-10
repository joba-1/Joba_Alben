"""Parser for Joba_Fotoarchiv `.txt` sidecars (docs/spec-data.md §4).

A sidecar is Markdown-ish: `## Section` headers followed by free text or
`- key: value` lines. Unknown sections are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SECTION = re.compile(r"^##\s+(.+?)\s*$")


@dataclass
class Sidecar:
    title: dict[str, str] = field(default_factory=dict)        # lang -> text
    description: dict[str, str] = field(default_factory=dict)  # lang -> text
    people: list[str] = field(default_factory=list)
    unknown_people: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    location: dict | None = None
    taken: str | None = None          # raw "2024:07" or "2024:07:14 12:00:01"
    model: str | None = None
    context: str = ""


def split_sections(text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    cur: str | None = None
    for line in text.splitlines():
        m = _SECTION.match(line)
        if m:
            cur = m.group(1).strip()
            sections.setdefault(cur, [])
            continue
        if cur is not None:
            sections[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _kv_lines(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("- ") and ":" in line:
            k, v = line[2:].split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _split_list(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


def parse(text: str) -> Sidecar:
    sec = split_sections(text)
    sc = Sidecar()

    if "Title" in sec and sec["Title"]:
        sc.title["en"] = sec["Title"].strip()
    if "Titel" in sec and sec["Titel"]:
        sc.title["de"] = sec["Titel"].strip()
    if sec.get("Description"):
        sc.description["en"] = sec["Description"].strip()
    if sec.get("Beschreibung"):
        body = sec["Beschreibung"]
        kw: list[str] = []
        kept = []
        for line in body.splitlines():
            if line.strip().lower().startswith("stichwörter:"):
                kw = _split_list(line.split(":", 1)[1])
            else:
                kept.append(line)
        sc.description["de"] = "\n".join(kept).strip()
        sc.keywords.extend(kw)

    tech = _kv_lines(sec.get("Technical Data", ""))
    sc.taken = tech.get("date taken")
    sc.model = tech.get("described by")

    people = sec.get("People", "")
    for line in people.splitlines():
        line = line.strip()
        if line.lower().startswith("known:"):
            sc.people = _split_list(line.split(":", 1)[1])
        elif line.lower().startswith("unknown:"):
            sc.unknown_people = _split_list(line.split(":", 1)[1])

    if sec.get("Tags"):
        for t in _split_list(sec["Tags"].replace("\n", ",")):
            if t not in sc.keywords:
                sc.keywords.append(t)

    loc = sec.get("Locations")
    if loc:
        lines = [l for l in loc.splitlines() if l.strip()]
        display = lines[0].strip() if lines and not lines[0].strip().startswith("- ") else ""
        kv = _kv_lines(loc)
        likely = "vermutlich" in display.lower() or "likely" in display.lower()
        display = re.sub(r"\s*\((Ort )?vermutlich\)|\s*\(likely\)", "", display, flags=re.I).strip()
        sc.location = {
            "display": display,
            "name": kv.get("name"),
            "city": kv.get("city"),
            "state": kv.get("state"),
            "country": kv.get("country"),
            "likely": likely,
        }

    sc.context = sec.get("Context", "")
    return sc


def taken_to_iso(raw: str | None) -> tuple[str | None, str | None]:
    """Map Joba_Fotoarchiv / EXIF date strings to (ISO-ish string, precision)."""
    if not raw:
        return None, None
    raw = raw.strip()
    # EXIF writes "2024:07:14 12:00:01", Joba_Fotoarchiv sidecars "2024-07-14 12:00:01": accept both
    m = re.match(r"^(\d{4})(?:[:-](\d{2}))?(?:[:-](\d{2}))?(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", raw)
    if not m:
        return None, None
    y, mo, d, hh, mi, ss = m.groups()
    if hh:
        return f"{y}-{mo}-{d}T{hh}:{mi}:{ss or '00'}", "second"
    if d:
        return f"{y}-{mo}-{d}", "day"
    if mo:
        return f"{y}-{mo}", "month"
    return y, "year"
