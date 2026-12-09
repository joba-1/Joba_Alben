"""Invitation mails for the members on the allowlist (docs/spec-auth.md §3b).

Who is on `users:` can log in, but nobody tells them. `joba-alben invite` mails every member
who has not been invited yet: link, how the code login works, a short guide. It also covers
accepted access requests (spec A6): whoever asked via the form and is now on the list gets the
same mail. Each invitation is recorded, so a second run does not mail anybody twice.
"""

from __future__ import annotations

import time

from .album import album_description
from .config import Config, User, mailbox_key
from .db import Database
from .mailer import Mailer


def album_url(cfg: Config) -> str:
    return cfg["server"]["public_origin"].rstrip("/") + cfg.root_path + "/"


def invitation_text(cfg: Config, db: Database, user: User) -> tuple[str, str]:
    """(subject, body) of the invitation for one member, German first, English below."""
    title = cfg["instance"]["title"]
    admin = cfg["admin"].get("name") or "Admin"
    url = album_url(cfg)
    desc = album_description(db)
    de_desc = f"\n{desc['de']}\n" if desc.get("de") else ""
    en_desc = f"\n{desc['en']}\n" if desc.get("en") else ""
    body = f"""Hallo {user.name},

{admin} lädt dich in das private Fotoalbum „{title}“ ein:

    {url}
{de_desc}
So meldest du dich an: Link öffnen, diese E-Mail-Adresse ({user.email}) eingeben und den
6-stelligen Code eintippen, der dann per Mail kommt. Ein Passwort gibt es nicht. Auf deinen
eigenen Geräten bleibst du angemeldet; auf fremden Geräten den Haken „angemeldet bleiben“
bitte entfernen.

Was du im Album machen kannst:
  • blättern und wischen, ein Foto antippen für Beschreibung und Details, noch einmal für Vollbild
  • ⬆ eigene Fotos hochladen – einzeln oder ganze Ordner ins Fenster ziehen
  • ✥ Fotos anordnen und ✎ Titel und Beschreibungen verbessern (alles lässt sich rückgängig machen)
  • ▶ vorführen: die anderen tippen „Zuschauen“ und sehen mit, dazu gibt es einen Chat
  • 💬 Feedback schickt {admin} eine Nachricht

Das Album ist privat – bitte nicht ungefragt weitergeben.
Fragen? Einfach auf diese Mail antworten.

Viele Grüße
{admin}

---
Hello {user.name}, {admin} invites you to the private photo album "{title}": {url}
{en_desc}Log in with this email address ({user.email}) and the 6-digit code that is then mailed to
you - there is no password. You can browse, upload your own photos, arrange them, improve the
texts, present them live with a chat, and send feedback. Please do not share the album without
asking.
"""
    return f"Einladung: {title}", body


def targets(cfg: Config, db: Database, to: list[str] | None, resend: bool) -> list[User]:
    """Members to invite: the given ones or everyone not yet invited (never the admin)."""
    users = [u for u in cfg.users().values() if not u.is_admin]
    if to:
        wanted = {mailbox_key(e) for e in to}
        users = [u for u in users if mailbox_key(u.email) in wanted]
        unknown = wanted - {mailbox_key(u.email) for u in users}
        if unknown:
            raise SystemExit(f"not on the allowlist (users:): {', '.join(sorted(unknown))}")
    if not resend:
        done = {r["email"] for r in db.q("SELECT email FROM invitation")}
        users = [u for u in users if u.email not in done]
    return sorted(users, key=lambda u: u.name.lower())


def send_invitations(cfg: Config, db: Database, mailer: Mailer, users: list[User], author: str) -> int:
    admin_mail = cfg["admin"].get("email") or None
    n = 0
    for u in users:
        subject, body = invitation_text(cfg, db, u)
        mailer.send(u.email, subject, body, reply_to=admin_mail)
        now = time.time()
        with db.tx() as c:
            c.execute("INSERT INTO invitation(email, first_sent_at, last_sent_at, count, sent_by) VALUES (?,?,?,1,?)"
                      " ON CONFLICT(email) DO UPDATE SET last_sent_at=excluded.last_sent_at, count=count+1,"
                      " sent_by=excluded.sent_by", (u.email, now, now, author))
            # an accepted access request is answered by this mail (spec A6)
            for r in c.execute("SELECT id, email FROM access_request WHERE granted_at IS NULL").fetchall():
                if mailbox_key(r["email"]) == mailbox_key(u.email):
                    c.execute("UPDATE access_request SET granted_at=?, notified_at=? WHERE id=?", (now, now, r["id"]))
        n += 1
    return n
