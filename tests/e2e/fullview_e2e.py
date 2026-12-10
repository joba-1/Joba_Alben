"""E2E: swipe in full view, return to the photo view -> same photo, correct aspect ratio.

usage: python tests/e2e/fullview_e2e.py <base-url> <server-log> <outdir>
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


def state(page):
    """(path photo id, shown image sha, rendered w/h ratio, natural w/h ratio of the photo)"""
    return page.eval_on_selector(".stage img.main", """img => {
        const id = +location.pathname.split('/').filter(Boolean).pop();
        const sha = (img.getAttribute('src').match(/m\\/([0-9a-f]{64})\\//) || [])[1];
        return [id, sha, img.clientWidth / img.clientHeight, img.naturalWidth / img.naturalHeight];
    }""")


failures = []
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    for name, kw in (("desktop", dict(viewport={"width": 1440, "height": 900})),
                     ("phone", dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2))):
        page = b.new_context(**kw).new_page()
        page.goto(BASE + "/")
        page.fill("#email", "test@example.org")
        pos = LOG.stat().st_size
        page.click("button[type=submit]")
        page.fill("#code", code_after(pos))
        page.click("button[type=submit]")
        page.wait_for_selector(".page .ph img")
        # open a portrait photo next to landscape ones so a wrong ratio shows
        page.locator(".ph").first.click()
        page.wait_for_selector(".panel .ptitle")
        for steps in (3, 2):
            page.locator(".stage img.main").click()
            page.wait_for_selector(".pswp--open")
            page.wait_for_timeout(500)
            for _ in range(steps):
                page.keyboard.press("ArrowRight")
                page.wait_for_timeout(350)
            page.keyboard.press("Escape")
            page.wait_for_selector(".pswp--open", state="detached")
            page.wait_for_timeout(900)
            vp = page.viewport_size  # leaving browser fullscreen resizes the window
            page.set_viewport_size({"width": vp["width"] - 37, "height": vp["height"] - 53})
            page.wait_for_timeout(300)
            page.set_viewport_size(vp)
            page.wait_for_timeout(300)
            pid, sha, ratio, natural = state(page)
            sha_expected = page.eval_on_selector("body", f"async b => (await (await fetch('{BASE}/api/photo/{pid}')).json()).sha")
            if sha != sha_expected:
                failures.append(f"{name}: URL says photo {pid} but another image is shown")
            title = page.inner_text(".panel .ptitle")
            ok_ratio = abs(ratio - natural) < 0.02
            print(f"{name}: url photo {pid}, shown {'ok' if sha == sha_expected else 'WRONG'} image, ratio {ratio:.3f} vs natural {natural:.3f}, title {title[:40]!r}")
            if not ok_ratio:
                failures.append(f"{name}: wrong aspect ratio after returning ({ratio:.3f} vs {natural:.3f})")
            page.screenshot(path=OUT / f"fullview-return-{name}-{steps}.png")
    b.close()
print("\n".join(failures) or "aspect ok")
