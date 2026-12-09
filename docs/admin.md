# Joba_Alben — admin guide

One **instance** = one album = one group. The examples use an instance called `summer-2024`.

| What | Where |
|---|---|
| Code and venv (shared by all instances) | `/usr/local/lib/joba-alben` |
| Instance config | `/etc/joba-alben/<instance>.yaml` (mode 640, group `joba-alben`) |
| Generated Joba_Fotoarchiv config | `/etc/joba-alben/<instance>.fotoarchiv.yaml` |
| Data | `/var/lib/joba-alben/<instance>/`: `joba-alben.sqlite3`, `library/` (originals + `.txt` sidecars), `derived/` (regenerable), `incoming/` (partial uploads) |
| Service | `joba-alben@<instance>.service`, user `joba-alben`, listening on `127.0.0.1:<port>` |
| Public URL | `https://<your-domain>/album/<instance>/` |
| Apache | `joba-alben-<album>.conf` per album and `joba-alben-portal.conf` in `APACHE_CONF_DIR` (or `/etc/joba-alben/apache/` to include yourself) |
| Start page | `joba-alben-portal.service`, config `/etc/joba-alben/portal.yaml`, serves `/album/` and `/album/_/…`; shared logins in `/var/lib/joba-alben/shared.sqlite3` |
| Site settings | `/etc/joba-alben/install.env` (optional): `APACHE_CONF_DIR`, `BACKUP_DIR`, `FOTOARCHIV_CONFIG`, `FOTOARCHIV_STATE` |
| Logs | `journalctl -u joba-alben@<instance>` |

## The start page (once per server)

`sudo ./install.sh portal 8128` creates `/etc/joba-alben/portal.yaml` from `portal.example.yaml`
and stops; set `public_origin`, `admin` and `mail.from`, run it again, then reload Apache. It
serves `/album/` (my albums, public albums, login) and `/album/_/…` (login, my devices). Albums
must not be called `portal` or `_`.

## A new album (also the first one)

All configs live in `/etc/joba-alben/`, one `<album>.yaml` per album; nothing site-specific is
kept in the git checkout.

1. **Create the config:** `sudo ./install.sh <album> <port>`, with a port no other service uses.
   The first run installs the code, creates `/etc/joba-alben/<album>.yaml` from the example and
   **stops**.
2. **Edit** `/etc/joba-alben/<album>.yaml` (as root):
   - `title`, `blurb`, `visibility: public|private`,
   - `public_origin`,
   - `admin` (email and name),
   - `users:` (the allowlist),
   - `mail.from`,
   - optionally `context`, `fotoarchiv.enabled` and `fotoarchiv.describe_instructions` (empty: the built-in
     album style - personal captions, first names only, nobody's looks described).
3. **Install for real:** run `sudo ./install.sh <album> <port>` again. It sets up the service,
   data directory, backup timer and Apache include. The start page picks the album up by itself.
4. **Apache:** if your web server puts a single-sign-on / auth proxy in front of sites, make sure
   it does **not** cover `/album/` (spec-auth R7). Then run
   `sudo apachectl configtest && sudo systemctl reload apache2`.
5. **Photos (optional):**
   `sudo -u joba-alben /usr/local/lib/joba-alben/.venv/bin/joba-alben --instance <album> import /path/to/photos`.
   The `joba-alben` user needs read access to the source; copy the photos to a readable place
   first if needed. Members can also simply upload.
6. **Album description:** log in and write it on the title page (✎).
7. **Invite:** `joba-alben --instance <album> invite --preview <your address>` sends you a sample;
   `invite` then mails everyone on `users:` (see below).

What `install.sh` does on each run (idempotent):

1. creates the user `joba-alben` (groups `video`, `render`, needed for Joba_Fotoarchiv's GPU face detection),
2. installs the code and the uv venv (runtime dependencies only),
3. sets the SELinux `bin_t` labels,
4. creates the config from the example if it is missing (and stops),
5. generates the Joba_Fotoarchiv config,
6. copies the insightface models from Joba_Fotoarchiv's service home (`FOTOARCHIV_STATE`),
7. grants ACLs on Joba_Fotoarchiv's faces DB and geocode directory and writes them into a `ReadWritePaths` drop-in,
8. installs the systemd units,
9. writes the Apache include file.

**Apache is not reloaded automatically**, because a reload may disturb other sites on the same server.

## Daily tasks

| Task | How |
|---|---|
| Add a member | Add `- { email: …, name: … }` under `users:`. It takes effect immediately, with no restart. Then `invite`. |
| Invite | `joba-alben --instance X invite` mails everyone on `users:` who has not had an invitation: link, how the code login works, a short guide. Options: `--dry-run` (show, send nothing), `--preview <address>` (one sample to you, nothing recorded), `--to <email> …` (only these), `--resend` (again). |
| Invitation text | `joba-alben --instance X invite --show-template > /etc/joba-alben/X.invite.txt`, then edit it: own wording, optional first line `Subject: …`, placeholders `{name}` `{email}` `{url}` `{portal_url}` `{title}` `{admin}` `{description_de}` `{description_en}` `{note}`. Unknown placeholders are rejected before anything is sent. A personal paragraph for one run: `invite --note "…"`. |
| Access request | Arrives by mail with a ready-to-paste YAML line. Paste it, then `invite`; the request counts as answered. |
| Uninvite | Remove the entry. That person's devices are logged out on their next request. |
| Devices | `joba-alben --instance X devices [email]`, `joba-alben --instance X revoke <email or id>` |
| Feedback | Arrives by mail. `joba-alben --instance X feedback` lists feedback and access requests. |
| Arrangement history | `joba-alben --instance X rollback --list`, then `rollback --to-rev N` |
| Name new faces | `joba-fotoarchiv --label` (the shared faces DB), then `joba-alben --instance X reprocess` |
| Retry failed AI processing | `joba-alben --instance X reprocess` |
| Restore a removed photo | Members remove photos with 🗑 in the photo view (their own; the admin any). Open ✥ Anordnen as admin: the trash below the pages has "↩ Wiederherstellen". |
| Travel route map | On by default. `map.enabled: false` switches it off. Tiles are cached in `<data dir>/cache/tiles` (deletable at any time); `map.tile_url` selects another tile server, `map.attribution` its credit line. |
| Regenerate images | After changing `images:` in the config: `joba-alben --instance X derive --force` |
| Import from the photo archive | `joba-alben --instance X import <folder>` copies photos and sidecars, then (with `fotoarchiv.enabled`) rewrites all texts in the album style; names come from the shared faces DB when the archive sidecars have none. `--keep-texts` skips that. |
| New AI texts for imported photos | `joba-alben --instance X redescribe [--photos 1,2] [--translate-only]` |

Run the CLI as the service user:
`sudo -u joba-alben /usr/local/lib/joba-alben/.venv/bin/joba-alben --instance X …`

## Updating

`git pull && sudo ./install.sh <instance> <port>` restarts the instance. Database migrations run at
startup. Running shows end with the restart, and clients reconnect by themselves.

## Backup and restore

- **Daily backup:** `joba-alben-backup@<instance>.timer` (03:41) runs `deploy/backup.sh` to
  `$BACKUP_DIR/<instance>/` (default `/var/backups/joba-alben`). It writes a gzip'd `sqlite3 .backup` (30 days
  kept), rsyncs `library/`, and copies the config.
- **Restore:**
  1. Run `install.sh` (installs code, user and units).
  2. Run `gunzip -c …/db/joba-alben-<date>.sqlite3.gz > /var/lib/joba-alben/<inst>/joba-alben.sqlite3`.
  3. Run `rsync -a …/library/ /var/lib/joba-alben/<inst>/library/`.
  4. Copy the config back.
  5. Run `chown -R joba-alben: /var/lib/joba-alben/<inst>`.
  6. Run `joba-alben --instance <inst> derive`.
  7. Start the service.
- **Restore test:** monthly, restore into a scratch data dir with `data.dir` overridden, then
  run `joba-alben … users` and `derive` on it.
- **Secrets:** none in the config. The session-signing secret lives in the DB (`meta.secret`) and
  is therefore part of the backup. Mail goes through the local relay without credentials.

## Troubleshooting

| Symptom | Check |
|---|---|
| No code mail | The local mail relay (`journalctl -u postfix`). Rate limits: at most 3 codes per address per 15 min, 100 per day in total. |
| "Connection lost" dot in the header | WebSocket proxying: `upgrade=websocket` in the location file (Apache ≥ 2.4.47). |
| Uploads stop at about 4 MB | `LimitRequestBody` in the location file must be ≥ the chunk size (1 MB default). |
| Photos stay at "description being created" | `journalctl -u joba-alben@X \| grep joba-fotoarchiv`. Check that the LLM (Ollama) and the geocoder are up, then run `joba-alben … reprocess`. |
| Album shows old layout | Clients reload on reconnect; a hard reload fixes a stale browser cache. |
