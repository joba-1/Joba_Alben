# Joba_Alben — test plan

Frameworks: **pytest** (unit and integration via FastAPI `TestClient` and its WebSocket
client) and **Playwright** (headless Chromium and WebKit, with phone and desktop viewports).

## Unit (before every commit)

**Auth**
- Code generation and hashing, expiry, attempt counter, one live code per email.
- Allowlist matching (case-insensitive, exact match otherwise).
- Rate limiter windows.
- Session sliding: renew at most hourly, idle expiry, absolute cap, the ephemeral 12 h limit.

**Arrangement ops**
- Apply and inverse round-trips.
- Dense positions after every op.
- Refusing to remove a non-empty page.
- Undo refused after a concurrent move.
- Rollback to rev R equals the state at R.

**Text versions**
- 409 on a stale parent.
- Restore creates a new version.

**Import**
- Hashing and dedupe.
- EXIF and XMP extraction (fixtures: HEIC with Joba_Fotoarchiv XMP, JPEG without metadata, a rotated
  photo).
- Derivatives contain **no** EXIF or GPS.

## Integration / security (every minor release)

These cover spec-auth R4, R5, R6 and R11, with a test each:
- Every `/m/`, `/dl/` and `/ws` request without a session returns 401/403, including valid
  content hashes.
- POST with a wrong or missing `Origin`, or without the CSRF token, gets 403. A WebSocket
  handshake with a foreign `Origin` is rejected.
- `X-Forwarded-For` and `X-Forwarded-Proto` from an untrusted peer are ignored.
- Description, chat and page title with `<script>`/`onerror` payloads render inert. The CSP
  header is present.
- The code request response is identical for invited and unknown emails, in both body and
  timing (within tolerance).
- Removing an email from the config revokes its live session on the next request and closes
  its WebSocket.
- Feedback is stored and the mail is handed to SMTP (mock SMTP server).

## E2E (every minor release, Playwright)

- Login with the code from the mock mailbox; "stay logged in" unticked → logged out after the
  context restarts.
- Phone viewport: swipe pages, open a photo, swipe to the next photo across a page boundary,
  enter and leave full view.
- Desktop viewport: the spread shows two pages; keyboard navigation.
- Arrange mode: drag within a page, drag to the page strip, "Move to page…" menu; a second
  browser context sees the change live; undo.
- Live: the presenter navigates and two watchers follow. A watcher looks around and comes back
  with ⟲. Chat arrives and appears later as a photo comment. Presenter disconnect → handover.

## Performance check (manual, before each release)

- On a throttled connection (Playwright, 1 Mbit/s): the first album page is usable in < 3 s,
  and the transfer size of a photo change is below 300 KB on a phone viewport.
- Restore test of the backup (see admin.md), monthly via a systemd timer.

## Uploads (added in 0.2)

**Unit**
- Offset handling: a wrong offset gives 409 with the correct offset.
- Reservation against `max_photos`, including concurrent creates.
- SHA mismatch at complete, which must be rejected.
- Rejecting non-images (a renamed `.exe`, an SVG, a decompression bomb).
- GPS stripping removes every GPS and location tag (checked with exiftool on the stored file)
  when the policy is `remove`.

**Integration**
- Joba_Fotoarchiv stub. The worker re-reads the sidecar and creates AI text versions, and a
  human-edited field keeps its human text.

**E2E**
- Drop a folder (Playwright `setInputFiles` with a directory).
- Pause, continue, abort and retry.
- Network cut mid-file, then resume.
- Reload the page and drop the same files again; the upload continues from the stored offset.

## How to run

```bash
.venv/bin/python -m pytest -q                       # unit + integration (82 tests, ~35 s)
.venv/bin/joba-alben --config dev.yaml serve --mount # dev server with mail backend "log"
export ADMIN_EMAIL=<admin.email of dev.yaml>   # presenter/second browser in the E2E scripts
export PW_CHROMIUM=<path to a Chromium headless shell>   # optional; default: Playwright's own browser
B=http://127.0.0.1:<dev port>/album/<instance>; LOG=<server log>; OUT=<screenshot dir>
.venv/bin/python tests/e2e/smoke.py      $B $LOG $OUT   # views on desktop + phone, screenshots
.venv/bin/python tests/e2e/upload_e2e.py $B $LOG $OUT   # throttled upload, pause/continue, live push, dedupe
.venv/bin/python tests/e2e/live_e2e.py   $B $LOG $OUT   # presenter + phone watcher, look around, chat, full view
.venv/bin/python tests/e2e/fullview_e2e.py $B $LOG $OUT # full view: right photo, right aspect ratio, back
.venv/bin/python tests/e2e/dialogs_e2e.py  $B $LOG $OUT # dialogs close on cancel / Esc
.venv/bin/python tests/e2e/arrange_e2e.py  $B $LOG $OUT # drag between pages in Arrange
.venv/bin/python tests/e2e/versions_e2e.py $B $LOG      # version dialogs never show "null"
.venv/bin/python tests/e2e/remove_e2e.py   $B $LOG      # admin removes a photo, trash, restore
.venv/bin/python tests/e2e/map_e2e.py      $B $LOG $OUT # route map: stops, popup, photo <-> map (needs located photos)
.venv/bin/python tests/e2e/guest_e2e.py  $B $LOG $OUT   # guest link: create, join with a name, look/comment/present only, revoke
```

The E2E scripts read the login codes from the dev server log, which the `log` mail backend writes.
The app's CSP forbids string eval, so the scripts poll from Python rather than using Playwright's
`wait_for_function`.

## Status 2026-12-09 (1.0.0)

- pytest: 64 passing.
- The E2E scripts (smoke, upload, live with two people and with one login on two devices,
  full view, dialogs) pass against a dev instance seeded with 52 photos that have Joba_Fotoarchiv
  sidecars.
- The Joba_Fotoarchiv integration was verified against the real pipeline with a **copy** of the faces
  DB: faces got known names, the local LLM produced the de+en texts, and the worker turned them
  into AI text versions.
- Not yet run: WebKit/Safari, and real phones over the internet.
