"""E2E: a member creates a guest link on "Ich", a guest joins with a name on a phone, can look,
comment and present but sees no editing, upload or download; the member revokes the link and
the guest is out at once.

usage: python tests/e2e/guest_e2e.py <album-url> <server-log> <outdir>
       (the member is $MEMBER_EMAIL, default test@example.org)
"""
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, LOG, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
MEMBER = os.environ.get("MEMBER_EMAIL", "test@example.org")


def code_after(pos):
    for _ in range(50):
        m = re.findall(r"lautet:\s+(\d{6})", LOG.read_bytes()[pos:].decode(errors="ignore"))
        if m:
            return m[-1]
        time.sleep(0.2)
    raise SystemExit("no code")


def wait_until(fn, what, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return
        time.sleep(0.2)
    raise SystemExit(f"timeout: {what}")


errors = []


def watch(page, name):
    # the guest pages answer 400/403/404 on purpose (name taken, access ended, link invalid);
    # failed API calls are checked in the server log instead
    page.on("console", lambda m: errors.append(f"{name} console {m.type}: {m.text}")
            if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
    page.on("pageerror", lambda e: errors.append(f"{name} pageerror: {e}"))


LOG_START = LOG.stat().st_size
with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM")
    b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()

    # --- member creates a link
    mctx = b.new_context(viewport={"width": 1280, "height": 860}, locale="de-DE")
    m = mctx.new_page()
    watch(m, "member")
    m.goto(BASE + "/")
    m.fill("#email", MEMBER)
    pos = LOG.stat().st_size
    m.click("button[type=submit]")
    m.wait_for_selector("#code")
    m.fill("#code", code_after(pos))
    m.click("button[type=submit]")
    m.wait_for_selector(".page .ph img")
    m.goto(BASE + "/me")
    m.get_by_role("button", name="+ Gast-Link erstellen").click()
    m.locator("dialog.modal input").first.fill("Nachbarn")
    m.locator("dialog.modal").get_by_role("button", name="Erstellen", exact=True).click()
    link = m.locator("dialog.modal .linkfield").input_value()
    assert "/g/" in link, link
    m.screenshot(path=OUT / "member-link-created.png")
    m.locator("dialog.modal").get_by_role("button", name="Schließen").click()
    m.wait_for_selector(".guestlinks li")

    # --- guest joins on a phone
    gctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                         device_scale_factor=2, locale="de-DE")
    g = gctx.new_page()
    watch(g, "guest")
    g.goto(link)
    g.screenshot(path=OUT / "guest-name-form.png")
    g.fill("#name", "Tess")                       # a member's name: refused
    g.click("button[type=submit]")
    g.wait_for_selector("p.error")
    g.fill("#name", "Gina")
    g.click("button[type=submit]")
    g.wait_for_selector(".page .ph img")
    assert g.locator("header .hbtn[title='Hochladen']").count() == 0
    assert g.locator("header .hbtn[title='Anordnen']").count() == 0
    assert g.locator("header .hbtn[title='Feedback']").count() == 0
    g.screenshot(path=OUT / "guest-album.png")
    g.locator(".ph").first.click()
    g.wait_for_selector(".panel .ptitle")
    assert not g.locator(".downloads").is_visible()
    assert g.locator(".textblock button[title='Bearbeiten']").filter(has_text="✎").evaluate_all(
        "bs => bs.filter(b => b.offsetParent !== null).length") == 0
    g.fill(".comment-form textarea", "Schön hier!")
    g.click(".comment-form button[type=submit]")
    g.wait_for_selector(".comment b:has-text('Gina (Gast)')")
    g.screenshot(path=OUT / "guest-photo.png")
    g.goto(link.rsplit("/g/", 1)[0] + "/arrange")   # no arrange mode for guests: falls back to the album
    g.wait_for_selector(".page .ph img")
    assert g.locator(".arrange, .sortable-ghost").count() == 0

    # --- guest presents, the member watches
    g.locator("header .hbtn[title='Vorführen']").click()
    g.wait_for_selector(".livebar .lb-row")
    m.goto(BASE + "/")
    m.wait_for_selector(".livebar .lb-row")
    m.screenshot(path=OUT / "member-sees-guest-show.png")
    assert "Gina" in m.locator(".livebar").inner_text()

    # --- the member revokes, the guest is out
    m.goto(BASE + "/me")
    m.wait_for_selector(".guestlinks li")
    assert "Gina" in m.locator(".guestlinks").inner_text()
    m.locator(".guestlinks li button", has_text="Zurückziehen").click()
    m.locator("dialog.modal").get_by_role("button", name="Zurückziehen").click()
    m.wait_for_selector(".guestlinks .muted:has-text('Keine aktiven Gast-Links')")
    wait_until(lambda: "beendet" in g.content(), "guest sees that the access ended")
    g.screenshot(path=OUT / "guest-ended.png")
    g.goto(link)
    assert "abgelaufen oder wurde zurückgezogen" in g.content()
    b.close()

errors += [ln for ln in LOG.read_bytes()[LOG_START:].decode(errors="ignore").splitlines()
           if re.search(r'"(GET|POST|PATCH|HEAD) \S*/(api|m|dl)/\S* HTTP/1.1" 4\d\d', ln)]
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print("guest e2e ok")
