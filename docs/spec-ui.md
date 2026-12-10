# Joba_Alben — user interface

Design goals: **obvious without explanation**, calm and photo-first, and works with a thumb on
a phone just as well as with a mouse on a wide screen.

## 1. Screens and URLs

| Screen | URL | Content |
|---|---|---|
| Login | `/login` | Email field → code field (6 boxes, `autocomplete="one-time-code"`), "stay logged in" checkbox |
| Album (start) | `./` and `./p/<n>` | Pages with photos and titles. A banner shows running **shows** ("Ute is presenting, watch"). |
| Photo | `./photo/<id>` | Single photo, title, description, metadata, comments, prev/next |
| Full | `./photo/<id>/full` | Fullscreen photo, zoom, swipe |
| Upload | Overlay on any page | Drop zone, dialog, queue panel (spec-upload §1) |
| Me | `/me` | Name, my devices (log out), language |
| Admin | `/admin` | Users and devices overview, arrangement log, rollback, feedback inbox |

All URLs are relative to the instance root `/album/<instance>/`.

A header bar on every screen holds: album title · **⬆ Upload** · **▶ Present / 👁 Watch** · **💬 Feedback** · menu.

Dragging files from the desktop onto *any* album screen opens the upload dialog directly.

## 2. Album view (the "album" look)

- **Layout.** Pages look like album pages: a light paper tone, generous margins and a subtle
  shadow. Dark mode uses a dark-grey page.
- **Photo arrangement.** Within a page, photos are laid out as a **justified grid**: rows fill
  the page width, and each photo keeps its aspect ratio. With one photo on a page it is shown
  large and centred. Each photo has its **title** underneath in a short caption style. An
  optional **page title** sits on top.
- **Wide screens** (≥ 1100 px landscape): a two-page **spread**, so page 1 alone is the cover,
  then 2|3, 4|5 and so on.
- **Phones:** one page per screen. Swipe left/right to turn the page (CSS scroll-snap, which
  stays native-smooth), and on very small screens the captions are reduced to one line.
- **Page strip** at the bottom: tiny page previews and a page number ("7 / 23"). It can be
  dragged for quick navigation and is collapsed by default on phones.
- Keyboard: ←/→ turn the page, Enter opens the focused photo.

## 3. Photo view

- On landscape screens the photo sits on the left with a panel on the right; on portrait
  screens the panel sits below the photo.
- The panel holds:
  - **title**
  - **description**
  - **✎ edit**
  - **🕘 versions**
  - **ⓘ technical data**, collapsed: date and time, camera, lens, f/, 1/x s, ISO, mm,
    resolution, file size, place (if allowed)
  - **⬇ download**
  - chat comments on this photo, from shows. Own comments can be edited or deleted, and a new comment can be added outside a show too.
  - **location**, when kept: the place name (with "likely" if uncertain) and an OpenStreetMap link. The link is generated only on click, so no third-party request happens on page load.
  - **people**: the names from face recognition, as small chips.
  - the uploader, and "✨ description being created…" while Joba_Fotoarchiv is working.
- **Navigation.** Swipe, ←/→ or the arrow buttons move to prev/next across pages. Esc and ↑
  go back to the album at the page of this photo.
- Tap or click on the photo opens **full view**.

## 4. Full view

- PhotoSwipe in fullscreen (Fullscreen API where available; iOS Safari gets a fallback that
  only maximises).
- Pinch, double-tap or wheel to zoom. Swipe for next/prev. Swipe down, tap or Esc closes it and
  returns to the photo view.
- Loads `large` only here.

## 5. Arrange mode

Drag gestures conflict with swipe gestures on phones, so arranging is a **separate, explicit
mode**. A "✥ Arrange" toggle in the album view switches it on. While it is on, the page gets a
dashed outline and a banner that says "Arrange mode — changes apply for everyone · Undo · Done".

- **Within a page:** press and hold (long-press on touch) and drag to reorder.
- **Across pages:**
  - Wide screens show the spread, and photos can be dragged from the left to the right page
    directly.
  - Dropping a photo onto a page in the **page strip** moves it to the end of that page. The
    strip stays visible in arrange mode.
  - Holding a dragged photo at the screen edge for 600 ms turns the page.
- **Fallback that always works**, accessible and with no fine motor skills needed: the photo
  menu (⋯) offers "Move to page …", "One position earlier/later" and "To new page after this
  one".
- **Pages:** "+ empty page" between pages, delete an empty page, edit the page title.
- **Feedback:** each change saves immediately (optimistic UI), shows a toast "Moved to page 5 ·
  Undo", and appears live on all other open clients. If another user changes the same page at
  the same time, the view briefly highlights the photo that moved.

## 6. Editing text

- The edit field is in place, plain text with line breaks. Save or cancel.
- **Versions** shows a list of who changed it and when. Tapping a version shows it with a
  word-level diff against the current one, and "Restore" makes it the current one again.
- **Conflicts:** "Bea changed this text meanwhile", with both texts shown side by side. The
  user can take theirs, take the other, or merge by hand.

## 7. Feedback

💬 is always in the header. It opens a small sheet with a text field and a category (idea ·
problem · question · other). The **context** is attached automatically and shown openly: album,
page or photo, and device and browser. The text is stored and mailed to the admin. A
confirmation says "Thanks, <admin> gets this by email" (the admin name comes from the config).

## 8. Visual and accessibility

- System font stack with no webfont, to save bytes. Photo-first, minimal chrome: the chrome
  fades out after 3 s of inactivity in the photo and full views.
- Light and dark themes follow `prefers-color-scheme`.
- Hit targets are at least 44 px. Everything is reachable by keyboard, `alt` is the photo
  title, and `prefers-reduced-motion` disables page-turn animations.
- Safe-area insets are respected (notches), and landscape mode on phones is supported.
- Every screen gets a logo/favicon `logo.svg`, a unique project icon: an open album with a
  photo corner.
- For "Add to Home Screen" (Safari on iOS/iPadOS) every screen also links `apple-touch-icon.png`:
  the logo at 180×180 px on an opaque `#3d405b` square (iOS shows transparency as black and
  rounds the corners itself), rendered from `logo.svg` with `rsvg-convert`.
