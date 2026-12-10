"""E2E: start page -> one login -> album without second login -> back to the start page.

usage: python tests/e2e/portal_e2e.py <portal-url> <server-log> <outdir>    (portal-url e.g. http://127.0.0.1:18127/album)
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
EMAIL = os.environ.get("MEMBER_EMAIL", "test@example.org")


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


errors = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    for name, kw in (("desktop", dict(viewport={"width": 1280, "height": 800})),
                     ("phone", dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2))):
        page = b.new_context(**kw).new_page()
        page.on("pageerror", lambda e, n=name: errors.append(f"{n}: {e}"))
        page.goto(BASE + "/")
        page.screenshot(path=OUT / f"portal-{name}-anon.png")
        page.click("a.button.primary")
        page.fill("#email", EMAIL)
        pos = LOG.stat().st_size
        page.click("button[type=submit]")
        page.fill("#code", code_after(pos))
        page.click("button[type=submit]")
        page.wait_for_selector(".acard img")
        page.wait_for_timeout(600)
        page.screenshot(path=OUT / f"portal-{name}-mine.png", full_page=True)
        page.click(".acard > a")
        page.wait_for_selector(".page .ph img", timeout=15000)     # album opened: no second login
        print(name, "album opened without second login:", page.url.split("/album/")[-1])
        page.click("header a.home")
        page.wait_for_selector(".acard")
        print(name, "back on the start page")
    b.close()
print("\n".join(errors) or "no page errors")
