# Fotoalbum — admin guide (skeleton, filled during implementation)

## Installation (the server)
- `sudo ./install.sh`: sets up the uv venv in `/usr/local/lib/fotoalbum`, the `fotoalbum`
  user, `/etc/fotoalbum/config.yaml` from the example, `/var/lib/fotoalbum`, the systemd unit,
  and the SELinux `bin_t` labels.
- Apache vHost on 8443 (see spec-auth §7), the TLS certificate, and a router forward of 8443.
  The vHost is **not** behind the SSO proxy.

## Daily tasks
- Invite someone: add `{email, name}` under `users:` in the config. It is picked up
  automatically.
- Uninvite: remove the entry, which revokes that person's devices immediately.
- `fotoalbum import <folder> --album "Name"`
- `fotoalbum devices [email]` / `fotoalbum revoke <email|device-id>`
- `fotoalbum rollback <album> --to-rev N` (also available in the web admin)
- Feedback inbox: `/admin` and the mail notification.

## Backup and restore
- A daily timer runs `sqlite3 .backup` and rsyncs `originals/` to the NAS (NFS).
- A monthly restore test runs as a timer. The restore procedure follows the coding guidelines §13
  checklist.

## Troubleshooting
- No code mail arrives: check the local mail relay on the server (`journalctl -u postfix`) and the rate
  limits (`fotoalbum ratelimits`).
- Live view stuck: check the WebSocket proxying (`ProxyPass /ws ws://…`) and Apache's
  `mod_proxy_wstunnel`.
