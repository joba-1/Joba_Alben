# Joba_Alben — uploads and processing

## 1. Client side

**Ways to pick files:**

| Way | Notes |
|---|---|
| Drop zone | Covers the whole window in upload mode and accepts files and **folders** dragged from Dolphin, Explorer or Finder. Folders are walked recursively via `DataTransferItem.webkitGetAsEntry()`, which works in Chrome, Edge, Firefox and Safari. Non-image files are skipped and listed. |
| "Choose files" | `<input type=file multiple accept="image/*,.heic,.heif">`. On phones this opens the gallery picker. iOS may hand over JPEG instead of HEIC; that is acceptable. |
| "Choose folder" | `<input type=file webkitdirectory>`, on desktop only. |

**Upload dialog**, before the start:

- The number of files and their total size.
- How many of them are already in the album; these are skipped (§2.1).
- How many would exceed the limit.
- The **location choice**: "Keep location (shown to the group)" or "Remove location". Neither is
  preselected, and the upload starts only after the uploader has chosen.
- An optional note per upload, e.g. "Day 3, Camargue", which is passed to Joba_Fotoarchiv as
  context.

**Queue panel**, docked at the bottom and minimisable, so the member can keep browsing:

- Per file: progress bar, state, and the actions ⏸ / ▶ / ✕ / ↻.
- Global: pause all, continue all, abort all, retry failed.
- Up to 2 files transfer in parallel, in chunks of 2 MB. A failed chunk is retried
  automatically with backoff (1, 2, 4 … 60 s, at most 8 times), and after that the file is
  marked *failed*, which allows a manual ↻.
- `beforeunload` warns while uploads are running.
- **Resume after a reload.** File objects cannot survive a reload, so the member drops the same
  files again. The client finds them by (name, size, lastModified, SHA-256) and the server
  answers each with its stored offset.

SHA-256 is computed in the browser (WebCrypto) before the upload starts. This allows
dedupe before any bytes are sent, and an integrity check at the end.

## 2. Protocol (JSON API, CSRF token required)

| Request | Effect |
|---|---|
| `POST /api/uploads` `{name, size, mtime, sha256, location: keep\|remove, note, batch}` | `201 {id, offset}`, or `200 {duplicate: photo_id}`, or `409 limit_reached`, or `413 too_large` |
| `HEAD /api/uploads/{id}` | `Upload-Offset: n` |
| `PATCH /api/uploads/{id}` with header `Upload-Offset: n`, body ≤ chunk size | `204` with the new `Upload-Offset`. A wrong offset gives `409` with the correct offset. |
| `POST /api/uploads/{id}/complete` | The server checks size and SHA-256, validates and ingests (§3). Returns `{photo_id}`. |
| `DELETE /api/uploads/{id}` | Aborts the upload and deletes its partial file. |
| `GET /api/uploads?mine` | The member's open uploads, so the client can resume after a reload. |

Rules:
- An upload belongs to its creator; other users get 404.
- Partial files live in `data/incoming/<id>.part` and are deleted after 7 days without
  activity.
- **The photo count is reserved at create time**, counting photos plus open uploads, so
  parallel uploaders cannot overshoot `max_photos`.
- Rate limit: 600 chunk requests per minute per user. Total incoming storage is capped at
  5 GB.

### 2.1 Dedupe

If the SHA-256 is already known, the response is `duplicate`, and the client marks the file
"already in the album (page 7)" with a link. The same photo uploaded with different metadata,
e.g. a re-export, has a different hash and is accepted.

## 3. Ingest (server, after `complete`)

1. **Validate.** Pillow opens the image (plus pillow-heif) with `MAX_IMAGE_PIXELS` = 200 MP as
   decompression-bomb protection. Allowed formats: JPEG, HEIC/HEIF, PNG, WebP, AVIF, TIFF.
   Anything else gives `415`.
2. **Remove location if chosen.** Run `exiftool -gps:all= -xmp:location*= -overwrite_original`
   on the part file. This is a lossless metadata edit and happens **before** the file is
   stored or processed, so the coordinates never reach the library, Joba_Fotoarchiv or the
   geocoding cache.
3. **Store.** Move the file to `library/uploads/<YYYY>/<MM>/<safe-name>`. Uploads have their own
   subtree because Joba_Fotoarchiv always works through its whole target tree, and seeded photos
   (with curated texts) must never be reprocessed. The year and month come from
   EXIF, otherwise `undated/`. Safe names are ASCII-slugged and de-duplicated. The file mode is
   0640.
4. **Write a stub sidecar** `<file>.txt` with `## File` and `## Context`. The context is the
   instance context plus the upload note plus "Uploaded by Ute", so that Joba_Fotoarchiv describes
   the photo with the right background.
5. **Record and place.** Create the DB rows (photo with `uploader` and `location_policy`) and
   append the photo to the album: new pages at the end, `photos_per_new_page` per page.
   Push `album.changed` to everyone.
6. **Generate derivatives** (thumb, display, large; AVIF + WebP). The photo becomes visible as
   soon as the thumb exists, with the placeholder "✨ Description is being created…".
7. **Queue for Joba_Fotoarchiv.** One job per batch, coalesced: if a run is already queued, new
   photos join it.

## 4. Joba_Fotoarchiv run (worker)

```
joba-fotoarchiv --config /etc/joba-alben/<instance>.fotoarchiv.yaml \
           --geocode --detect-faces --describe-missing --translate
```

- The Joba_Fotoarchiv config is **generated per instance**:
  - target `image:` = `data/library/uploads` (uploads only),
  - the shared `faces.db`, `photon` and `ollama` settings copied from
    `/etc/joba-fotoarchiv/config.yaml`,
  - **no** `source:` copy phase.
  - `--embed` is not used: the library originals stay as uploaded, and the `.txt` file is the
    source.
- **Concurrency.** At most one run per instance (lock file). Runs are niced, and a run that
  happens to overlap with the nightly `joba-fotoarchiv.timer` simply waits for the Ollama gate.
- **Progress.** After the run, the worker re-reads every changed `.txt` (by mtime) and turns the
  parsed fields into **text versions authored "Joba_Fotoarchiv (AI)"**. A field the members have
  edited in the meantime is *not* overwritten: the AI text is then stored as an older version,
  so the human edit wins. Clients receive `text.changed`.
- **Failures** (Ollama down, timeout): the photo keeps its stub, and the job is retried with
  backoff, at most 3 times. After that the admin is notified, and `joba-alben reprocess` runs it
  manually.
- **Permissions.** The service user `joba-alben` needs read/write access to the shared faces DB
  and geocode cache, by ACL, the same way Joba_Fotoarchiv's own service user gets it. Unknown faces
  become `person_NNN` clusters in the shared DB. The owner can name them with
  `joba-fotoarchiv --label`, and the next `joba-alben reprocess` picks up the names.

- **Album style.** Every album writes its texts like a caption by one of the group: first names
  of known people, nobody's clothes or looks described (neither known people nor strangers),
  no remarks on the photo itself or on the occasion of the album, 2-3 sentences. The built-in
  text is `ALBUM_STYLE` in `config.py`; `fotoarchiv.describe_instructions` replaces it for one
  album. It goes into the generated config as `describe.extra_instructions`, ahead of the
  library-wide style, which is written for a neutral archive.
- **Imported photos** (`joba-alben import`) arrive with the archive's neutral texts. With
  `fotoarchiv.enabled` the import therefore runs `redescribe` right away: describe and translate
  again with the album style and context. Archive sidecars without a `## People` section get
  one from the shared faces DB (read-only, looked up by the archive path `YYYY/MM/<name>`), so
  the texts can use first names; no face detection runs and the faces DB is not changed.

## 5. Location afterwards (per-photo override, uploader or admin only)

- *keep → remove:* strip GPS from the library file, delete `## Locations` from the sidecar and
  the DB fields, and re-describe so the text no longer names the place. This is irreversible.
- *remove → keep:* not possible. The UI says "The location was removed at upload".
