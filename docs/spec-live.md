# Joba_Alben — live shows (presenter / watcher) and push updates

## 1. Concepts

- **Show.** A live session started by a member, the **presenter**, on one album. Several shows
  may run at once, in different rooms or albums.
- **Watcher.** A member who joined a show. A watcher is in one of two states:
  - **following:** the view mirrors the presenter's.
  - **looking around:** the watcher browses freely. A sticky banner reads "Anna shows photo 34 ·
    ⟲ back to the show".
- **Chat.** Messages belong to a show and are tagged with the photo that the *presenter*
  showed when the message was sent. Afterwards they appear as comments on that photo.
- **Push updates** (arrangement, text edits, new photos) use the same WebSocket for everybody,
  in a show or not.

## 2. WebSocket

- **Connection.** One connection per tab: `wss://…/ws`. The handshake checks the session cookie,
  verifies that `Origin` equals `public_url` (otherwise 403), and requires a CSRF token as the
  first message.
- **Messages** are JSON frames `{t: <type>, …}` with a maximum size of 4 KB. The server checks
  them against a schema, and unknown types close the connection.
- **Keepalive.** A ping every 25 s, which keeps proxies from closing the connection.
- **Reconnect.** The client reconnects with exponential backoff (1 s up to 30 s). On reconnect
  it re-subscribes and receives the full current state, so no message replay is needed.

### Client → server

| `t` | Fields | Who |
|---|---|---|
| `sub` | `album` | everyone (receive album push updates) |
| `show.start` | `album` | member |
| `show.join` / `show.leave` | `show` | member |
| `show.state` | `show, view: album\|photo\|full, page, photo, next?, zoom?` | presenter only |
| `show.handover` | `show, to_user` | presenter |
| `show.end` | `show` | presenter, admin |
| `chat` | `show, text (≤ 1000 chars)` | participants |
| `chat.edit` / `chat.delete` | `id, text?` | author only (also outside shows, as photo comments) |

### Server → client

| `t` | Fields |
|---|---|
| `shows` | list of running shows (for the start page) |
| `show.state` | the presenter's view (see above) + `seq` |
| `show.members` | presenter, watchers (names only), who is following |
| `chat` | `id, show, user, text, photo, ts, edited_at?, deleted?` (also sent for edits and deletions) |
| `album.changed` | `album, rev, op` (arrangement op, see spec-data §3) |
| `text.changed` | `photo, field, version, user` |

The presenter's view updates are **throttled** to 4 per second and coalesced, so that
scrubbing through the page strip doesn't flood watchers or the uplink. Zoom and pan in full
view are sent as normalised coordinates, at most 4 per second, so watchers see the same detail.

## 3. Behaviour details

- **Joining.** The watcher's view jumps to the presenter's current state, and the chat shows
  the last 50 messages.
- **Watcher input.** Real input by a following watcher (tap, swipe, key) switches them to
  *looking around*; programmatic scrolling never does. Only ⟲ brings them back.
- **Presenter leaves.** If the presenter disconnects, the show waits 2 min and then offers the
  role to the watchers ("take over"). If nobody takes over within 10 min, the show ends.
- **Chat panel.**
  - Wide screens: a right sidebar.
  - Phones: a pull-up sheet with an unread badge.
  - New messages also appear as short-lived toasts over the photo, so the photo stays visible.
- **Presenter extras:** the number of watchers (those following) and how many browse on their
  own. There is deliberately **no** "bring everyone back": watchers decide themselves when to
  return with ⟲ (owner decision 2026-12-09).
- **Editing your own messages.** Authors can edit or delete their messages at any time, during the show and later as photo comments. Edited messages show "(edited)", and deleted ones "Message deleted", keeping the slot so the conversation still makes sense. The text of deleted messages is removed from the DB, not just hidden.
- **The presenter is a device, not a person.** Presenter and following state belong to the
  WebSocket connection, and the server sends each connection its id in `hello`. The same person
  can therefore present on the phone and watch on the TV or laptop, which is also how the owner
  tests a show alone. If the presenting device reconnects (network hiccup), it rejoins with
  `resume` and gets the role back as long as nobody has taken over.
- **One show per presenter.** Starting a new show ends that presenter's older, orphaned show,
  for example after a crash or when a browser was closed.
- **Leaving fullscreen.** In browser fullscreen, Esc is consumed by the browser. Leaving
  fullscreen therefore closes the full view, so that presenter and watchers return to the photo
  view in one step.
- **No dropped states.** The server never drops presenter states by time. The client coalesces
  them to about 4 per second, and a rate limit of 50 per 10 s caps abuse. Dropping states had
  left watchers one step behind after quick page turns, which the E2E test found.
- **Persistence.** Only chat messages and show start/end are stored, while the view state is
  kept in memory. A restart of the service ends running shows. Clients show "Show ended
  (server restart). Start again?"

## 4. Scaling

These are assumptions: a single process, fewer than 50 concurrent clients, and fewer than 5
shows. The hub is a dictionary of shows and their WebSockets in memory. If the app ever needs
several worker processes, the hub would move to MQTT or Redis pub/sub, which is the documented
upgrade path that §4 points to.
