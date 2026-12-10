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
    print(f"derived {len(items)} photos")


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


def cmd_feedback(args) -> None:
    cfg = _cfg(args)
    db = Database(cfg.db_path)
    for r in db.q("SELECT * FROM feedback ORDER BY id DESC LIMIT 50"):
        print(f"#{r['id']} {r['ts']} {r['author']} [{r['category']}]\n  {r['body']}\n  {r['context_json']}\n")
    for r in db.q("SELECT * FROM access_request ORDER BY id DESC LIMIT 50"):
        print(f"access request {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['ts']))} {r['name']} <{r['email']}>: {r['message']}")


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
    p = sub.add_parser("regroup", help="re-lay all photos: time order, loosely grouped by place")
    p.add_argument("--per-page", type=int, help="most photos per page (default ui.photos_per_new_page)")
    p.add_argument("--dry-run", action="store_true", help="only show the planned pages")
    p.set_defaults(fn=cmd_regroup)
    sub.add_parser("feedback").set_defaults(fn=cmd_feedback)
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
