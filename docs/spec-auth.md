# Joba_Alben — authentication and security

## 1. Model

- The **allowlist** is the `users:` entries in `config.yaml` (email and display name). Only
  these emails can log in. When an entry is removed, every session of that email is revoked on
  its next request, because the allowlist is checked on every request, not only at login.
- There are no passwords. Proof of identity is **control of the mailbox**, once per device.
- The **admin** is the `admin.email` entry and logs in the same way.

## 2. Login flow

1. **Request a code.** The user enters an email. The response is always the same ("If this
   address is invited, a code is on its way"), whether the address is listed or not.
2. **Send the code.** For a listed address the server creates a **6-digit code**, stores only
   its hash with `expires = now + 10 min`, `attempts_left = 5`, `used = false`, and mails it.
   The mail includes the code, the device or browser name and the time, and says: *"If you did
   not just try to log in, ignore this mail."* (An explicit "never pass this code on" was removed
   at the owner's request as patronising: that is self-evident.)
3. **Enter the code.** The user types the code into the same browser tab. The code is compared
   in constant time. Five failures kill the code, and a new code invalidates the old one.
4. **Choose remember.** There is a checkbox **"Stay logged in on this device"**, pre-ticked,
   with the hint *"Untick on a shared or borrowed device."*
5. **Create the session.** On success the server creates a device session and sets the cookie.

**Why a code and not a magic link.** Mail security scanners (Outlook Safe Links, corporate
gateways) open links before the user does, which would consume a one-time link. A link also
logs in whatever device *opened the mail*, which is often the phone, not the TV or laptop the
user wanted. A code is typed where it is needed. An optional link that pre-fills the code,
without logging in by itself, can be added later.

## 3. Device sessions

| Property | Value |
|---|---|
| Token | 32 random bytes (`secrets.token_urlsafe`). The DB stores **SHA-256(token)** only, so a stolen DB backup grants no access. |
| Cookie | `fa_<instance>`; `HttpOnly; Secure; SameSite=Lax; Path=/album/<instance>/`. A per-instance name and path keep instances apart and keep the cookie away from the other apps on the host. |
| Remembered device | `Max-Age` 30 days. **Sliding:** each use extends both the cookie and the server-side expiry, at most once per hour, to limit writes. |
| Not remembered | A session cookie with no `Max-Age`, so it is gone when the browser closes. Server-side it also expires after **12 h idle**. |
| Absolute cap | 365 days, after which a new code is needed even with daily use. This keeps a token that was stolen silently from living forever. It can be configured off. |
| Device list | Each user sees "Firefox on Android, last used 2 h ago, Munich (approx.)" and can log any device out. The admin can log out every device of a user. |
| New-device mail | After each new login, the user gets a mail: "New login on *Safari/iPhone*. Not you? Tell the admin." |
| Logout | Deletes the server row and clears the cookie, and also sends `Clear-Site-Data: "cache"`. |

## 3a. Access requests (public albums only)

- **Form:** name, email, message (each at most 1000 characters), plus two anti-bot measures:
  - a hidden honeypot field,
  - a signed timestamp (HMAC with the instance secret). It rejects forms submitted in under
    3 s, or more than 2 h after they were served.
- **Handling:**
  - The request is stored in `access_request`, and the admin gets a mail with a ready-to-paste
    YAML line `- { email: …, name: … }`.
  - The requester sees "Thanks, the admin will get back to you". Nothing is mailed to the
    requester at this point: the address is unverified, and sending would turn the form into a
    mail cannon.
- **Approval** is done by the admin adding the email to the config (A6). The address gets
  verified later, by the normal code login.
- **Refusal:** `joba-alben requests --decline <id>` closes the request and mails the requester a
  short refusal (triggered by the admin, one mail per request, so no mail cannon);
  `--dismiss <id>` closes it silently (spam, duplicates). Open = neither granted nor dismissed;
  `joba-alben todo` lists open requests with these reactions.
- **Rate limits:** 3 per IP per hour, 20 per instance per day. Above that, the form says "try
  again later".
- **Private instances** return 404 for the form.

## 3b. Invitations

- Being on the allowlist does not tell a person anything. `joba-alben invite` mails each member
  who has not been invited yet; the admin runs it after adding people.
- **Content:** the album link, how the code login works (no password, untick "stay logged in" on
  shared devices), a short guide and the house rule (do not share without asking), in German
  with an English summary. `Reply-To` is the admin.
- **Own wording:** the default text can be replaced per album by `<album>.invite.txt` next to the
  config, and `--note` adds a personal paragraph for one run.
- **Bookkeeping:** table `invitation` (email, first/last sent, count). A second run mails nobody
  twice; `--resend` and `--to` are explicit.
- **Access requests:** an invitation to a former requester marks the request as granted (spec A6).
- **Safety:** only addresses on the allowlist can be invited, and the mail contains no code or
  token. Logging in still needs the code mail, so a forwarded invitation alone grants nothing.

## 3c. One login for all albums

- **Shared state:** login codes and device sessions live in one database per server
  (`/var/lib/joba-alben/shared.sqlite3`); emails are stored as mailbox keys (lower case,
  gmail/googlemail folded). The cookie `ja_session` has `Path=/album/`, so it reaches the start
  page and every album.
- **Where you can log in:** on the start page (any address on any album's list) or in an album
  (its own list). Either way the session is valid everywhere.
- **Access stays per album:** every request checks the album's own allowlist. A logged-in person
  who is not on the list gets "not invited to this album" (403). Removing someone from one album
  closes only that album; it no longer logs them out.
- **Trade-off:** a stolen device cookie opens all albums of that person, not just one. The
  device list (start page → my devices), revoking, the new-device mail and the absolute cap
  remain the controls.
- **Admin CLI:** `devices` and `revoke` work on the shared database, i.e. for all albums.

## 3d. Guest links

- **Who:** any member (not a guest) creates a link on "Ich" → "Gast-Links": optionally with a
  label only they see, and optionally mailed from the album to up to 10 addresses with a
  personal line (reply-to: the issuer). The link is shown **once**; the database keeps only its
  SHA-256 hash, like sessions.
- **Validity:** `guests.link_hours` (24) from creation. The link ends early when the issuer or the
  admin revokes it (in the UI or `joba-alben guests --revoke`), when the issuer is removed from
  `users:`, or when `guests.enabled` is switched off.
- **Joining:** `/album/<album>/g/<token>` asks for a name; each device joins on its own. The name
  must be unique in the album, case-insensitively, against the members' names and the names of
  guests whose link is still valid (2–40 characters, no `@`). At most `guests.max_per_link` (50)
  devices per link; 30 join attempts per IP and hour.
- **Guest login:** cookie `ja_guest`, `Path=/album/<album>/` (this album only), `HttpOnly`,
  `SameSite=Lax`, expiring with the link; the database stores only the token's hash. The guest
  rows live in the album's own database, never in the shared login database. A member login on
  the same device wins over a guest login. Logging out ends that guest device; the name is free
  again.
- **Rights:** read the album, photos, derivatives, comments and text history; chat and comment;
  start, follow and hand over shows. Everything else answers 403: texts, arrangement, undo,
  uploads, location removal, **original downloads**, feedback, guest links. The server checks
  this per endpoint (deny by default: `need()` refuses guests unless the route allows them); the
  UI merely hides what a guest cannot use.
- **Ending:** revoking, expiry or logout disconnects open WebSockets at once (revocation in the
  app) or within 30 s (expiry, revocation by the CLI), and a show presented by that guest ends
  immediately. The guest's next page load explains that the access has ended.
- **Identity in data:** chat rows and live connections use `guest:<id>`; the name is shown with
  "(Gast)". Guest rows are kept after expiry so that old comments keep their author's name.
- **Rate limits for guests** (on top of the per-person ones in §4): 300 chat messages per hour
  per guest, 120 per minute per link, 6 show starts per 10 minutes per guest; guest-link mails
  `guests.mails_per_day` (30) per member, 30 links per member and day.

## 4. Rate limits (anti-abuse, protects the Gmail relay)

| Scope | Limit |
|---|---|
| Code requests per email | 3 per 15 min, 10 per day |
| Code requests per IP | 10 per hour |
| Code attempts per IP | 30 per hour |
| Global code mails | 100 per day. Above that the admin is alerted, because Gmail's sending quota and account reputation are at stake. |
| Feedback / chat / upload | Feedback 10 per hour per user. Chat 20 messages per 10 s per user. Upload chunks 600 per minute per user. |

## 5. Loopholes and residual risks, assuming email owners are trusted

| # | Loophole | Severity | Mitigation |
|---|---|---|---|
| R1 | **The mailbox is the key.** Anyone who can read an invited mailbox can log in: a hacked account, a shared family mailbox, an auto-forward rule, a partner with the phone PIN. Your security equals the weakest invited mailbox. | Inherent | New-device mail (the real owner notices a stranger's login). Device list. Admin revoke. Accept the risk. |
| R2 | **Code phishing.** An attacker requests a code for a trusted user and asks them "please read me the code" (fake support, chat). Trusted people are exactly who fall for this. | Medium | The code is only useful together with the request on the attacker's device and only for 10 minutes; the new-device mail follows. The code is useless after 10 min. The new-device mail follows. |
| R3 | **Cookie theft.** An unlocked or stolen phone, info-stealer malware, or a forgotten untick on a shared PC. Because the cookie slides, a stolen cookie that is *used* stays valid. | Medium | Absolute cap of 365 days. Device list with revoke. "Last used/place" lets users spot strangers. Optional (Q): show *all* active devices to the admin. |
| R4 | **Image URLs as a side door.** Images served as static files without an auth check would be readable by anyone who gets a URL from a forwarded link, browser history or a proxy log. | High if wrong | **Every** image and download request is checked by the app. Responses are `Cache-Control: private`. URLs contain a content hash, not a guessable ID. |
| R5 | **Same origin as the other apps** (decision Q4: a path on the site's main HTTPS host). Every other web app on that host shares the origin. An XSS hole in *any* of them can use the album with the visitor's cookie: script on the same origin can `fetch()` album pages and read the responses. The cookie `Path` does not protect against this. | Medium (accepted) | CSRF token plus a strict `Origin` check stop cross-*site* attacks, but not same-origin script. That residual risk is accepted with Q4. It only matters for visitors who use the other apps too, which mostly means the admin. If it ever matters, move the album to its own port or subdomain; only the config and the vHost change. |
| R6 | **Bypassing the proxy.** If the backend port were reachable from the LAN or the internet, the app's TLS assumptions would be bypassed. | High if wrong | Bind to `127.0.0.1:8127`. Trust `X-Forwarded-*` only from `trusted_proxies`. |
| R7 | **An SSO / auth proxy in front by accident.** A blanket single-sign-on rule on the vHost would lock out the guests, and removing it in a hurry would weaken other paths. | Ops | An explicit, commented exemption for `/album/` in the site's auth config, documented in the operations notes. |
| R8 | **Mail bombing and quota burn.** Anyone can trigger code mails to an invited address, annoying that person and burning the sending quota of your mail account. | Low | The rate limits in §4. Identical responses also prevent finding out *which* addresses are invited. |
| R9 | **Trusted users can still pass content on.** Downloads are originals with EXIF incl. **GPS** (home location!). Screenshots can't be prevented. | Accept | Q5: optional GPS strip on download, per album. Stating the house rule in the UI ("private album, please don't share") is the realistic control. |
| R10 | **Vandalism or mistakes in a shared arrangement.** A compromised account or a slip of the finger can reorder or delete text for everyone. | Low | Full arrangement log, undo, text versions, and admin rollback. Nothing is destructive. |
| R11 | **Stored XSS** via descriptions, chat or page titles. | High if wrong | Plain text only, Jinja autoescape, `textContent` in JS, and a strict CSP: `default-src 'self'; img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'`. |
| R13 | **The start page reveals the titles of public albums** and that an album exists. | Accepted | Titles and blurbs only; no photos, member names or counts. Private albums are not listed. |
| R14 | **Spam through the request form.** | Low | Honeypot, signed timing token, rate limits. Mail goes only to the admin. |
| R15 | **A guest link is a bearer secret.** Whoever has it can join for its remaining lifetime, also people the issuer did not mean. | Medium (accepted) | 24 h lifetime; each device must give a unique name, which shows up in the issuer's list and in the chat; the issuer and the admin can revoke at once; guests change nothing and get no originals; per-link device cap. |
| R12 | **Email address forms.** Case and plus-addressing (`Anna@` vs `anna+x@`) could slip past the allowlist or create duplicate identities. | Low | Lower-case comparison. `@gmail.com` and `@googlemail.com` count as the same mailbox (owner decision 2026-12-09), silently, in both directions. Sessions, ownership and rate limits always use the address as written in the config. Nothing else is normalised: plus tags and dots must match an entry exactly. |

**Bottom line:** with trusted owners the design is sound. The real exposure is R1 to R3: the
mailbox and the device are the keys. The cheap, effective controls are the new-device mail and
the device list with revoke. R4, R5, R6 and R11 are implementation traps that must be right
on day one, and the tests cover them explicitly (test.md).

## 6. OWASP Top 10 mapping (short)

| Item | Control |
|---|---|
| A01 Access control | Auth on every route including media and WebSocket. Edit rights for all members; rollback for the admin only. |
| A02 Crypto | Only hashes of tokens and codes are stored. TLS is enforced at the front door. HSTS. |
| A03 Injection | Parameterised SQL only. Templates escape everything. |
| A04 Insecure design | Rate limits, no enumeration, and short-lived single-use codes. |
| A05 Misconfiguration | Loopback bind, CSP, `X-Content-Type-Options`, `Referrer-Policy: same-origin`, `noindex`. |
| A07 Identification failures | §2–§4. |
| A08 Integrity | Vendored JS with pinned versions; SRI is not needed for files served from self. |
| A09 Logging | Logins, failures, revokes and admin actions go to syslog, without codes or tokens. |

## 7. Apache location sketch

Generated by `install.sh` from `deploy/apache-location.conf.in`, e.g. `joba-alben-summer-2024.conf`:

```apache
# Joba_Alben instance "summer-2024". Must NOT be behind an SSO / auth proxy: the app
# authenticates its guests itself (email code + device cookie), see docs/spec-auth.md.
RedirectMatch permanent ^/album/summer-2024$ /album/summer-2024/
ProxyPass        /album/summer-2024/ http://127.0.0.1:8127/ upgrade=websocket
ProxyPassReverse /album/summer-2024/ http://127.0.0.1:8127/
<Location /album/summer-2024/>
    RequestHeader set X-Forwarded-Proto expr=%{REQUEST_SCHEME}
    Header always set X-Robots-Tag "noindex, nofollow"
    LimitRequestBody 4194304          # chunk size cap (uploads are chunked)
</Location>
```

Before this goes live, check how your site attaches its single-sign-on (if any): by default
for the whole vHost, or per Location.
