"""Manual E2E smoke: login via the dev log backend, walk through the views, take screenshots.

usage: python tests/e2e/smoke.py <base-url> <server-log> <outdir>
"""
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
EMAIL = "test@example.org"


def latest_code(after: int) -> str:
    for _ in range(50):
        txt = LOG.read_bytes()[after:].decode(errors="ignore")
        m = re.findall(r"lautet:\s+(\d{6})", txt)
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code in log")


def login(page):
    page.goto(BASE + "/")
    page.fill("#email", EMAIL)
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.wait_for_selector("#code")
    page.fill("#code", latest_code(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")


errors = []
with sync_playwright() as p:
    import os
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    for name, vp, mobile in (("desktop", {"width": 1440, "height": 900}, False),
                             ("phone", {"width": 390, "height": 844}, True)):
        ctx = b.new_context(viewport=vp, is_mobile=mobile, has_touch=mobile, device_scale_factor=2 if mobile else 1)
        page = ctx.new_page()
        page.on("console", lambda m, n=name: errors.append(f"{n} console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e, n=name: errors.append(f"{n} pageerror: {e}"))
        login(page)
        page.wait_for_timeout(800)
        page.screenshot(path=OUT / f"{name}-album.png")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(900)
        page.screenshot(path=OUT / f"{name}-album-next.png")
        page.locator(".sheet").nth(1).locator(".ph").first.click()
        page.wait_for_selector(".panel .ptitle")
        page.wait_for_timeout(600)
        page.screenshot(path=OUT / f"{name}-photo.png")
        page.locator("details.tech summary").click()
        page.wait_for_timeout(200)
        page.screenshot(path=OUT / f"{name}-photo-tech.png", full_page=True)
        page.locator(".stage img.main").click()
        page.wait_for_selector(".pswp--open")
        page.wait_for_timeout(1200)
        page.screenshot(path=OUT / f"{name}-full.png")
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        page.goto(BASE + "/arrange")
        page.wait_for_selector(".apage")
        page.wait_for_timeout(600)
        page.screenshot(path=OUT / f"{name}-arrange.png")
        ctx.close()
    b.close()
print("\n".join(errors) or "no console errors")
