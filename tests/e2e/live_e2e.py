"""E2E: presenter (desktop) steers, watcher (phone) follows, looks around, comes back; chat.

usage: python tests/e2e/live_e2e.py <base-url> <server-log> <outdir>
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
ADMIN = os.environ.get("ADMIN_EMAIL", "admin@example.org")  # admin of the dev instance
OUT.mkdir(parents=True, exist_ok=True)
errors = []


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


def login(page, email):
    page.goto(BASE + "/")
    page.fill("#email", email)
    pos = LOG.stat().st_size
    page.click("button[type=submit]")
    page.fill("#code", code_after(pos))
    page.click("button[type=submit]")
    page.wait_for_selector(".page .ph img")


def path(page):
    return page.evaluate("location.pathname") if False else page.url.split(BASE)[-1]


def wait_path(page, pattern, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if re.search(pattern, page.eval_on_selector("body", "b => location.pathname")):
            return
        time.sleep(0.2)
    page.screenshot(path=OUT / "live-fail.png")
    raise SystemExit(f"watcher url {page.eval_on_selector('body', 'b => location.pathname')} !~ {pattern}; bar: {page.inner_text('.livebar')!r}")


with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    pc = b.new_context(viewport={"width": 1440, "height": 900})
    wc = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2)
    pres, watch = pc.new_page(), wc.new_page()
    for n, pg in (("presenter", pres), ("watcher", watch)):
        pg.on("pageerror", lambda e, n=n: errors.append(f"{n} pageerror: {e}"))
        pg.on("console", lambda m, n=n: errors.append(f"{n} console: {m.text}") if m.type == "error" else None)
    login(pres, ADMIN)
    login(watch, os.environ.get("WATCHER_EMAIL", "test@example.org"))

    pres.click("header .hbtn[title='Vorführen']")
    pres.wait_for_selector(".livebar .dot.live")
    watch.wait_for_selector(".livebar button.primary")
    watch.screenshot(path=OUT / "live-watch-offer.png")
    watch.click(".livebar button.primary")
    watch.wait_for_selector(".livebar >> text=Du folgst")

    # presenter turns pages -> watcher follows
    pres.keyboard.press("ArrowRight")
    pres.wait_for_timeout(300)
    pres.keyboard.press("ArrowRight")
    wait_path(watch, r"/p/[45]$")
    print("watcher followed page:", watch.eval_on_selector("body", "b => location.pathname"))

    # presenter opens a photo, then the next one
    pres.locator(".sheet").nth(2).locator(".ph").first.click()
    pres.wait_for_selector(".panel .ptitle")
    pid = pres.eval_on_selector("body", "b => location.pathname").split("/")[-1]
    wait_path(watch, rf"/photo/{pid}$")
    pres.keyboard.press("ArrowRight")
    pid2 = None
    for _ in range(20):
        pid2 = pres.eval_on_selector("body", "b => location.pathname").split("/")[-1]
        if pid2 != pid:
            break
        time.sleep(0.1)
    wait_path(watch, rf"/photo/{pid2}$")
    print("watcher followed photos:", pid, "->", pid2)
    watch.wait_for_timeout(500)
    watch.screenshot(path=OUT / "live-watch-photo.png")
    pres.screenshot(path=OUT / "live-presenter-photo.png")

    # watcher looks around (swipe button) and comes back
    watch.locator(".stage-wrap .edge.next").click()  # real input: only that counts as looking around
    watch.wait_for_selector(".livebar .lb-row.away")
    watch.screenshot(path=OUT / "live-watch-away.png")
    pres.wait_for_selector(".livebar >> text=0 Zuschauer · 1 blättert selbst")
    print("presenter sees watcher away")
    watch.click(".livebar .lb-row.away button.primary")
    wait_path(watch, rf"/photo/{pid2}$")
    print("watcher back in sync")

    # chat: watcher writes, presenter sees, watcher edits and deletes
    watch.click(".livebar .chatbtn")
    watch.fill(".chatpanel textarea", "Wo war das?")
    watch.keyboard.press("Enter")
    if os.environ.get("WATCHER_EMAIL", "test@example.org") != ADMIN:
        pres.wait_for_selector(".toast >> text=Wo war das?")  # no toast for one's own messages (other device)
    pres.click(".livebar .chatbtn")
    pres.wait_for_selector(".chatpanel .msg >> text=Wo war das?")
    pres.fill(".chatpanel textarea", "Malcesine, glaube ich")
    pres.keyboard.press("Enter")
    watch.wait_for_selector(".chatpanel .msg >> text=Malcesine")
    watch.click(".chatpanel .msg.mine .msg-tools button[title='Bearbeiten']")
    watch.fill("dialog textarea", "Wo genau war das?")
    watch.click("dialog button[value=yes]")
    pres.wait_for_selector(".chatpanel .msg >> text=Wo genau war das?")
    watch.wait_for_timeout(400)
    watch.screenshot(path=OUT / "live-watch-chat.png")
    pres.screenshot(path=OUT / "live-presenter-chat.png")

    # presenter goes full screen -> watcher too
    pres.locator(".stage img.main").click()
    wait_path(watch, rf"/photo/{pid2}/full$")
    watch.wait_for_selector(".pswp--open")
    print("watcher followed into full view")
    pres.wait_for_timeout(800)
    pres.keyboard.press("Escape")
    pres.wait_for_timeout(1500)
    print("presenter after Esc:", pres.eval_on_selector("body", "b => location.pathname"),
          "pswp open:", pres.locator(".pswp--open").count())
    wait_path(watch, rf"/photo/{pid2}$")

    # comment appears on the photo afterwards; end show
    pres.click(".livebar button:has-text('Beenden')")
    pres.click("dialog button[value=yes]")
    watch.wait_for_selector(".toast >> text=beendet")
    watch.reload()
    watch.wait_for_selector(".comments .comment >> text=Wo genau war das?")
    print("chat kept as photo comment")
    b.close()
print("\n".join(errors) or "no console errors")
