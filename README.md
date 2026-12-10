# Joba_Alben

A private photo album for one group of people (a family, friends, a trip), shared over the web
and made for phones as well as wide screens.

- **Album view:** pages with captions like a printed album, shown as two-page spreads on wide
  screens, swipeable on phones. A photo view shows description and metadata; full view has
  zoom. Display images are small (AVIF/WebP), downloads deliver the original.
- **Together:**
  - Members arrange the photos across pages, with undo.
  - Titles and descriptions are versioned and edited in two languages (de/en).
  - Members upload single photos or whole folders, resumable, with duplicates detected and the
    uploader deciding whether GPS is kept.
- **Travel route:** an OpenStreetMap map with the photos' places in time order (tiles are
  fetched and cached by the server, so the browser talks to nobody else).
- **Live shows:** one member presents and the others follow on their own devices, with a chat
  whose messages stay as photo comments.
- **Access:** only invited email addresses. Login works with a one-time code by mail; after
  that, a device cookie (sliding 30 days) keeps the device logged in. No passwords.
- **Start page:** one login for all albums on the server. It shows each person their albums
  (private ones included) and lists public albums with a "request access" form for everyone
  else. Photos are visible only to invited members.

One instance serves one album. More albums run as more instances of the same code.

## Optional: AI descriptions with Joba_Fotoarchiv

Joba_Alben works on its own. Titles and descriptions are then written by the members.

It can additionally run an external photo pipeline that writes Markdown-like `.txt` sidecars next
to each photo, with title and description (en/de), people, place and context. The author's own
tool for this is [Joba_Fotoarchiv](https://github.com/joba-1/Joba_Fotoarchiv). Any tool that writes the same sidecar sections works
too; the format is described in [docs/spec-data.md](docs/spec-data.md) §4 and the call in
[docs/spec-upload.md](docs/spec-upload.md) §4. Enable it with `fotoarchiv.enabled: true` and
`fotoarchiv.cmd`.

Without such a tool:
- uploads become visible right away, without AI texts,
- the seed import (`joba-alben import <folder>`) takes the date from EXIF,
- everything else is unaffected.

## Quick start (development)

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e '.[dev]'   # add ,e2e for the browser tests
cp config.example.yaml dev.yaml       # set data.dir, admin.email, users, server.public_origin,
                                      # cookie_secure: false and mail.backend: log
.venv/bin/joba-alben --config dev.yaml import /path/to/photos
.venv/bin/joba-alben --config dev.yaml serve --mount   # http://127.0.0.1:8127/album/<instance>/
.venv/bin/python -m pytest -q
```

With `mail.backend: log`, login codes appear in the server log instead of being mailed.

## Production

Linux with systemd, Apache as TLS reverse proxy and a local SMTP relay. The installer installs
only the runtime dependencies (no test or development tools):

```bash
sudo ./install.sh <instance> <port>
```

The first run creates `/etc/joba-alben/<album>.yaml` from the example and stops; edit it and
run the installer again. `joba-alben --instance <album> invite` then mails the members their
invitation. Site-specific paths go into `/etc/joba-alben/install.env`. See [docs/admin.md](docs/admin.md).

## Documentation

| Document | Content |
|---|---|
| [docs/spec.md](docs/spec.md) | Requirements, architecture, decisions |
| [docs/spec-auth.md](docs/spec-auth.md) | Login, sessions and a threat model |
| [docs/spec-ui.md](docs/spec-ui.md), [spec-live.md](docs/spec-live.md), [spec-upload.md](docs/spec-upload.md), [spec-images.md](docs/spec-images.md), [spec-data.md](docs/spec-data.md) | Components |
| [docs/admin.md](docs/admin.md), [docs/user.md](docs/user.md), [docs/test.md](docs/test.md) | Operations, users, tests |

## License

Copyright (C) 2026 Joachim Banzhaf. Joba_Alben is free software under the
[GNU General Public License v3.0 or later](LICENSE): you may use, change and pass it on, and
whoever passes on a changed version must publish its source under the same license.

Bundled and used third-party code keeps its own license (all GPL-compatible):
Vendored front-end libraries: [SortableJS](https://github.com/SortableJS/Sortable) and
[PhotoSwipe](https://photoswipe.com) (MIT), [Leaflet](https://leafletjs.com) (BSD-2); licenses in
`joba_alben/static/vendor/`. Map data © OpenStreetMap contributors (ODbL).
