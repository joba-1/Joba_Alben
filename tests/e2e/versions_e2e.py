"""E2E: version dialogs (photo text, album description) never show "null".

usage: python tests/e2e/versions_e2e.py <album-url> <server-log>
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG = sys.argv[1].rstrip("/"), Path(sys.argv[2])


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_text(errors="ignore")[pos:])
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


def ensure_description():
    """The versions dialog needs at least one version: write one if the album has none."""
    if page.locator(".tp-desc.muted").count():
        page.locator(".tp-tools button[title='Bearbeiten']").click()
        page.fill("dialog.modal[open] textarea", "Testbeschreibung")
        page.click("dialog.modal[open] button[value=yes]")
        page.wait_for_selector(".tp-desc:not(.muted)")


fails = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    page = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
    page.goto(BASE + "/login")
    page.fill("#email", "test@example.org")
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.fill("#code", code_after(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")
    for label, opener in (
        ("photo title versions", lambda: (page.goto(BASE + "/photo/2"), page.wait_for_selector(".panel .ptitle"),
                                          page.locator(".textblock.title button[title='Versionen']").click())),
        ("album description versions", lambda: (page.goto(BASE + "/"), page.wait_for_selector(".titlepage"),
                                                ensure_description(),
                                                page.locator(".tp-tools button[title='Versionen']").click())),
    ):
        opener()
        page.wait_for_selector("dialog.modal[open] .vpreview")
        page.wait_for_timeout(300)
        text = page.inner_text("dialog.modal[open]")
        bad = "null" in text
        print(f"{label}: {'shows null' if bad else 'ok'}")
        if bad:
            fails.append(label)
        page.keyboard.press("Escape")
    b.close()
print("FAILED: " + ", ".join(fails) if fails else "versions ok")
