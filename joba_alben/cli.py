"""Admin CLI: `joba-alben --config <file> <command>` (docs/admin.md)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import __version__  # noqa: F401  (version for --help)
from .config import Config
from .db import Database


def _cfg(args) -> Config:
    path = args.config or os.environ.get("JOBA_ALBEN_CONFIG")
    if not path and args.instance:
        path = f"/etc/joba-alben/{args.instance}.yaml"
    if not path:
        sys.exit("need --config, --instance or JOBA_ALBEN_CONFIG")
    return Config.load(path)


def cmd_serve(args) -> None:
    import uvicorn

    from .web import create_app

    cfg = _cfg(args)
    app = create_app(cfg)
    if args.mount and cfg.root_path:
        # development without Apache: serve under the public prefix directly; with --portal also
        # the start page, in the same process (one origin, like behind Apache)
        from starlette.applications import Starlette
        from starlette.routing import Mount

        routes = [Mount(cfg.root_path, app=app)]
        if args.portal:
            from .portal import create_portal_app

            pcfg = _portal_cfg(args.portal)
            routes.append(Mount(pcfg.root_path, app=create_portal_app(pcfg)))
        app = Starlette(routes=routes, lifespan=app.router.lifespan_context)
    uvicorn.run(app, host=cfg["server"]["host"], port=int(cfg["server"]["port"]), proxy_headers=False,
                log_level="info", ws_max_size=8192)


def cmd_import(args) -> None:
    from .importer import import_folder

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    uploader = args.uploader or cfg["admin"]["email"]
    if not uploader:
        sys.exit("no uploader: set admin.email or pass --uploader")
    per = args.per_page or cfg["ui"]["photos_per_new_page"]
    ids = import_folder(cfg, db, Path(args.folder), uploader.lower(), per_page=per, workers=args.workers)
    print(f"imported {len(ids)} photos")
    # the imported sidecars carry the archive's neutral texts: rewrite them in the album style
    if ids and cfg["fotoarchiv"].get("enabled") and not args.keep_texts:
        from .redescribe import redescribe
        print(f"re-describing {len(ids)} photos in the album style (this takes a while; --keep-texts skips it)")
        print(f"re-described {redescribe(cfg, db, ids)} photos")


def cmd_derive(args) -> None:
    from .importer import derive_many

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    rows = db.q("SELECT id, rel_path, sha256 FROM photo")
    items = [(r["id"], cfg.data_dir / "library" / r["rel_path"], r["sha256"]) for r in rows]
    doms = derive_many(cfg, items, force=args.force, workers=args.workers)
    with db.tx() as c:
        for pid, dom in doms.items():
            c.execute("UPDATE photo SET dominant_rgb=? WHERE id=?", (dom, pid))
    _resolve_failed(db, "derive")
    print(f"derived {len(items)} photos")


def _resolve_failed(db: Database, kind: str) -> None:
    """A manual run that succeeded closes the jobs of that kind that had given up (`todo`)."""
    with db.tx() as c:
        n = c.execute("UPDATE job SET state='resolved', updated_at=? WHERE kind=? AND state='failed'",
                      (time.time(), kind)).rowcount
    if n:
        print(f"closed {n} failed {kind} job(s)")


def cmd_users(args) -> None:
    cfg = _cfg(args)
    for u in cfg.users().values():
        print(f"{u.email:40} {u.name}{'  (admin)' if u.is_admin else ''}")


def cmd_devices(args) -> None:
    """Device sessions (shared by all albums on this server)."""
    from .config import mailbox_key
    from .db import SHARED_MIGRATIONS

    cfg = _cfg(args)
    sdb = Database(cfg.shared_db_path, SHARED_MIGRATIONS)
    sql = "SELECT * FROM session" + (" WHERE email=?" if args.email else "") + " ORDER BY email, last_seen_at DESC"
    for r in sdb.q(sql, (mailbox_key(args.email),) if args.email else ()):
        print(f"{r['id']:5} {r['email']:35} {'remember' if r['remember'] else 'session '} "
              f"last {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['last_seen_at']))}  {(r['ua'] or '')[:60]}")


def cmd_revoke(args) -> None:
    """Log out one device (session id) or all devices of an address - for all albums."""
    from .config import mailbox_key
    from .db import SHARED_MIGRATIONS

    cfg = _cfg(args)
    sdb = Database(cfg.shared_db_path, SHARED_MIGRATIONS)
    with sdb.tx() as c:
        if args.target.isdigit():
            n = c.execute("DELETE FROM session WHERE id=?", (int(args.target),)).rowcount
        else:
            n = c.execute("DELETE FROM session WHERE email=?", (mailbox_key(args.target),)).rowcount
    print(f"revoked {n} session(s)")


def cmd_rollback(args) -> None:
    from .album import rollback_to

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    if args.list:
        for r in db.q("SELECT rev, author, ts, op_json FROM arrange_log ORDER BY id DESC LIMIT 50"):
            print(f"rev {r['rev']:5} {r['ts']} {r['author']:30} {r['op_json']}")
        return
    print("new rev", rollback_to(db, args.to_rev, cfg["admin"]["email"] or "admin"))


def cmd_regroup(args) -> None:
    """Re-lay the whole album: time order, loosely grouped by place (album.regroup_plan)."""
    from .album import apply_layout, regroup_plan

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    per = args.per_page or cfg["ui"]["photos_per_new_page"]
    pages = regroup_plan(db, per)
    names = {r["id"]: (r["taken_at"] or "?")[:16] for r in db.q("SELECT id, taken_at FROM photo")}
    for i, ids in enumerate(pages, 1):
        print(f"page {i:3}: {len(ids)} photo(s)  {names[ids[0]]} .. {names[ids[-1]]}")
    print(f"{sum(map(len, pages))} photos on {len(pages)} pages")
    if args.dry_run:
        return
    before = db.album_rev()
    rev = apply_layout(db, pages, cfg["admin"]["email"] or "admin")
    print(f"done: rev {before} -> {rev}. Undo everything with: rollback --to-rev {before}")


def cmd_locate(args) -> None:
    """Guess where photos without coordinates were taken, for the travel route (locate.py)."""
    from .album import current_texts
    from .locate import LocateError, locate

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    if args.clear:
        with db.tx() as c:
            n = c.execute("DELETE FROM place_guess").rowcount
        print(f"{n} guessed place(s) removed; the route shows GPS positions only")
        return
    try:
        res = locate(cfg, db, force=args.force, ai=not args.no_ai, model=args.model, store=not args.dry_run)
    except LocateError as e:
        sys.exit(f"locate: {e}")
    if not res:
        print("nothing to locate (every photo has a position or was asked before; --force asks again)")
        return
    titles = {pid: (t.get("title") or {}).get("de") or (t.get("title") or {}).get("en") or ""
              for pid, t in current_texts(db, [r["id"] for r in res]).items()}
    for r in res:
        where = f"{r['place']} ({r['lat']:.4f}, {r['lon']:.4f})" if r["lat"] is not None else "-"
        print(f"{r['id']:5}  {r['confidence']:6} {r['source']:7} {where:44.44}  {titles.get(r['id'], '')[:40]}")
        if r["reason"]:
            print(f"{'':21}{r['reason']}")
    shown = sum(r["lat"] is not None and r["confidence"] in ("high", "medium") for r in res)
    print(f"{len(res)} photo(s): {shown} on the map as likely, {len(res) - shown} stay 'on the way'"
          + (" (dry run, nothing stored)" if args.dry_run else ""))


def cmd_feedback(args) -> None:
    """Feedback from the album (newest first); --done marks entries as handled."""
    from .todo import when

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    if args.done:
        with db.tx() as c:
            for fid in args.done:
                n = c.execute("UPDATE feedback SET handled_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')"
                              " WHERE id=? AND handled_at IS NULL", (fid,)).rowcount
                print(f"feedback #{fid}: {'done' if n else 'not found or already done'}")
        return
    sql = "SELECT * FROM feedback" + ("" if args.all else " WHERE handled_at IS NULL") + " ORDER BY id DESC LIMIT 50"
    rows = db.q(sql)
    for r in rows:
        state = f"done {when(r['handled_at'])}" if r["handled_at"] else "open"
        print(f"#{r['id']} {when(r['ts'])} {r['author']} [{r['category']}] ({state})\n"
              f"  {r['body']}\n  {r['context_json']}\n")
    if not rows:
        print("no open feedback" + ("" if args.all else " (--all shows the handled ones)"))


def _request_state(r) -> str:
    if r["granted_at"]:
        return "granted " + time.strftime("%Y-%m-%d", time.localtime(r["granted_at"]))
    if r["dismissed_at"]:
        what = "declined (mail sent)" if r["notified_at"] else "dismissed"
        return f"{what} " + time.strftime("%Y-%m-%d", time.localtime(r["dismissed_at"]))
    return "open"


DECLINE_TEXT = """Hallo {name},

danke für deine Anfrage zum Fotoalbum „{title}“.

{reason}

Viele Grüße
{admin}
"""
DECLINE_REASON = "Leider kann ich dir keinen Zugang geben – das Album ist nur für einen kleinen, festen Kreis gedacht."


def cmd_requests(args) -> None:
    """Access requests: list them, or close them without access (--dismiss quietly, --decline with a mail)."""
    from .mailer import Mailer
    from .todo import format_items, items

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    ids = args.dismiss or args.decline
    if not ids:
        rows = db.q("SELECT * FROM access_request ORDER BY id DESC LIMIT 100") if args.all else []
        for r in rows:
            print(f"#{r['id']} {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['ts']))} {r['name']} <{r['email']}>"
                  f" ({_request_state(r)})\n  {r['message'] or '(no message)'}\n")
        if not args.all:
            its = [it for it in items(cfg, db.conn) if it.kind == "request"]
            print(format_items(its) if its else "no open access requests (--all shows the closed ones)")
        return
    mailer = Mailer(cfg)
    admin = cfg["admin"].get("name") or "Admin"
    for rid in ids:
        r = db.q1("SELECT * FROM access_request WHERE id=?", (rid,))
        if not r or _request_state(r) != "open":
            print(f"request #{rid}: {'not found' if not r else _request_state(r)} - nothing to do")
            continue
        if args.decline:
            subject = f"Deine Anfrage: {cfg['instance']['title']}"
            body = DECLINE_TEXT.format(name=r["name"], title=cfg["instance"]["title"], admin=admin,
                                       reason=(args.note or DECLINE_REASON).strip())
            if args.dry_run:
                print(f"would mail {r['email']}: {subject}\n\n{body}")
                continue
            mailer.send(r["email"], subject, body, reply_to=cfg["admin"].get("email") or None)
        now = time.time()
        with db.tx() as c:
            c.execute("UPDATE access_request SET dismissed_at=?, notified_at=? WHERE id=?",
                      (now, now if args.decline else None, rid))
        print(f"request #{rid} from {r['name']} <{r['email']}>: {'declined, mail sent' if args.decline else 'dismissed'}")


def cmd_guests(args) -> None:
    """Guest links of this album (active ones; --all also expired/revoked); --revoke ends one early."""
    from .guests import Guests

    cfg = _cfg(args)
    g = Guests(cfg, Database(cfg.db_path))
    if args.revoke:
        for lid in args.revoke:
            try:
                n = len(g.revoke_link(lid, None))
            except Exception as e:
                print(f"guest link #{lid}: {e}")
                continue
            print(f"guest link #{lid} revoked ({n} guest device(s) are logged out within 30 s)")
        return
    links = g.links(None, include_old=args.all)
    for l in links:
        fmt = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
        print(f"#{l['id']} {l['state']:8} by {l['created_by_name']} <{l['created_by']}>, {fmt(l['created_at'])}"
              f" → {fmt(l['expires_at'])}{'  „' + l['label'] + '“' if l['label'] else ''}")
        if l["mailed_to"]:
            print(f"    mailed to: {', '.join(l['mailed_to'])}")
        for x in l["guests"]:
            print(f"    guest {x['name']}: joined {fmt(x['created_at'])}, last seen {fmt(x['last_seen_at'])}"
                  f"{' (logged out)' if x['ended'] else ''}")
    if not links:
        print("no active guest links" + ("" if args.all else " (--all shows expired and revoked ones)"))
    elif not args.all:
        print(f"\nrevoke one: joba-alben --instance {cfg.instance} guests --revoke <id>")


def cmd_todo(args) -> None:
    """Everything in this album that waits for the admin, with the command for each reaction."""
    from .todo import connect_ro, format_items, items

    cfg = _cfg(args)
    con = connect_ro(cfg)   # read-only: listing never migrates or locks the album's database
    try:
        its = items(cfg, con)
    finally:
        if con:
            con.close()
    print(f"{cfg.instance} – {cfg['instance']['title']} ({'public' if cfg.is_public else 'private'})\n")
    print(format_items(its) if its else "nothing open")


def cmd_instances(args) -> None:
    """All albums configured on this server, with what is open in each (details: `todo`)."""
    import subprocess

    from .portal import AlbumRegistry
    from .todo import connect_ro, counts

    albums = AlbumRegistry(Path(args.dir)).albums()
    if not albums:
        print(f"no albums in {args.dir}")
        return
    rows = []
    for c in sorted(albums, key=lambda c: c.instance):
        try:
            svc = subprocess.run(["systemctl", "is-active", f"joba-alben@{c.instance}"], capture_output=True,
                                 text=True, timeout=5).stdout.strip() or "?"
        except (OSError, subprocess.SubprocessError):
            svc = "?"
        con = None
        try:
            con = connect_ro(c)
            n = counts(c, con)
            photos = con.execute("SELECT count(*) FROM photo WHERE deleted_at IS NULL").fetchone()[0] if con else 0
        except Exception as e:   # one broken album must not hide the others
            n, photos = {"error": 1}, 0
            print(f"{c.instance}: {e}", file=sys.stderr)
        finally:
            if con:
                con.close()
        members = len([u for u in c.users().values() if not u.is_admin])
        labels = {"request": "access request(s)", "invite": "not invited", "feedback": "feedback",
                  "job": "failed job(s)", "processing": "photo(s) stuck", "error": "unreadable DB"}
        open_ = ", ".join(f"{n[k]} {labels[k]}" for k in labels if n.get(k)) or "-"
        rows.append((c.instance, c["instance"]["title"], "public" if c.is_public else "private",
                     str(c["server"]["port"]), svc, str(members), str(photos), open_))
    head = ("ALBUM", "TITLE", "VISIBLE", "PORT", "SERVICE", "MEMBERS", "PHOTOS", "OPEN")
    w = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head) - 1)]
    for r in [head, *rows]:
        print("  ".join(v.ljust(w[i]) for i, v in enumerate(r[:-1])) + "  " + r[-1])
    print("\ndetails and reactions: joba-alben --instance <album> todo")


def cmd_fotoarchiv_config(args) -> None:
    """Generate the instance's Joba_Fotoarchiv config from the system one (spec-upload §4)."""
    import yaml

    cfg = _cfg(args)
    base = yaml.safe_load(Path(args.base).read_text(encoding="utf-8")) or {}
    lib = str(cfg.data_dir / "library" / "uploads")  # uploads only - never the seeded photos
    out = {k: base[k] for k in ("ollama", "photon", "faces", "video_frames", "video_frame_interval",
                                "video_frame_max_side", "describe") if k in base}
    out["source"] = lib  # no copy phase is ever run; source must merely exist
    from .config import ALBUM_STYLE
    # the album's own style, else the built-in one; it wins over the library-wide instructions
    extra = (cfg["fotoarchiv"].get("describe_instructions") or "").strip() or ALBUM_STYLE
    if extra.lower() != "none":   # "none": keep the library-wide style
        out["describe"] = {**(out.get("describe") or {}), "extra_instructions": " ".join(extra.split())}
    out["targets"] = {"image": lib, "video": lib, "audio": lib}
    target = Path(args.out or cfg["fotoarchiv"].get("config") or f"/etc/joba-alben/{cfg.instance}.fotoarchiv.yaml")
    target.write_text("# generated by `joba-alben fotoarchiv-config` from " + args.base + "; do not edit\n"
                      + yaml.safe_dump(out, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"wrote {target}")


def cmd_reprocess(args) -> None:
    """Run Joba_Fotoarchiv now and re-read all sidecars (after naming faces, or after a failure)."""
    from .worker import Worker

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    w = Worker(cfg, db)
    if cfg["fotoarchiv"].get("enabled") and not args.reread_only:
        w.do_fotoarchiv()
        _resolve_failed(db, "fotoarchiv")
    else:
        print(f"photo sidecars updated: {w.reread_sidecars()}")


def cmd_redescribe(args) -> None:
    """New AI texts for seeded photos in the album's style (old versions stay; human edits win)."""
    from .redescribe import redescribe

    cfg = _cfg(args)
    db = Database(cfg.db_path)
    ids = [int(x) for x in args.photos.split(",")] if args.photos else None
    n = redescribe(cfg, db, ids, keep_tmp=args.keep_tmp, translate_only=args.translate_only)
    print(f"{'re-translated' if args.translate_only else 're-described'} {n} photo(s)")


def cmd_invite(args) -> None:
    """Mail the invitation to members who have not had one (docs/admin.md: inviting)."""
    from .invite import DEFAULT_TEMPLATE, invitation_text, load_template, send_invitations, targets, template_path
    from .mailer import Mailer

    cfg = _cfg(args)
    if args.show_template:   # the text to copy into <config dir>/<album>.invite.txt and edit
        text, where = load_template(cfg)
        print(text if not args.default else DEFAULT_TEMPLATE, end="")
        print(f"\n# ({'built-in default' if args.default else where}; your own: {template_path(cfg)})", file=sys.stderr)
        return
    db = Database(cfg.db_path)
    mailer = Mailer(cfg)
    users = targets(cfg, db, args.to, args.resend or bool(args.preview))
    if not users:
        print("nobody to invite (everyone on users: has had an invitation; use --resend or --to)")
        return
    note = args.note or ""
    if args.preview:  # a sample to yourself: nothing is recorded
        subject, body = invitation_text(cfg, db, users[0], note)
        mailer.send(args.preview, "[Vorschau] " + subject, body, reply_to=cfg["admin"].get("email") or None)
        print(f"preview for {users[0].name} sent to {args.preview} (template: {load_template(cfg)[1]})")
        return
    if args.dry_run:
        for u in users:
            print(f"would invite {u.name} <{u.email}>")
        print("\n" + "\n\n".join(invitation_text(cfg, db, users[0], note)))
        return
    n = send_invitations(cfg, db, mailer, users, cfg["admin"].get("email") or "admin", note)
    print(f"invited {n}: " + ", ".join(u.name for u in users))


def _portal_cfg(path: str | None) -> Config:
    return Config.load(path or os.environ.get("JOBA_ALBEN_PORTAL") or "/etc/joba-alben/portal.yaml", {"_kind": "portal"})


def cmd_portal(args) -> None:
    """Start page of all albums with the shared login (served at the albums' parent path)."""
    import uvicorn

    from .portal import create_portal_app

    pcfg = _portal_cfg(args.config)
    uvicorn.run(create_portal_app(pcfg), host=pcfg["server"]["host"], port=int(pcfg["server"]["port"]),
                proxy_headers=False, log_level="info")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="joba-alben")
    ap.add_argument("--config", help="instance config file")
    ap.add_argument("--instance", help="instance name (config /etc/joba-alben/<name>.yaml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve")
    p.add_argument("--mount", action="store_true", help="dev: mount the app under server.root_path itself")
    p.add_argument("--portal", metavar="PORTAL_YAML", help="dev with --mount: also serve the start page")
    p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("import")
    p.add_argument("folder")
    p.add_argument("--per-page", type=int)
    p.add_argument("--uploader")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--keep-texts", action="store_true", help="keep the sidecar texts, do not re-describe in the album style")
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("derive")
    p.add_argument("--force", action="store_true")
    p.add_argument("--workers", type=int, default=4)
    p.set_defaults(fn=cmd_derive)
    sub.add_parser("users").set_defaults(fn=cmd_users)
    p = sub.add_parser("devices")
    p.add_argument("email", nargs="?")
    p.set_defaults(fn=cmd_devices)
    p = sub.add_parser("revoke")
    p.add_argument("target", help="email or session id")
    p.set_defaults(fn=cmd_revoke)
    p = sub.add_parser("rollback")
    p.add_argument("--to-rev", type=int, default=0)
    p.add_argument("--list", action="store_true")
    p.set_defaults(fn=cmd_rollback)
    p = sub.add_parser("locate", help="guess where photos without GPS were taken (place names, texts, album "
                       "description; local AI) - for the travel route only")
    p.add_argument("--dry-run", action="store_true", help="show the guesses, store nothing")
    p.add_argument("--force", action="store_true", help="forget earlier guesses and ask again")
    p.add_argument("--no-ai", action="store_true", help="only look up place names, no language model")
    p.add_argument("--model", help="Ollama model (default: models.text of the Joba_Fotoarchiv config)")
    p.add_argument("--clear", action="store_true", help="remove all guessed places")
    p.set_defaults(fn=cmd_locate)
    p = sub.add_parser("regroup", help="re-lay all photos: time order, loosely grouped by place")
    p.add_argument("--per-page", type=int, help="most photos per page (default ui.photos_per_new_page)")
    p.add_argument("--dry-run", action="store_true", help="only show the planned pages")
    p.set_defaults(fn=cmd_regroup)
    p = sub.add_parser("feedback", help="list open feedback; --done marks it handled")
    p.add_argument("--all", action="store_true", help="also feedback already handled")
    p.add_argument("--done", type=int, nargs="+", metavar="ID", help="mark these feedback entries as handled")
    p.set_defaults(fn=cmd_feedback)
    p = sub.add_parser("requests", help="open access requests; close them with --dismiss or --decline")
    p.add_argument("--all", action="store_true", help="all requests, closed ones included")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dismiss", type=int, nargs="+", metavar="ID", help="close without access and without a mail")
    g.add_argument("--decline", type=int, nargs="+", metavar="ID", help="close without access, with a short mail")
    p.add_argument("--note", metavar="TEXT", help="with --decline: your own sentence instead of the standard one")
    p.add_argument("--dry-run", action="store_true", help="with --decline: show the mail, send and change nothing")
    p.set_defaults(fn=cmd_requests)
    p = sub.add_parser("guests", help="guest links of this album; --revoke ends one early")
    p.add_argument("--all", action="store_true", help="also expired and revoked links")
    p.add_argument("--revoke", type=int, nargs="+", metavar="ID", help="revoke these links")
    p.set_defaults(fn=cmd_guests)
    sub.add_parser("todo", help="everything open in this album, with the command for each reaction"
                   ).set_defaults(fn=cmd_todo)
    p = sub.add_parser("instances", help="all albums on this server and what is open in each")
    p.add_argument("--dir", default="/etc/joba-alben", help="directory of the album configs")
    p.set_defaults(fn=cmd_instances)
    p = sub.add_parser("fotoarchiv-config")
    p.add_argument("--base", default="/etc/joba-fotoarchiv/config.yaml")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_fotoarchiv_config)
    p = sub.add_parser("reprocess")
    p.add_argument("--reread-only", action="store_true")
    p.set_defaults(fn=cmd_reprocess)
    p = sub.add_parser("redescribe")
    p.add_argument("--photos", help="comma-separated photo ids (default: all seeded photos)")
    p.add_argument("--keep-tmp", action="store_true")
    p.add_argument("--translate-only", action="store_true", help="keep the English texts, only redo the German ones")
    p.set_defaults(fn=cmd_redescribe)
    p = sub.add_parser("invite", help="mail the invitation to members who have not had one")
    p.add_argument("--to", nargs="+", metavar="EMAIL", help="only these members (must be on users:)")
    p.add_argument("--resend", action="store_true", help="also members who were invited before")
    p.add_argument("--dry-run", action="store_true", help="show recipients and text, send nothing")
    p.add_argument("--preview", metavar="EMAIL", help="send one sample mail to this address, record nothing")
    p.add_argument("--note", metavar="TEXT", help="personal paragraph at the top of this run's mails ({note})")
    p.add_argument("--show-template", action="store_true",
                   help="print the template in use; save it as <config dir>/<album>.invite.txt to customise")
    p.add_argument("--default", action="store_true", help="with --show-template: the built-in default")
    p.set_defaults(fn=cmd_invite)
    p = sub.add_parser("portal", help="run the start page of all albums (use --config for portal.yaml)")
    p.set_defaults(fn=cmd_portal)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
