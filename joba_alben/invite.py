"""Invitation mails for the members on the allowlist (docs/spec-auth.md §3b).

Who is on `users:` can log in, but nobody tells them. `joba-alben invite` mails every member
who has not been invited yet: link, how the code login works, a short guide. It also covers
accepted access requests (spec A6): whoever asked via the form and is now on the list gets the
same mail. Each invitation is recorded, so a second run does not mail anybody twice.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from .album import album_description
from .config import Config, User, mailbox_key
from .db import Database
from .mailer import Mailer


def portal_url(cfg: Config) -> str:
    return cfg["server"]["public_origin"].rstrip("/") + (cfg.portal_root or "") + "/"


def album_url(cfg: Config) -> str:
    return cfg["server"]["public_origin"].rstrip("/") + cfg.root_path + "/"


# Default invitation. Copy it with `joba-alben invite --show-template > <config dir>/<album>.invite.txt`
# and edit freely. Optional first line "Subject: ...". Placeholders (per member): {name} {email}
# {url} {portal_url} {title} {admin} {description_de} {description_en} {note}.
DEFAULT_TEMPLATE = """Subject: Einladung: {title}

Hallo {name},
{note}
{admin} lädt dich in das private Fotoalbum „{title}“ ein:

    {url}

Alle deine Alben findest du unter {portal_url}
{description_de}
So meldest du dich an: Link öffnen, diese E-Mail-Adresse ({email}) eingeben und den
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
Hello {name}, {admin} invites you to the private photo album "{title}": {url}
(all your albums: {portal_url})
{description_en}Log in with this email address ({email}) and the 6-digit code that is then mailed to
you - there is no password. You can browse, upload your own photos, arrange them, improve the
texts, present them live with a chat, and send feedback. Please do not share the album without
asking.
"""
PLACEHOLDERS = ("name", "email", "url", "portal_url", "title", "admin", "description_de", "description_en", "note")


def template_path(cfg: Config) -> Path | None:
    """<config dir>/<album>.invite.txt next to the album's config (None without a config file)."""
    return cfg.path.with_name(f"{cfg.instance}.invite.txt") if cfg.path else None


def load_template(cfg: Config) -> tuple[str, str]:
    """(template text, where it came from)."""
    p = template_path(cfg)
    if p and p.exists():
        return p.read_text(encoding="utf-8"), str(p)
    return DEFAULT_TEMPLATE, "built-in default"


def check_template(text: str) -> None:
    """Reject unknown placeholders early (typos would otherwise reach the members)."""
    used = set(re.findall(r"(?<!\{)\{([a-z_]+)\}(?!\})", text))
    unknown = used - set(PLACEHOLDERS)
    if unknown:
        raise SystemExit(f"unknown placeholder(s) in the invitation template: {', '.join('{'+u+'}' for u in sorted(unknown))}"
                         f" - allowed: {', '.join('{'+p+'}' for p in PLACEHOLDERS)}")


def invitation_text(cfg: Config, db: Database, user: User, note: str = "",
                    template: str | None = None) -> tuple[str, str]:
    """(subject, body) for one member, from the album's template or the default."""
    text = template if template is not None else load_template(cfg)[0]
    check_template(text)
    desc = album_description(db)
    values = {
        "name": user.name, "email": user.email, "url": album_url(cfg), "portal_url": portal_url(cfg),
        "title": cfg["instance"]["title"], "admin": cfg["admin"].get("name") or "Admin",
        "description_de": f"\n{desc['de']}\n" if desc.get("de") else "",
        "description_en": f"{desc['en']}\n" if desc.get("en") else "",
        "note": f"\n{note.strip()}\n" if note.strip() else "",
    }
    body = re.sub(r"(?<!\{)\{([a-z_]+)\}(?!\})", lambda m: values[m.group(1)], text)
    body = body.replace("{{", "{").replace("}}", "}")
    subject = f"Einladung: {values['title']}"
    first, _, rest = body.partition("\n")
    if first.lower().startswith("subject:"):
        subject, body = first.split(":", 1)[1].strip(), rest.lstrip("\n")
    return subject, body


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


def send_invitations(cfg: Config, db: Database, mailer: Mailer, users: list[User], author: str,
                     note: str = "") -> int:
    admin_mail = cfg["admin"].get("email") or None
    template = load_template(cfg)[0]
    n = 0
    for u in users:
        subject, body = invitation_text(cfg, db, u, note, template)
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
