"""E2E: upload via file picker, pause/continue, live update in a second browser.

usage: python tests/e2e/upload_e2e.py <base-url> <server-log> <outdir>
"""
import io
import os
import random
import re
import sys
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
ADMIN = os.environ.get("ADMIN_EMAIL", "admin@example.org")  # admin of the dev instance
OUT.mkdir(parents=True, exist_ok=True)


def code_after(pos: int) -> str:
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


def make_files(n: int, big: bool) -> list[Path]:
    d = OUT / "upl"
    d.mkdir(exist_ok=True)
    out = []
    for i in range(n):
        w, h = (3000, 2000) if big else (1200, 800)
        im = Image.effect_noise((w, h), 60).convert("RGB")  # noise compresses badly: several MB
        im = Image.merge("RGB", [ch.point(lambda v, k=k: (v + random.randint(0, 255) * k) % 256) for k, ch in enumerate(im.split())])
        p = d / f"upload-{int(time.time())}-{i}.jpg"
        im.save(p, quality=95)
        out.append(p)
    return out


def wait_until(page, js_fn_on_items, sel, timeout=60):
    """Poll in Python (the app's CSP forbids Playwright's string-eval wait_for_function)."""
    end = time.time() + timeout
    while time.time() < end:
        if page.eval_on_selector_all(sel, js_fn_on_items):
            return
        time.sleep(0.3)
    raise SystemExit(f"timeout waiting on {sel}")


errors = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    watcher_ctx = b.new_context(viewport={"width": 1280, "height": 800})
    watcher = watcher_ctx.new_page()
    login(watcher, ADMIN)
    n_before = watcher.locator(".mini").count()

    ctx = b.new_context(viewport={"width": 1280, "height": 800})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type == "error" else None)
    login(page, "test@example.org")
    cdp = ctx.new_cdp_session(page)  # slow uplink: 2 Mbit/s, 80 ms
    cdp.send("Network.enable")
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 80,
             "downloadThroughput": 2_000_000 / 8, "uploadThroughput": 2_000_000 / 8})
    files = make_files(3, big=True)
    page.click("header .hbtn[title='Hochladen']")
    with page.expect_file_chooser() as fc:
        page.click("dialog button[value=files]")
    fc.value.set_files([str(f) for f in files])
    page.wait_for_selector(".upload-dialog")
    page.screenshot(path=OUT / "upload-dialog.png")
    assert page.locator("input[name=loc]:checked").count() == 0, "location must not be preselected"
    page.click("dialog button[value=yes]")           # refused: no choice yet
    page.wait_for_selector(".upload-dialog fieldset.need")
    page.check("input[name=loc][value=remove]")
    page.click("dialog button[value=yes]")
    page.wait_for_selector(".uq-item[data-state=uploading]", timeout=30000)
    page.wait_for_timeout(3000)
    page.click(".uq-head button[title='Alle pausieren']")
    page.wait_for_timeout(500)
    states = page.eval_on_selector_all(".uq-item", "els => els.map(e => e.dataset.state)")
    page.screenshot(path=OUT / "upload-paused.png")
    print("after pause:", states)
    offs1 = page.eval_on_selector_all(".uq-item .bar i", "els => els.map(e => e.style.width)")
    page.wait_for_timeout(2000)
    offs2 = page.eval_on_selector_all(".uq-item .bar i", "els => els.map(e => e.style.width)")
    assert offs1 == offs2, "progress moved while paused"
    print("paused progress:", offs1)
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 5,
             "downloadThroughput": -1, "uploadThroughput": -1})
    page.click(".uq-head button[title='Alle fortsetzen']")
    wait_until(page, "els => els.length && els.every(e => e.dataset.state === 'done')", ".uq-item")
    page.screenshot(path=OUT / "upload-done.png")
    # finished uploads cannot be aborted (not even optically), and the queue tidies itself up
    abort_visible = page.locator(".uq-head button[title='Alle abbrechen']").is_visible()
    states = page.eval_on_selector_all(".uq-item", "els => els.map(e => e.dataset.state)")
    print("after done: abort-all visible:", abort_visible, "| states:", states)
    assert not abort_visible and all(st == "done" for st in states)
    end = time.time() + 10
    while time.time() < end and page.eval_on_selector(".uqueue", "q => !q.hidden"):
        time.sleep(0.3)
    hidden = page.eval_on_selector(".uqueue", "q => q.hidden")
    print("queue hidden by itself after completion:", hidden)
    assert hidden
    # watcher sees a new page appear without reloading
    wait_until(watcher, f"els => els.length > {n_before}", ".mini", 30)
    print("watcher pages:", n_before, "->", watcher.locator(".mini").count())
    # duplicate detection
    page.click("header .hbtn[title='Hochladen']")
    with page.expect_file_chooser() as fc:
        page.click("dialog button[value=files]")
    fc.value.set_files([str(files[0])])
    page.check("input[name=loc][value=keep]")
    page.click("dialog button[value=yes]")
    page.wait_for_selector(".uq-item[data-state=duplicate]", timeout=20000)
    print("duplicate detected")
    b.close()
print("\n".join(errors) or "no console errors")
