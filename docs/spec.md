# Joba_Alben — main specification

Status: **1.0.0** (2026-12-09). Decisions from the reviews are folded in (§6).

## 1. Purpose

Show the photos of one group (a family, a group of friends, a trip) to that group in a private,
simple and attractive way, on phones and on wide screens.

The members:

- **contribute** photos (upload single files or whole folders),
- **arrange** them (order, pages),
- **describe** them (versioned texts),
- **watch together** (presenter and watchers with chat),
- **give feedback** to the owner.

**One instance = one album = one group.** Another group gets its own instance of the same
software: its own config, data directory, URL and email list (§3.2).

Non-goals: public sharing, likes and followers, video (maybe later), general photo management
(Joba_Fotoarchiv's job).

## 2. Requirements

### 2.1 Viewing

| # | Requirement |
|---|---|
| V1 | **Album view.** Photos are grouped into pages, like a printed album, with titles. On wide screens two pages are shown side by side as a *spread*; on phones one page fills the screen. |
| V2 | **Page navigation.** Swipe, arrow keys or the page strip move between pages. |
| V3 | **Photo view.** A large photo with title, description and, on request, technical metadata. Prev/next follow the album order across pages. |
| V4 | **Full view.** Fullscreen with no chrome, pinch/wheel zoom and swipe. A tap or Esc goes back. |
| V5 | **Fast display.** Displayed images are size-optimised derivatives, because the owner's uplink is slow (see [spec-images.md](spec-images.md)). |
| V6 | **Download.** Download delivers the stored **original**, plus a JPEG copy for HEIC files. |
| V7 | **Deep links.** Every view has a URL. |
| V8 | **Two languages.** Texts exist in German and English, as Joba_Fotoarchiv writes both. The UI language picks which one is shown, and the other language is the fallback. |

### 2.2 Contributing (upload)

| # | Requirement |
|---|---|
| U1 | **Every member can upload.** Single photos, multiple selection, **drag and drop of files and whole folders** (from Dolphin or Windows Explorer into the browser), a "choose folder" button, and the gallery picker on phones. |
| U2 | **Resumable.** Uploads are chunked, and members can **pause, continue, abort and retry**, per file and for everything. Interrupted uploads resume after a network failure or even a page reload: the files are dropped again, the server recognises them and continues from where it stopped. |
| U3 | **No duplicates.** A file whose content (SHA-256) is already in the album is not uploaded again. |
| U4 | **Processed by Joba_Fotoarchiv.** Uploaded photos go through Joba_Fotoarchiv: face recognition (known names), reverse geocoding, AI title and description (en+de), and the album **context** as background. Photos appear immediately; the texts arrive later. |
| U5 | **The uploader decides on location.** Per upload, with a per-photo override afterwards: *keep location* (shown as place and map link, and contained in the download) or *remove location* (GPS is stripped from the stored file before any processing, and nothing is shown). The decision is consistent everywhere (§6, Q5). |
| U6 | **Limits.** At most `max_photos` per album (default **400**), at most `max_file_mb` per file (default 60), image types only, with the file content checked rather than trusting the extension. |
| U7 | **Removing photos.** The uploader can remove their own photos and the admin can remove any. Removal is a soft delete into the admin trash, which can be restored there. |

### 2.3 Collaboration

| # | Requirement |
|---|---|
| C1 | **Arrange mode.** Reorder photos within a page, drag them between pages, add and remove empty pages, set page titles. Changes apply for everyone and are pushed live. |
| C2 | **Undo.** Every arrangement change is logged. Members can undo their own last change, and the admin can roll back. |
| C3 | **Versioned texts.** Titles, descriptions and page titles are versioned per language. Old versions can be viewed, compared and restored. |
| C4 | **Edit conflicts.** These are detected (optimistic concurrency). |

### 2.4 Live presentation

| # | Requirement |
|---|---|
| L1 | **Start a show.** Any member can start a *show* (presenter). Running shows are listed. |
| L2 | **Follow a show.** Watchers follow the presenter's view live. |
| L3 | **Look around.** A watcher can look around freely, and one tap brings them back. |
| L4 | **Chat.** Each show has a chat. Messages are tagged with the photo being shown and stay as **comments on that photo** after the show. |
| L5 | **Own messages.** Authors can **edit or delete their own** messages at any time. These are marked "edited" or "deleted". |
| L6 | **Hand over.** The presenter role can be handed over. |

### 2.5 Access and feedback

| # | Requirement |
|---|---|
| A1 | **Invited emails only.** Only the emails listed in the instance's config can log in. |
| A2 | **Email code plus device cookie.** The cookie slides for 30 days of inactivity; there is an opt-out for devices that are not the user's own. |
| A3 | **Own devices.** Users see and log out their own devices. |
| A4 | **Feedback.** A feedback form is reachable everywhere. It is stored and mailed to the admin, with the context attached. |
| A5 | **Start page and visibility.** `/album/` is the start page of all albums on the server. Not logged in, it lists the **public** albums (title, short text, "request access"). Logged in, it shows **my albums**: every album whose allowlist has the address, private ones included, with cover and photo count, and for an album's admin the members not yet invited and open access requests. Private albums never appear for anybody else. **Photos and texts are visible only to members**: "public" means *discoverable*, not *open*. |
| A7 | **Guest links.** Every member can create a link for guests (Ich → Gast-Links), to pass on themselves or to have it mailed from the album. A link is valid for 24 h and may be used by several people; each device logs in once with a name that must be unique in the album. Guests look at everything, chat (comments) and present or follow shows, with generous rate limits against abuse; they change nothing, upload nothing, download no originals and send no feedback. The issuer and the admin can revoke a link early; a guest login ends with its link. Details: spec-auth §3d. |
| A6 | **Invitations.** `joba-alben invite` mails every member on the allowlist who has not been invited yet: link, how the code login works, a short guide. Whoever was accepted after an access request gets the same mail, which answers the request. Each invitation is recorded, so nobody is mailed twice unless asked (`--resend`). |

## 3. Architecture

```
 browser (phone / laptop / TV)
   │  https://album.example.org/album/<instance>/   (+ WebSocket …/ws)
   ▼
 Apache (TLS); this Location must not be behind any single-sign-on / auth proxy
   │  ProxyPass /album/<instance>/ → http://127.0.0.1:8127/  (upgrade=websocket)
   ▼
 joba-alben@<instance> (systemd, uvicorn, one process)
   ├─ web       FastAPI routes, Jinja2 HTML, JSON API            spec-ui.md
   ├─ auth      email code, device sessions, CSRF/Origin         spec-auth.md
   ├─ live      WebSocket hub: shows, chat, push updates         spec-live.md
   ├─ upload    resumable chunked uploads, validation            spec-upload.md
   ├─ media     derivatives, auth'd delivery, downloads          spec-images.md
   ├─ worker    background queue: derivatives, Joba_Fotoarchiv runs, sidecar re-read
   ├─ store     SQLite (WAL)                                     spec-data.md
   └─ mail      SMTP → local relay (e.g. postfix on localhost:25)
        │
        ├── /var/lib/joba-alben/<instance>/  db, library/ (originals + .txt sidecars), derived/
        └── Joba_Fotoarchiv CLI with an instance-specific config:
              target = library/uploads/, shared faces DB (known names), geocoder, local LLM (Ollama)
```

### 3.1 Technology choices (with reasoning)

| Choice | Reasoning |
|---|---|
| **Python 3.13, FastAPI, Jinja2**, uv venv | Small, well-known stack; FastAPI has native WebSockets. |
| **Server-rendered HTML plus vanilla-JS modules**, no build step | The interactive parts are local widgets, and there is no toolchain to maintain. |
| **SortableJS** (vendored) | Touch-capable drag and drop, including between lists (pages). |
| **PhotoSwipe 5** (vendored) | Pinch-zoom, momentum swipe and fullscreen quirks are solved. |
| **SQLite (WAL)** | Small relational data with a single writer process. |
| **Pillow + pillow-heif** | HEIC and AVIF support, as already used by Joba_Fotoarchiv. |
| **Joba_Fotoarchiv as an optional subprocess** (off by default; the album works without it) with its own config (target = the instance's `library/uploads/`) | Joba_Fotoarchiv is an external photo pipeline (faces, geocoding, describe, translate) that writes `.txt` sidecars; Joba_Alben reuses it instead of copying it and parses the sidecars. A **shared faces DB** means people already named in the owner's photo library are recognised by name. |
| **Own chunked upload protocol** (tus-like: create, PATCH with offset, HEAD to resume) | It needs about 100 lines on each side. A tus server library would add a dependency and its own storage layout for little gain. |
| **In-process WebSocket hub** instead of a message broker (MQTT) | All participants are browsers of one service; a broker would add a hop and a second auth domain. Upgrade path in spec-live §4. |
| **Own email-code login**, not behind an SSO proxy | Guests are not household accounts, and email codes need no passwords. |
| **Vendored JS/CSS, no CDN** | Strict CSP, no third-party tracking. |

### 3.2 Deployment and multiple instances

- systemd template unit `joba-alben@<instance>.service`. The instance name selects:
  - config `/etc/joba-alben/<instance>.yaml`,
  - data `/var/lib/joba-alben/<instance>/`,
  - Joba_Fotoarchiv config `/etc/joba-alben/<instance>.fotoarchiv.yaml` (generated by `install.sh`).
- Code lives once in `/usr/local/lib/joba-alben` (uv venv) and runs as service user `joba-alben`.
- **Ports:** each instance listens on its own port on `127.0.0.1` (default 8127).
- **Public URL:** `https://<your-domain>/album/<instance>/`, one Apache include file per instance
  (`install.sh` writes it; site-specific paths come from `/etc/joba-alben/install.env`).
- **One login for all albums:** login codes and device sessions are in `/var/lib/joba-alben/shared.sqlite3`, the session cookie is valid for `/album/`; each album checks its own allowlist on every request (spec-auth §3c).
- **Configs** live in `/etc/joba-alben/` only (one `<album>.yaml` each, plus the optional
  `install.env`); the git checkout holds the example only.
- **Start page `/album/` (portal).** A small service of its own (`joba-alben portal`, unit `joba-alben-portal`, config `/etc/joba-alben/portal.yaml`). It reads the album configs next to it and serves `/album/` and `/album/_/...` only, so it can never shadow an album. It also offers the login and the device list for all albums.
- **Backup:** daily `sqlite3 .backup` plus rsync of `library/` (originals and sidecars) to
  `BACKUP_DIR` (e.g. a NAS mount). `derived/` can be regenerated.

## 4. Configuration (one file per instance)

```yaml
instance:  { name: summer-2024, title: "Summer 2024 – Lake Garda", visibility: public,
             blurb: "Two weeks at Lake Garda",
             context: "Family holiday at Lake Garda in July 2024 …" }
server:    { host: 127.0.0.1, port: 8127, root_path: /album/summer-2024,
             public_origin: "https://album.example.org", trusted_proxies: [127.0.0.1] }
data:      { dir: /var/lib/joba-alben/summer-2024 }
admin:     { email: "<owner>", name: "Alex" }
users:     [ { email: "…", name: "Anna" }, … ]          # allowlist, re-read on change
auth:      { code_ttl_min: 10, code_attempts: 5, session_idle_days: 30,
             session_absolute_days: 365, ephemeral_idle_hours: 12 }
upload:    { max_photos: 400, max_file_mb: 60, chunk_mb: 1, default_location: "" }
fotoarchiv: { enabled: true, cmd: "<python> <path>/joba_fotoarchiv.py", config: /etc/joba-alben/summer-2024.fotoarchiv.yaml,
             describe_instructions: "" }
mail:      { smtp_host: localhost, smtp_port: 25, from: "Fotoalbum <owner address>" }
images:    { thumb: 480, display: 1600, large: 2560, quality: 55 }
ui:        { default_lang: de, photos_per_new_page: 4 }
```

## 5. Engineering guidelines followed

| Topic | How |
|---|---|
| Specs first | This file and `spec-*.md`, plus `user.md`, `admin.md` and `test.md`, kept in sync with the code. |
| Configuration | One config file per instance (it *is* the instance), with an annotated example; site paths in `install.env`. |
| Storage | SQLite (WAL); backups via `deploy/backup.sh`. |
| Messaging | In-process WebSocket hub instead of a broker (see 3.1). |
| UI | Web app with its own SVG logo. |
| AI | Local models only (Ollama), via Joba_Fotoarchiv. |
| Security | OWASP Top 10 mapping in spec-auth.md, with tests for the traps. |
| Versioning | Semantic versioning; tags `vX.Y.Z`. |
| Tests | pytest for unit and integration, Playwright for E2E, see test.md. |
| Deployment | systemd template unit plus an idempotent `install.sh`. |

## 6. Decisions (review 2026-12-09)

| # | Decision |
|---|---|
| Q1 | Members upload (U1–U7). The admin CLI import stays for seeding, e.g. a folder of photos that already have Joba_Fotoarchiv sidecars. |
| Q2 | German UI, English for browsers set to English. |
| Q3 | One album per instance; other groups get their own instance. |
| Q4 | URL `/album/<instance>/` on the site's normal HTTPS port. The same-origin trade-off is in spec-auth R5. |
| Q5 | The uploader decides per upload, with a per-photo override: keep (shown and downloadable) or remove (stripped before processing). **No preselection** (owner decision 2026-12-09): both options are equally easy to pick, and the upload starts only once one is chosen. The server rejects uploads without a choice (`location_required`). Note that *remove → keep* cannot be undone later, because the coordinates are gone. |
| Q6 | Chat is kept as photo comments. Authors can edit or delete their own messages, which are marked as such. |

## 7. Milestones

| Version | Content |
|---|---|
| 0.1 ✔ | Seed import, album/photo/full views, auth, downloads, text versions, arrangement with undo, feedback, access requests. |
| 0.2 ✔ | Uploads (resumable) with the Joba_Fotoarchiv pipeline and location choice. |
| 0.3 ✔ | Live shows, chat, photo comments. Deployment files (`install.sh`, units, Apache location). |
| 0.3.x–0.4.x ✔ | First deployment and fixes from the owner's review: full view, dialogs, gmail aliases, presenter as device, album description, describe style, German translation. |
| 1.0.0 ✔ | First release (2026-12-09): version, author and repository link in the footer of the public `/album/` page. |
| 1.2.0 ✔ | Start page with one login for all albums (shared sessions, my albums incl. private ones, admin hints); the static directory page is gone. |
| 1.1.0 ✔ | Renamed to **Joba_Alben** (package `joba_alben`, command `joba-alben`, paths `/etc|/var/lib|/usr/local/lib/joba-alben`); `invite` command; configs only in `/etc/joba-alben/`. |
| later | Admin web UI (trash, rollback, devices), automatic re-translation of edited texts. |
