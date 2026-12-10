"""What in an album needs the admin, and the command for each reaction (docs/admin.md: open items).

Used by `joba-alben instances` (counts per album), `joba-alben todo` (the full list) and the start
page (open access requests). Reads the album database read-only, so listing never migrates or
locks a database that a running service still owns.

Open items:
- access requests that are neither granted (answered by `invite`) nor dismissed/declined,
- members on `users:` who have not had an invitation,
- feedback not marked done,
- jobs that failed for good (no automatic retry left),
- photos waiting for an AI description although no Joba_Fotoarchiv run is queued.
"""

from __future__ import annotations

import json
import shlex
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime

from .config import Config, mailbox_key

CLI = "joba-alben"   # /usr/local/bin/joba-alben runs the CLI as the service user (deploy/joba-alben-cli.sh)


@dataclass
class Item:
    kind: str                       # request | invite | feedback | job | processing
    title: str
    detail: str = ""
    actions: list[tuple[str, str]] = field(default_factory=list)   # (reaction, command)
    n: int = 1                      # how many things this item stands for (members, jobs, photos)


def connect_ro(cfg: Config) -> sqlite3.Connection | None:
    if not cfg.db_path.exists():
        return None
    con = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _has_column(con: sqlite3.Connection, table: str, col: str) -> bool:
    return any(r[1] == col for r in con.execute(f"PRAGMA table_info({table})"))


def open_requests(con: sqlite3.Connection) -> list[sqlite3.Row]:
    # dismissed_at came with schema v6; an album whose service has not restarted yet lacks it
    extra = " AND dismissed_at IS NULL" if _has_column(con, "access_request", "dismissed_at") else ""
    return con.execute("SELECT * FROM access_request WHERE granted_at IS NULL" + extra + " ORDER BY id").fetchall()


def last_logins(cfg: Config) -> dict[str, float]:
    """Last use of any device per mailbox key, from the shared login database (read-only)."""
    p = cfg.shared_db_path
    if not p.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        try:
            return {r[0]: r[1] for r in con.execute("SELECT email, max(last_seen_at) FROM session GROUP BY email")}
        finally:
            con.close()
    except sqlite3.Error:
        return {}


def yaml_user_line(email: str, name: str) -> str:
    """`- {email: …, name: …}` ready to paste under users: (JSON strings are valid YAML)."""
    return "- {email: " + json.dumps(email, ensure_ascii=False) + ", name: " + json.dumps(name, ensure_ascii=False) + "}"


def when(ts: float | str) -> str:
    if isinstance(ts, str):           # feedback.ts is ISO text in UTC
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return ts[:16]
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _short(text: str, n: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def items(cfg: Config, con: sqlite3.Connection | None) -> list[Item]:
    inst = f"{CLI} --instance {cfg.instance}"
    edit = f"sudoedit {cfg.path}" if cfg.path else "edit the album config"
    out: list[Item] = []
    invited = {mailbox_key(r[0]) for r in con.execute("SELECT email FROM invitation")} if con else set()

    reqs = open_requests(con) if con else []
    seen = last_logins(cfg) if reqs else {}
    for r in reqs:
        email, q = r["email"], shlex.quote(r["email"])
        member = cfg.user(email)
        login = seen.get(mailbox_key(email))
        it = Item("request", f"Access request #{r['id']} from {r['name']} <{email}>, {when(r['ts'])}",
                  f"„{_short(r['message'])}“" if r["message"] else "(no message)")
        if member is None:
            it.actions.append(("grant", f"{edit}   # add under users:  {yaml_user_line(email, r['name'])}\n"
                                        f"{inst} invite --to {q}"))
            it.actions.append(("decline", f"{inst} requests --decline {r['id']} [--note \"…\"]   # polite mail, closes it"))
        elif login:
            it.detail += f"\n(already on users: and logged in, last {when(login)} - nothing left to do)"
        elif mailbox_key(email) not in invited:
            it.detail += "\n(already on users:, not invited yet)"
            it.actions.append(("grant", f"{inst} invite --to {shlex.quote(member.email)}"))
        else:
            it.detail += "\n(already on users: and invited - the mail may have been lost)"
            it.actions.append(("invite again", f"{inst} invite --to {shlex.quote(member.email)} --resend"))
        it.actions.append(("dismiss", f"{inst} requests --dismiss {r['id']}   # no mail: spam, duplicate, done otherwise"))
        out.append(it)

    pending = [u for u in cfg.users().values() if not u.is_admin and mailbox_key(u.email) not in invited]
    if pending:
        out.append(Item("invite", f"{len(pending)} member(s) on users: not invited yet",
                        ", ".join(f"{u.name} <{u.email}>" for u in sorted(pending, key=lambda u: u.name.lower())),
                        [("check", f"{inst} invite --dry-run"), ("invite", f"{inst} invite"),
                         ("only some", f"{inst} invite --to <email> …"),
                         ("not wanted", f"{edit}   # remove them from users:")], n=len(pending)))
    if not con:
        return out

    for r in con.execute("SELECT * FROM feedback WHERE handled_at IS NULL ORDER BY id"):
        out.append(Item("feedback", f"Feedback #{r['id']} from {r['author']} [{r['category']}], {when(r['ts'])}",
                        f"„{_short(r['body'])}“",
                        [("answer", f"reply by mail to {r['author']}"), ("context", f"{inst} feedback"),
                         ("done", f"{inst} feedback --done {r['id']}")]))

    for r in con.execute("SELECT kind, count(*) n, max(updated_at) last, last_error FROM job WHERE state='failed'"
                         " GROUP BY kind ORDER BY kind"):
        redo = {"fotoarchiv": "reprocess", "derive": "derive"}.get(r["kind"], "reprocess")
        out.append(Item("job", f"{r['n']} failed {r['kind']} job(s), last {when(r['last'])}",
                        _short(r["last_error"] or "", 400),
                        [("cause", f"sudo journalctl -u joba-alben@{cfg.instance} -e"),
                         ("retry", f"{inst} {redo}   # closes the failed jobs when it succeeds")], n=r["n"]))

    waiting = con.execute("SELECT count(*) FROM photo WHERE status='processing' AND deleted_at IS NULL").fetchone()[0]
    running = con.execute("SELECT 1 FROM job WHERE kind='fotoarchiv' AND state IN ('queued','running')").fetchone()
    if waiting and not running:
        out.append(Item("processing", f"{waiting} photo(s) still without AI description, no Joba_Fotoarchiv run queued", "",
                        [("cause", f"sudo journalctl -u joba-alben@{cfg.instance} -e | grep joba-fotoarchiv"),
                         ("retry", f"{inst} reprocess")], n=waiting))
    return out


def counts(cfg: Config, con: sqlite3.Connection | None) -> dict[str, int]:
    c: dict[str, int] = {}
    for it in items(cfg, con):
        c[it.kind] = c.get(it.kind, 0) + it.n
    return c


def format_items(its: list[Item]) -> str:
    lines = []
    for i, it in enumerate(its, 1):
        lines.append(f"[{i}] {it.title}")
        lines += [f"    {d}" for d in it.detail.splitlines() if d]
        for what, cmd in it.actions:
            first, *rest = cmd.splitlines()
            lines.append(f"    → {what + ':':14} {first}")
            lines += [f"      {'':14} {r}" for r in rest]
        lines.append("")
    return "\n".join(lines)
