# Joba_Alben — images: import, derivatives, delivery

## 1. Bandwidth budget (the driving constraint)

The server sits behind the owner's home uplink. In a live show, **N watchers load the same
photo at the same moment**, so each change of photo costs N × the display size.

| Variant | Long edge | Target size (AVIF q≈55) | Used for |
|---|---|---|---|
| `thumb` | 480 px | 25–40 KB | Album pages, page strip. Shown at about 240 CSS px; the 2× DPR is covered by 480. |
| `display` | 1600 px | 150–300 KB | Photo view on phones and laptops |
| `large` | 2560 px | 350–600 KB | Full view on wide or high-DPR screens. Only loaded in full view. |
| original | as shot | 2–12 MB | Explicit download only |

Example: 10 watchers × 250 KB = 2.5 MB per photo change, which takes about 2 s at 10 Mbit/s.
Acceptable, given prefetch (below).

The browser picks the variant via `srcset`/`sizes`. Each variant also exists as **WebP**, served
to browsers without AVIF support via `<picture>`.

## 2. Seed import (admin CLI)

```
joba-alben --instance summer-2024 import /path/to/photos [--per-page 4]
```

Member uploads take the path described in [spec-upload.md](spec-upload.md). The seed import is
the admin's bulk path for photos that **already have Joba_Fotoarchiv sidecars**:

1. **Copy.** Each image is copied into `library/YYYY/MM/` together with its `.txt` sidecar.
   The SHA-256 is recorded, so re-running the import is idempotent. Location policy: `keep`,
   because the admin is the uploader. The uploader is the admin.
2. **Parse the sidecar** (spec-data §4) into text versions (`source=import`), people,
   location and date.
3. **Read technical EXIF** with exiftool: camera, lens, exposure, dimensions, file size.
4. **Generate derivatives** in a process pool. The EXIF orientation is applied, and
   **all** metadata is stripped from derivatives.
5. **Place the photos.** They are sorted by date taken and then by file name, and chunked into
   pages of `per_page`.

`joba-alben derive [--force]` regenerates derivatives after a change to sizes or quality.

## 3. Delivery

- **URLs** (relative to the instance root): `m/<sha>/<variant>.<fmt>` for images and `dl/<photo_id>` for downloads. The hash
  makes a URL immutable, and the variant names come from a fixed allowlist, so a path cannot
  be injected.
- **Auth.** The session is checked on every request (spec-auth R4).
- **Cache headers.** `Cache-Control: private, max-age=31536000, immutable`, plus an `ETag`.
  Revisits cost no bytes at all.
- **Download names.** Downloads are named `YYYY-MM-DD_<title-slug>.<ext>`, or
  `<original filename>` when there is no title, and sent with `Content-Disposition: attachment`.
  HEIC originals offer two buttons: "Original (HEIC)" and "JPEG".
- **Download limits.** At most 2 concurrent original downloads per user, so a "download all"
  does not starve a live show of uplink. A zip of an album is deferred to a later version.

## 4. Prefetch strategy (client)

- **Album view.** Load the thumbs of the visible spread first, then the next spread when idle.
- **Photo view.** Once the current photo has finished loading, prefetch `display` for next and
  prev, in that order.
- **Live watchers.** Same as the photo view, plus the presenter's client announces its
  `next` candidate in the state message, so watchers prefetch exactly that one. Prefetch uses
  `fetch()` with low priority and is skipped if `navigator.connection.saveData` is set.
- **Placeholder.** Each photo carries a tiny inline **dominant colour**, stored in the DB at
  import. It is shown until the image arrives, so layouts don't jump.
