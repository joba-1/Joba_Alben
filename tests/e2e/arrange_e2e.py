"""E2E: dragging in the album view shows the hint; dragging in Arrange mode really moves photos.

usage: python tests/e2e/arrange_e2e.py <album-url> <server-log> <outdir>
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
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


def layout(page):
    return page.eval_on_selector_all(".apage .grid", "gs => gs.map(g => [...g.querySelectorAll('.athumb')].map(a => +a.dataset.id))")


def mouse_drag(page, src, dst):
    a, b = src.bounding_box(), dst.bounding_box()
    page.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 3)
    page.mouse.down()
    for i in range(1, 21):   # several steps: SortableJS needs real movement
        page.mouse.move(a["x"] + (b["x"] + 20 - a["x"]) * i / 20, a["y"] + (b["y"] + b["height"] / 2 - a["y"]) * i / 20)
        page.wait_for_timeout(15)
    page.mouse.up()


fails = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    page = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    page.goto(BASE + "/")
    page.fill("#email", "test@example.org")
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.fill("#code", code_after(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")
    page.wait_for_timeout(500)

    # 1) album view: a mouse drag on a photo shows the hint and does not open the photo
    ph = page.locator(".sheet").first.locator(".ph").first
    mouse_drag(page, ph, page.locator(".page-body").first)
    page.wait_for_timeout(400)
    hint = page.locator(".toast", has_text="Anordnen").count()
    print("album view drag -> hint:", bool(hint), "| still in album view:", "/photo/" not in page.url)
    if not hint or "/photo/" in page.url:
        fails.append("album view hint")

    # 2) arrange mode: drag the first photo of page 1 into page 2
    page.goto(BASE + "/arrange")
    page.wait_for_selector(".apage .athumb")
    before = layout(page)
    moved = before[0][0]
    ops = []
    page.on("request", lambda r: ops.append(r.url) if "/api/op" in r.url else None)
    mouse_drag(page, page.locator(".apage .grid").nth(0).locator(".athumb img").first,
               page.locator(".apage .grid").nth(1).locator(".athumb").first)
    page.wait_for_timeout(1500)
    after = layout(page)
    print("arrange drag -> /api/op sent:", len(ops), "| photo", moved, "now on page 2:", moved in after[1])
    if not ops or moved not in after[1]:
        fails.append("arrange drag")
    page.screenshot(path=OUT / "arrange-after-drag.png")
    # 3) undo puts it back
    page.click(".arrange-banner button:has-text('Rückgängig')")
    page.wait_for_timeout(1200)
    print("undo -> back on page 1:", moved in layout(page)[0])
    if moved not in layout(page)[0]:
        fails.append("undo")
    b.close()
print("FAILED: " + ", ".join(fails) if fails else "arrange ok")
