"""E2E: every dialog closes with its cancel button, also with empty required fields.

usage: python tests/e2e/dialogs_e2e.py <base-url> <server-log>
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG = sys.argv[1], Path(sys.argv[2])


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


fails = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    page = b.new_context(viewport={"width": 1280, "height": 800}).new_page()
    page.goto(BASE + "/")
    page.fill("#email", "test@example.org")
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.fill("#code", code_after(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")

    def check(label, opener):
        opener()
        page.wait_for_selector("dialog.modal[open]")
        page.click("dialog.modal[open] button:has-text('Abbrechen')")
        page.wait_for_timeout(300)
        n = page.locator("dialog.modal[open]").count()
        print(f"{label}: {'closes' if n == 0 else 'STAYS OPEN'} on Abbrechen")
        if n:
            fails.append(label)
            page.keyboard.press("Escape")

    check("feedback", lambda: page.click("header .hbtn[title='Feedback']"))
    check("upload menu", lambda: page.click("header .hbtn[title='Hochladen']"))
    page.locator(".ph").first.click()
    page.wait_for_selector(".panel .ptitle")
    page.goto(BASE + "/arrange")
    page.wait_for_selector(".apage")
    check("photo menu", lambda: page.locator(".athumb .menu-btn").first.click())
    check("page title", lambda: page.locator(".ptitle-edit").first.click())
    b.close()
print("FAILED: " + ", ".join(fails) if fails else "all dialogs close")
