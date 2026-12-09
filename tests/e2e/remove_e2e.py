"""E2E: the admin removes a photo in the photo view, finds it in the trash, restores it.

usage: ADMIN_EMAIL=... python tests/e2e/remove_e2e.py <album-url> <server-log>
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG = sys.argv[1].rstrip("/"), Path(sys.argv[2])
ADMIN = os.environ.get("ADMIN_EMAIL", "admin@example.org")


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_text(errors="ignore")[pos:])
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


fails = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    page = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    page.goto(BASE + "/login")
    page.fill("#email", ADMIN)
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.fill("#code", code_after(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")
    count = lambda: page.eval_on_selector("body", "async b => (await (await fetch('" + BASE + "/api/album')).json()).pages.reduce((a, p) => a + p.photos.length, 0)")
    before = count()
    page.goto(BASE + "/photo/3")
    page.wait_for_selector(".panel .downloads .remove")
    page.click(".panel .downloads .remove")
    page.click("dialog.modal[open] button[value=yes]")
    page.wait_for_timeout(1200)
    print("removed: url now", page.url.split("/album/")[-1], "| photos", before, "->", count())
    if count() != before - 1 or page.url.endswith("/photo/3"):
        fails.append("remove")
    page.goto(BASE + "/arrange")
    page.wait_for_selector(".trash:not([hidden]) .athumb")
    print("trash shows:", page.inner_text(".trash h2"))
    page.click(".trash .restore")
    page.wait_for_timeout(1200)
    print("restored: photos", count(), "| trash hidden:", page.locator(".trash").is_hidden())
    if count() != before or not page.locator(".trash").is_hidden():
        fails.append("restore")
    b.close()
print("FAILED: " + ", ".join(fails) if fails else "remove/restore ok")
