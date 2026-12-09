"""Start page of all albums on one server (docs/spec.md A5, spec-auth.md §3c).

Served at the portal root (`/album/`), with its own routes below `/album/_/` so that they can
never collide with an album name. One login (shared sessions) is valid for every album; each
album still checks its own allowlist. The page shows:

- not logged in: the public albums and a login button,
- logged in: "my albums" (every album whose allowlist has the address, private ones included),
  then the other public albums with "request access",
- for an album's admin: members, invitations still to send, open access requests.
"""

from __future__ import annotations

import logging

import yaml
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __author__, __url__, __version__
from .auth import Auth, RateLimiter
from .config import SESSION_COOKIE, Config, User, mailbox_key
from .db import SHARED_MIGRATIONS, Database
from .mailer import Mailer
from .web import add_security, client_ip

log = logging.getLogger("joba_alben.portal")
HERE = Path(__file__).parent
SKIP = ("portal.yaml",)


class AlbumRegistry:
    """All album configs in one directory, re-read when the directory or a file changes."""

    def __init__(self, albums_dir: Path):
        self.dir = Path(albums_dir)
        self._stamp: tuple = ()
        self._albums: list[Config] = []

    def _scan(self) -> list[Path]:
        return sorted(p for p in self.dir.glob("*.yaml")
                      if p.name not in SKIP and not p.name.endswith(".photo-sync.yaml"))

    def albums(self) -> list[Config]:
        files = self._scan()
        stamp = tuple((str(p), p.stat().st_mtime) for p in files)
        if stamp != self._stamp:
            albums = []
            for p in files:
                try:
                    if "portal" in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}):
                        continue   # a start page config, not an album
                    c = Config.load(p)
                except Exception as e:   # a broken config must not take the portal down
                    log.warning("skipping %s: %s", p, e)
                    continue
                if c.root_path:
                    albums.append(c)
            self._albums, self._stamp = sorted(albums, key=lambda c: c["instance"]["title"].lower()), stamp
        return self._albums

    def user(self, email: str) -> User | None:
        """Anyone on any album's list (or an album admin) may log in at the portal."""
        found = None
        for c in self.albums():
            u = c.user(email)
            if u:
                if u.is_admin:
                    return u
                found = found or u
        return found

    def memberships(self, email: str) -> list[tuple[Config, User]]:
        return [(c, u) for c in self.albums() if (u := c.user(email))]


@dataclass
class AlbumInfo:
    name: str
    title: str
    blurb: str
    url: str
    public: bool
    photos: int = 0
    cover: str | None = None
    admin: bool = False
    members: int = 0
    not_invited: int = 0
    open_requests: int = 0


def album_info(cfg: Config, user: User | None) -> AlbumInfo:
    """Title, cover and counts from the album's database (read-only; absent DB = empty album)."""
    info = AlbumInfo(name=cfg.instance, title=cfg["instance"]["title"], blurb=cfg["instance"].get("blurb", ""),
                     url=cfg.root_path + "/", public=cfg.is_public, admin=bool(user and user.is_admin))
    if not user or not cfg.db_path.exists():
        return info
    try:
        con = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            info.photos = con.execute("SELECT count(*) FROM photo WHERE deleted_at IS NULL AND status<>'new'").fetchone()[0]
            row = con.execute("SELECT ph.sha256 FROM photo ph JOIN page pg ON pg.id=ph.page_id WHERE ph.deleted_at IS NULL"
                              " AND ph.status<>'new' ORDER BY pg.position, ph.position LIMIT 1").fetchone()
            info.cover = f"{cfg.root_path}/m/{row[0]}/thumb.webp" if row else None
            if info.admin:
                members = [u for u in cfg.users().values() if not u.is_admin]
                invited = {r[0] for r in con.execute("SELECT email FROM invitation")}
                info.members = len(members) + 1   # with the admin who sees this line
                info.not_invited = len([u for u in members if u.email not in invited])
                info.open_requests = con.execute("SELECT count(*) FROM access_request WHERE granted_at IS NULL").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as e:
        log.warning("reading %s: %s", cfg.db_path, e)
    return info


def create_portal_app(pcfg: Config, mailer: Mailer | None = None) -> FastAPI:
    registry = AlbumRegistry(Path(pcfg["portal"]["albums_dir"]))
    sdb = Database(pcfg.shared_db_path, SHARED_MIGRATIONS)
    mailer = mailer or Mailer(pcfg)
    title = pcfg["portal"]["title"]
    auth = Auth(lambda: pcfg["auth"], sdb, mailer, secrets.token_bytes(32), registry.user, title,
                pcfg["admin"].get("name"))
    limiter = RateLimiter()
    root = pcfg.root_path
    origin = pcfg["server"]["public_origin"].rstrip("/")

    app = FastAPI(title="joba-alben-portal", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.portal = {"registry": registry, "auth": auth, "sdb": sdb, "mailer": mailer}
    add_security(app, pcfg)
    app.mount("/_/static", StaticFiles(directory=str(HERE / "static")), name="static")
    templates = Jinja2Templates(directory=str(HERE / "templates"))

    def url(path: str) -> str:   # every portal route lives below /_/ except the start page
        return f"{root}/" if path in ("", "/") else f"{root}/_/{path.lstrip('/')}"

    templates.env.globals.update(url=url, version=__version__)

    def lang_of(request: Request) -> str:
        c = request.cookies.get("fa_lang")
        if c in ("de", "en"):
            return c
        return "en" if request.headers.get("accept-language", "").lower().startswith("en") else pcfg["ui"]["default_lang"]

    def ctx(request: Request, **kw) -> dict:
        return {"request": request, "title": title, "lang": lang_of(request), "public": False,
                "admin_name": pcfg["admin"].get("name") or "Admin", "portal_url": f"{root}/", **kw}

    def session_of(request: Request):
        s, renewed = auth.resolve(request.cookies.get(SESSION_COOKIE), client_ip(request, pcfg))
        if s:
            s.user = registry.user(s.email)
        request.state.renew = (request.cookies.get(SESSION_COOKIE), renewed)
        return s

    def set_cookie(resp: Response, token: str, max_age: int | None) -> None:
        resp.set_cookie(SESSION_COOKIE, token, max_age=max_age, path=pcfg.cookie_path, httponly=True,
                        secure=bool(pcfg["server"]["cookie_secure"]), samesite="lax")

    def finish(request: Request, resp: Response) -> Response:
        token, renewed = getattr(request.state, "renew", (None, False))
        if renewed and token:
            set_cookie(resp, token, pcfg["auth"]["session_idle_days"] * 86400)
        return resp

    @app.get("/_/healthz")
    def healthz():
        return {"ok": True, "version": __version__, "albums": len(registry.albums())}

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        s = session_of(request)
        mine, others = [], []
        member_names = set()
        if s:
            for c, u in registry.memberships(s.email):
                mine.append(album_info(c, u))
                member_names.add(c.instance)
        for c in registry.albums():
            if c.is_public and c.instance not in member_names:
                others.append(album_info(c, None))
        resp = templates.TemplateResponse(request, "portal.html", ctx(
            request, s=s, mine=mine, others=others, author=__author__, repo=__url__,
            csrf=s.csrf if s else ""))
        return finish(request, resp)

    # ------------------------------------------------------------ login (same flow as in an album)
    @app.get("/_/login", response_class=HTMLResponse)
    def login_page(request: Request):
        s = session_of(request)
        if s and s.user:
            return RedirectResponse(url("/"), status_code=303)
        return templates.TemplateResponse(request, "login.html", ctx(request, step="email"))

    @app.post("/_/login/code", response_class=HTMLResponse)
    async def login_code(request: Request, bg: BackgroundTasks):
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()[:254]
        if "@" not in email:
            return templates.TemplateResponse(request, "login.html", ctx(request, step="email", error="email"),
                                              status_code=400)
        bg.add_task(auth.request_code, email, client_ip(request, pcfg), request.headers.get("user-agent", "")[:300],
                    origin + url("/login"))
        return templates.TemplateResponse(request, "login.html", ctx(request, step="code", email=email))

    @app.post("/_/login/verify", response_class=HTMLResponse)
    async def login_verify(request: Request, bg: BackgroundTasks):
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()[:254]
        ip = client_ip(request, pcfg)
        user = auth.verify_code(email, str(form.get("code", ""))[:20], ip, limiter)
        if not user:
            return templates.TemplateResponse(request, "login.html", ctx(request, step="code", email=email, error="code"),
                                              status_code=400)
        ua = request.headers.get("user-agent", "")[:300]
        token, max_age = auth.create_session(user, form.get("remember") == "1", ip, ua)
        log.info("portal login %s ip=%s", mailbox_key(user.email), ip)
        bg.add_task(_new_device_mail, user, ua)
        resp = RedirectResponse(url("/"), status_code=303)
        set_cookie(resp, token, max_age)
        return resp

    def _new_device_mail(user: User, ua: str) -> None:
        try:
            mailer.send(user.email, f"Neue Anmeldung – {title}",
                        f"Hallo {user.name},\n\nsoeben hat sich ein Gerät mit deinem Zugang zu „{title}“ angemeldet:\n"
                        f"  {ua[:160]}\n  {time.strftime('%d.%m.%Y %H:%M')}\n\n"
                        f"Warst du das nicht? Dann melde das Gerät unter „Meine Geräte“ ab: {origin + url('/me')}\n")
        except Exception:
            pass

    @app.post("/_/logout")
    async def logout(request: Request):
        s = session_of(request)
        if s:
            auth.revoke_session(s.id)
        resp = RedirectResponse(url("/"), status_code=303)
        resp.delete_cookie(SESSION_COOKIE, path=pcfg.cookie_path)
        resp.headers["Clear-Site-Data"] = '"cache"'
        return resp

    # ------------------------------------------------------------ my devices (all albums)
    @app.get("/_/me", response_class=HTMLResponse)
    def me(request: Request):
        s = session_of(request)
        if not s:
            return RedirectResponse(url("/login"), status_code=303)
        devices = auth.devices(s.email)
        for d in devices:
            d["current"] = d["id"] == s.id
            d["last"] = time.strftime("%d.%m.%Y %H:%M", time.localtime(d["last_seen_at"]))
        return finish(request, templates.TemplateResponse(request, "portal_me.html", ctx(
            request, s=s, devices=devices, csrf=s.csrf)))

    @app.post("/_/devices/{sid}/logout")
    async def device_logout(sid: int, request: Request):
        s = session_of(request)
        form = await request.form()
        if not s or not secrets.compare_digest(str(form.get("csrf", "")), s.csrf):
            raise HTTPException(403)
        if auth.session_email(sid) != s.email:
            raise HTTPException(404)
        auth.revoke_session(sid)
        return RedirectResponse(url("/me"), status_code=303)

    return app
