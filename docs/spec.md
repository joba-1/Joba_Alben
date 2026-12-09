# Fotoalbum — main specification

Status: **draft 0.2** (2026-12-09). Decisions from the first review are folded in (§6).

## 1. Purpose

Show the photos of one group (first instance: **"the group"**, a trip to Lake Garda in April
2024) to that group in a private, simple and attractive way, on phones and on wide screens.

The members:

- **contribute** photos (upload single files or whole folders),
- **arrange** them (order, pages),
- **describe** them (versioned texts),
- **watch together** (presenter and watchers with chat),
- **give feedback** to the owner.

**One instance = one album = one group.** Another group gets its own instance of the same
software: its own config, data directory, URL and email list (§3.2).

Non-goals: public sharing, likes and followers, video (maybe later), general photo management
(PhotoSync's job).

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
| V8 | **Two languages.** Texts exist in German and English, as PhotoSync writes both. The UI language picks which one is shown, and the other language is the fallback. |

### 2.2 Contributing (upload)

| # | Requirement |
|---|---|
| U1 | **Every member can upload.** Single photos, multiple selection, **drag and drop of files and whole folders** (from Dolphin or Windows Explorer into the browser), a "choose folder" button, and the gallery picker on phones. |
| U2 | **Resumable.** Uploads are chunked, and members can **pause, continue, abort and retry**, per file and for everything. Interrupted uploads resume after a network failure or even a page reload: the files are dropped again, the server recognises them and continues from where it stopped. |
| U3 | **No duplicates.** A file whose content (SHA-256) is already in the album is not uploaded again. |
| U4 | **Processed by PhotoSync.** Uploaded photos go through PhotoSync: face recognition (known names), reverse geocoding, AI title and description (en+de), and the album **context** as background. Photos appear immediately; the texts arrive later. |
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
| A5 | **Visibility per album: `public` or `private`.** A public album's **title** is listed on the directory page `/album/`, and its login page offers **"Request access"**: name, email and message, mailed to the admin and stored. A private album is not listed, and its login page shows only the code login. **In both cases the photos and texts are visible only after login**: "public" means *discoverable*, not *open*. `summer-2024` is public. |
| A6 | **Accepted requests.** When the admin adds a requester's email to the allowlist, the requester automatically gets a mail "You now have access: <link>". |

## 3. Architecture

```
 browser (phone / laptop / TV)
   │  https://album.example.org/album/summer-2024/   (+ WebSocket …/ws)
   ▼
 Apache front door "www" on the server — TLS; this Location is EXEMPT from the SSO proxy
   │  ProxyPass /album/summer-2024/ → http://127.0.0.1:8127/  (upgrade=websocket)
   ▼
 fotoalbum@summer-2024 (systemd, uvicorn, one process)
   ├─ web       FastAPI routes, Jinja2 HTML, JSON API            spec-ui.md
   ├─ auth      email code, device sessions, CSRF/Origin         spec-auth.md
   ├─ live      WebSocket hub: shows, chat, push updates         spec-live.md
   ├─ upload    resumable chunked uploads, validation            spec-upload.md
   ├─ media     derivatives, auth'd delivery, downloads          spec-images.md
   ├─ worker    background queue: derivatives, PhotoSync runs, sidecar re-read
   ├─ store     SQLite (WAL)                                     spec-data.md
   └─ mail      SMTP → the server postfix (local mail relay)
        │
        ├── /var/lib/fotoalbum/summer-2024/  db, library/ (originals + .txt sidecars), derived/
        └── PhotoSync CLI (installed copy) with an instance-specific config:
              target = library/, faces DB = the shared one (known names), Photon, Ollama (local LLM)
```

### 3.1 Technology choices (with reasoning)

| Choice | Reasoning |
|---|---|
| **Python 3.13, FastAPI, Jinja2**, uv venv | The same stack as [another app] on the server. FastAPI has native WebSockets. |
| **Server-rendered HTML plus vanilla-JS modules**, no build step | The interactive parts are local widgets, and there is no toolchain to maintain. |
| **SortableJS** (vendored) | Touch-capable drag and drop, including between lists (pages). |
| **PhotoSwipe 5** (vendored) | Pinch-zoom, momentum swipe and fullscreen quirks are solved. |
| **SQLite (WAL)** | Small relational data with a single writer process (§3). |
| **Pillow + pillow-heif** | HEIC and AVIF support, as already used by PhotoSync. |
| **PhotoSync as a subprocess** with its own config (target = the instance's `library/`) | Reuses the whole pipeline instead of copying it: faces, geocoding, describe, translate. The `.txt` sidecar stays PhotoSync's output format, and fotoalbum parses it. The **shared faces DB** means people already named in the owner's library (e.g. the summer-2024 members) are recognised by name. |
| **Own chunked upload protocol** (tus-like: create, PATCH with offset, HEAD to resume) | It needs about 100 lines on each side. A tus server library would add a dependency and its own storage layout for little gain. |
| **In-process WebSocket hub** instead of MQTT | All participants are browsers of one service. **Deviation from §4**, with a documented upgrade path (spec-live §4). |
| **Own email-code login**, Location exempt from the SSO proxy | Guests are not household accounts, and email codes need no passwords. |
| **Vendored JS/CSS, no CDN** | Strict CSP, no third-party tracking. |

### 3.2 Deployment and multiple instances

- systemd template unit `fotoalbum@<instance>.service`. The instance name selects:
  - config `/etc/fotoalbum/<instance>.yaml`,
  - data `/var/lib/fotoalbum/<instance>/`,
  - PhotoSync config `/etc/fotoalbum/<instance>.photo-sync.yaml` (generated by `install.sh`).
- Code lives once in `/usr/local/lib/fotoalbum` (uv venv) and runs as service user `fotoalbum`.
- **Ports:** `summer-2024` uses **127.0.0.1:8127** (port plan N = 27). Further instances get
  a port from config; the port plan page needs an entry per instance.
- **Public URL:** `https://album.example.org/album/<instance>/`, one Apache `Location`
  file per instance under `/etc/apache2/conf.d/`.
- **Directory `/album/`.** A static `index.html` that lists the public instances: title, short text and link. `fotoalbum directory` generates it from `/etc/fotoalbum/*.yaml`. The install script runs it, and so does a systemd path unit whenever a config changes. Apache serves it as a plain file, so the directory needs no process or port of its own. Access requests are handled by each instance (`POST /album/<instance>/request-access`).
- **Backup:** daily `sqlite3 .backup` plus rsync of `library/` (originals and sidecars) to the
  NAS. `derived/` can be regenerated.

## 4. Configuration (one file per instance)

```yaml
instance:  { name: summer-2024, title: "Summer Group — Lake Garda 2024", visibility: public,
             blurb: "Ostern 2024 in der Lake Garda",
             context: "Scanned slides from an Easter trip to Lake Garda and the the lake shore, 1–12 April 2024 …" }
server:    { host: 127.0.0.1, port: 8127, root_path: /album/summer-2024,
             public_origin: "https://album.example.org", trusted_proxies: [127.0.0.1] }
data:      { dir: /var/lib/fotoalbum/summer-2024 }
admin:     { email: "<owner>", name: "Alex" }
users:     [ { email: "…", name: "Ute" }, … ]          # allowlist, re-read on change
auth:      { code_ttl_min: 10, code_attempts: 5, session_idle_days: 30,
             session_absolute_days: 365, ephemeral_idle_hours: 12 }
upload:    { max_photos: 400, max_file_mb: 60, chunk_mb: 2, default_location: remove }
photosync: { cmd: /usr/local/bin/photo-sync, config: /etc/fotoalbum/summer-2024.photo-sync.yaml,
             enabled: true }
mail:      { smtp_host: localhost, smtp_port: 25, from: "Fotoalbum <owner address>" }
images:    { thumb: 480, display: 1600, large: 2560, quality: 55 }
ui:        { default_lang: de, photos_per_new_page: 4 }
```

## 5. coding guidelines coverage and deviations

| Section | Coverage |
|---|---|
| §1 | Specs (this file and `spec-*.md`), plus `user.md`, `admin.md` and `test.md`. |
| §2 | One config per instance (it *is* the instance), with an annotated example. |
| §3 | SQLite. |
| §4 | Deviation, see 3.1. |
| §5 | Web on the server, own SVG logo, wiki page `Fotoalbum`. |
| §6 | Ollama/local LLM indirectly via PhotoSync. Later: re-translate edited texts via the text model. |
| §7 | OWASP, see spec-auth.md. |
| §8 | Private GitHub repo `joba-1/fotoalbum`, semver from 0.1.0. No pushes on weekdays 08–19. |
| §9 | pytest plus Playwright, see test.md. |
| §11 | systemd template unit plus `install.sh`. |
| §12 | wiki page, linked from project list. |
| §13 | See 3.2. |
| §14 | `session notes |

## 6. Decisions (review 2026-12-09)

| # | Decision |
|---|---|
| Q1 | Members upload (U1–U7). The admin CLI import stays for seeding. **Seed: the photo library `Photos/2024/04`** (52 scans with PhotoSync sidecars). |
| Q2 | German UI, English for browsers set to English. |
| Q3 | One album per instance; other groups get their own instance. |
| Q4 | URL `/album/summer-2024/` on 443. The same-origin trade-off is in spec-auth R5. |
| Q5 | The uploader decides per upload, with a per-photo override: keep (shown and downloadable) or remove (stripped before processing). **No preselection** (owner decision 2026-12-09): both options are equally easy to pick, and the upload starts only once one is chosen. The server rejects uploads without a choice (`location_required`). Note that *remove → keep* cannot be undone later, because the coordinates are gone. |
| Q6 | Chat is kept as photo comments. Authors can edit or delete their own messages, which are marked as such. |

## 7. Milestones

| Version | Content |
|---|---|
| 0.1 ✔ | Seed import, album/photo/full views, auth, downloads, text versions, arrangement with undo, feedback, access requests. |
| 0.2 ✔ | Uploads (resumable) with the PhotoSync pipeline and location choice. |
| 0.3 ✔ | Live shows, chat, photo comments. Deployment files (`install.sh`, units, Apache location). |
| 0.3.x–0.4.x ✔ | Go-live on the server and fixes from the owner's review: full view, dialogs, gmail aliases, presenter as device, album description, describe style, German translation. |
| 1.0.0 ✔ | First release (2026-12-09): version, author and repository link in the footer of the public `/album/` page. |
| 0.4 | Polish: admin web UI (trash, rollback, devices), auto re-translation of edited texts, E2E suite complete. |
