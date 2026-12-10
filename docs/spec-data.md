# Joba_Alben — data model

One SQLite file per instance (WAL mode, `foreign_keys=ON`). Migrations are numbered and run at
startup. An instance holds exactly one album, so there is no album table: album properties
(title, context) come from the config, and the album revision lives in `meta`.

## 1. Tables

```
meta         (key PRIMARY KEY, value)              -- schema_version, album_rev
page         (id, position UNIQUE, created_at)    -- position dense 0..n-1
photo        (id, sha256 UNIQUE,                    -- status: new (no derivatives yet, hidden) | processing | ready
              rel_path, orig_name, ext, width, height, bytes,
              taken_at, taken_precision 'second'|'day'|'month'|'year'|NULL,
              exif_json, location_json, people_json, keywords_json,
              dominant_rgb, uploader, location_policy 'keep'|'remove',
              status 'ready'|'processing'|'failed', ai_model,
              page_id NULL, position, deleted_at NULL, deleted_by,
              created_at, sidecar_mtime)
text_version (id, photo_id NULL, page_id NULL, field 'title'|'description'|'page_title',
              lang 'de'|'en', body, author, source 'user'|'ai'|'import',
              created_at, parent_id)              -- current = max(id) per (target, field, lang)
arrange_log  (id, rev, author, ts, op_json, inverse_json)
upload       (id, owner, name, size, mtime, sha256, offset, location_policy, note,
              batch, state 'open'|'complete'|'aborted', created_at, updated_at, photo_id)
job          (id, kind 'derive'|'fotoarchiv'|'reprocess', payload_json,
              state 'queued'|'running'|'done'|'failed'|'resolved' (failed, then fixed by a manual run), tries,
              not_before, last_error, created_at, updated_at)
show         (id, presenter, started_at, ended_at)
chat_msg     (id, show_id NULL, author, photo_id NULL, body NULL, ts, edited_at, deleted_at)
feedback     (id, author, category, body, context_json, ts, handled_at)
login_code   (id, email, code_hash, expires_at, attempts_left, used_at, ip, ua)
session      (id, email, token_hash UNIQUE, remember, created_at, last_seen_at,
              expires_at, absolute_expires_at, ua, ip_last)
access_request (id, name, email, message, ip, ts, notified_at, granted_at, dismissed_at)
guest_link   (id, token_hash UNIQUE, created_by, label, created_at, expires_at, revoked_at,
              revoked_by, mailed_to)                -- spec-auth §3d
guest        (id, link_id, name, token_hash UNIQUE, csrf, created_at, last_seen_at, ended_at,
              ip, ua)                               -- chat_msg.author / live identity: 'guest:<id>'
place_guess  (photo_id PK, lat NULL, lon NULL, place, source, confidence, reason, model,
              created_at)                           -- `locate`: route only, spec-ui §9
```

Placement is stored directly on `photo` (`page_id`, `position`), because a photo appears on
exactly one page. A soft-deleted photo has `page_id = NULL` and is shown only in the admin
trash.

## 2. Text versions

- The current text is the newest version for each (photo or page, field, lang).
- A save sends `parent_id`. If that is stale, the server returns **409** with the current
  version.
- A restore inserts a new version with the old body (append-only history).
- **AI updates** from Joba_Fotoarchiv (`source=ai`) never displace a human version: if the newest
  version is `source=user`, the AI text is inserted *before* it in the history, with an older
  `created_at`, and does not become current.

## 3. Arrangement operations

| Op | Effect |
|---|---|
| `move {photo, to_page, to_index}` | Remove the photo from its page and insert it at the new place. Positions are renumbered densely. |
| `page.add {at_position}` | Insert an empty page. |
| `page.remove {page}` | Only allowed when the page is empty. |
| `page.move {page, to_position}` | Move a page. |
| `photo.delete {photo}` / `photo.restore {photo, page, index}` | Soft delete or restore (trash). |

Each op runs in one transaction:

1. apply the op,
2. `album_rev += 1`,
3. log the inverse op in `arrange_log`,
4. broadcast `album.changed`.

A client that misses a revision refetches the album, which is a few kilobytes of JSON.

**Undo** applies the logged inverse, and it is refused if the photos involved were moved by
someone else since. **Admin rollback to rev R** applies the inverses from the newest down to
R+1 as one logged batch.

Page titles are text versions with `page_id` set. They are not arrangement ops.

## 4. Seed import mapping (Joba_Fotoarchiv `.txt` sidecar)

| Sidecar section | Target |
|---|---|
| `## Title` / `## Description` | `text_version` lang `en`, source `import` |
| `## Titel` / `## Beschreibung` | `text_version` lang `de` (the trailing `Stichwörter:` line goes to `keywords_json`) |
| `## People` → `Known:` | `people_json` |
| `## Locations` | `location_json`, including the "vermutlich" (likely) flag |
| `## Technical Data` → `Date taken` | `taken_at` with precision. `2024:07` means precision month. |
| `## Tags` | `keywords_json` |
| `## Context` | Not stored per photo; it is the instance context. |

## 5. Retention

- Text versions, the arrangement log and chat are kept indefinitely. The *text* of deleted chat
  messages is erased.
- Login codes are deleted 24 h after they expire, and sessions 7 days after they expire.
- Aborted or stale upload parts are deleted after 7 days. Trash is kept until the admin empties
  it.

## 6. Rate limiting

Login-code limits are counted from `login_code` rows, so they survive restarts. All other
limits (chat, feedback, uploads, ops, show state) are in-memory sliding windows in the single
service process. A restart resets them, which is acceptable.
