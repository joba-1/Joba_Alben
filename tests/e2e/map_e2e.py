"""E2E: travel route - title page button, map with numbered stops, popup, jump to the photo.

usage: python tests/e2e/map_e2e.py <album-url> <server-log> <screenshot-dir>
Needs at least two photos with a location (different places).
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_text(errors="ignore")[pos:])
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


fails, errors = [], []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    for label, vp in (("desktop", {"width": 1280, "height": 860}), ("phone", {"width": 390, "height": 760})):
        ctx = b.new_context(viewport=vp, is_mobile=label == "phone", has_touch=label == "phone")
        page = ctx.new_page()
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/login")
        page.fill("#email", "test@example.org")
        pos = LOG.stat().st_size
        page.click("button[type=submit]")
        page.fill("#code", code_after(pos))
        page.click("button[type=submit]")
        page.wait_for_selector(".titlepage .tp-route")
        page.click(".titlepage .tp-route")
        page.wait_for_selector(".mv-stop")
        page.wait_for_timeout(1500)   # tiles
        stops = page.locator(".mv-stop").count()
        tiles = page.eval_on_selector_all(".leaflet-tile-loaded", "els => els.length")
        print(f"{label}: {stops} stops, {tiles} tiles loaded, info '{page.inner_text('.mv-head .small')}'")
        if stops < 2 or tiles == 0:
            fails.append(f"{label} map")
        page.screenshot(path=OUT / f"map-{label}.png")
        page.locator(".mv-stop").first.click()
        page.wait_for_selector(".mv-pop img")
        print(f"{label}: popup '{page.inner_text('.mv-pop b')}' / '{page.inner_text('.mv-pop .small')}'")
        page.screenshot(path=OUT / f"map-{label}-popup.png")
        page.locator(".mv-pop a").first.click()
        page.wait_for_selector(".panel .ptitle")
        url = page.url.split("/album/")[-1]
        print(f"{label}: thumbnail opened {url}")
        if "/photo/" not in url:
            fails.append(f"{label} popup link")
        # photo view links back to its place on the map
        page.locator(".meta .where a", has_text="Reiseroute").click()
        page.wait_for_selector(".leaflet-popup .mv-pop")
        print(f"{label}: photo view -> map with open popup '{page.inner_text('.leaflet-popup .mv-pop b')}'")
        page.goto(BASE + "/map")              # direct URL / reload, not just in-app navigation
        page.wait_for_selector(".mv-stop")
        print(f"{label}: direct /map ok")
        ctx.close()
    b.close()
if errors:
    print("console errors:", errors[:5])
    fails.append("console errors")
print("FAILED: " + ", ".join(fails) if fails else "map ok")
