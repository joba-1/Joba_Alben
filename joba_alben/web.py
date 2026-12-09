"""FastAPI application: pages, JSON API, media delivery, WebSocket (docs/spec*.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, album, media, routemap
from .auth import Auth, RateLimiter, Session
from .config import SESSION_COOKIE, Config, mailbox_key
from .db import SHARED_MIGRATIONS, Database
from .hub import Client, Hub
from .live import Live
from .mailer import Mailer
from .upload import UploadError, Uploads
from .worker import Worker

log = logging.getLogger("joba_alben.web")
HERE = Path(__file__).parent
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
CSP = ("default-src 'self'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
FEEDBACK_CATEGORIES = ("idea", "problem", "question", "other")


def _secret(db: Database) -> bytes:
    row = db.q1("SELECT value FROM meta WHERE key='secret'")
    if row:
        return bytes.fromhex(row[0])
    s = secrets.token_bytes(32)
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('secret', ?)", (s.hex(),))
    return bytes.fromhex(db.q1("SELECT value FROM meta WHERE key='secret'")[0])


class AppState:
    def __init__(self, cfg: Config, db: Database | None = None, mailer: Mailer | None = None):
        self.cfg = cfg
        self.db = db or Database(cfg.db_path)
        self.sdb = Database(cfg.shared_db_path, SHARED_MIGRATIONS)   # sessions of all albums
        self.mailer = mailer or Mailer(cfg)
        self.auth = Auth(lambda: cfg["auth"], self.sdb, self.mailer, _secret(self.db), cfg.user,
                         cfg["instance"]["title"], cfg["admin"].get("name"))
        self.limiter = RateLimiter()
        self.hub = Hub()
        self.live = Live(self.db, self.hub, self.names)
        self.uploads = Uploads(cfg, self.db)
        self.worker = Worker(cfg, self.db, notify=self.hub.broadcast_threadsafe, mailer=self.mailer)

    def names(self) -> dict[str, str]:
        return {e: u.name for e, u in self.cfg.users().items()}


def client_ip(request_or_ws, cfg: Config) -> str:
    peer = request_or_ws.client.host if request_or_ws.client else ""
    if peer in cfg["server"]["trusted_proxies"]:
        xff = request_or_ws.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[-1].strip()[:64]
    return peer


def add_security(app: FastAPI, cfg: Config) -> None:
    """Origin check on state-changing requests and security headers (spec-auth R5, R11)."""
    origin = cfg["server"]["public_origin"].rstrip("/")

    class Security(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            cfg.reload_if_changed()
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                o = request.headers.get("origin")
                if o is None:
                    ref = request.headers.get("referer", "")
                    o = "/".join(ref.split("/")[:3]) if ref else None
                if o != origin:
                    return JSONResponse({"error": "bad_origin"}, status_code=403)
            resp = await call_next(request)
            h = resp.headers
            h.setdefault("Content-Security-Policy", CSP)
            h.setdefault("X-Content-Type-Options", "nosniff")
            h.setdefault("Referrer-Policy", "same-origin")
            h.setdefault("X-Frame-Options", "DENY")
            h.setdefault("X-Robots-Tag", "noindex, nofollow")
            h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            if "cache-control" not in h:
                h["Cache-Control"] = "no-cache"
            return resp

    app.add_middleware(Security)


def create_app(cfg: Config, state: AppState | None = None, start_worker: bool = True) -> FastAPI:
    st = state or AppState(cfg)
    @asynccontextmanager
    async def lifespan(_app):
        st.hub.loop = asyncio.get_running_loop()
        if start_worker:
            st.worker.start()
        reaper = asyncio.create_task(st.live.reaper())
        with st.db.tx() as c:  # shows do not survive a restart (spec-live §3)
            c.execute("UPDATE show SET ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE ended_at IS NULL")
        try:
            st.auth.cleanup()
            st.uploads.cleanup()
        except Exception:
            log.exception("cleanup")
        yield
        reaper.cancel()
        st.worker.stop()

    app = FastAPI(title="joba-alben", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.fa = st
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    root = cfg.root_path
    cookie_path = cfg.cookie_path                 # shared by all albums under the portal
    portal_url = (cfg.portal_root or "") + "/"
    origin = cfg["server"]["public_origin"].rstrip("/")

    def url(path: str) -> str:
        return f"{root}/{path.lstrip('/')}"

    templates.env.globals.update(url=url, version=__version__)

    add_security(app, cfg)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    # ------------------------------------------------------------ helpers
    def session_of(request: Request) -> Session | None:
        s = getattr(request.state, "fa_session", None)
        if s is not None:
            return s
        token = request.cookies.get(SESSION_COOKIE)
        s, renewed = st.auth.resolve(token, client_ip(request, cfg))
        if s:
            s.user = cfg.user(s.email)   # None: logged in, but not a member of this album
        request.state.fa_session = s
        request.state.fa_renew = (token, renewed)
        return s

    def set_cookie(resp: Response, token: str, max_age: int | None) -> None:
        resp.set_cookie(SESSION_COOKIE, token, max_age=max_age, path=cookie_path, httponly=True,
                        secure=bool(cfg["server"]["cookie_secure"]), samesite="lax")

    def finish(request: Request, resp: Response) -> Response:
        token, renewed = getattr(request.state, "fa_renew", (None, False))
        if renewed and token:
            set_cookie(resp, token, cfg["auth"]["session_idle_days"] * 86400)
        return resp

    def need(request: Request) -> Session:
        s = session_of(request)
        if not s:
            raise HTTPException(401, "login required")
        if not s.user:
            raise HTTPException(403, "no access to this album")
        return s

    def need_csrf(request: Request, s: Session) -> None:
        if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), s.csrf):
            raise HTTPException(403, "bad csrf token")

    async def body_json(request: Request, limit: int = 64_000) -> dict:
        raw = await request.body()
        if len(raw) > limit:
            raise HTTPException(413, "too large")
        try:
            data = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            raise HTTPException(400, "bad json")
        if not isinstance(data, dict):
            raise HTTPException(400, "bad json")
        return data

    def lang_of(request: Request) -> str:
        c = request.cookies.get("fa_lang")
        if c in album.LANGS:
            return c
        al = request.headers.get("accept-language", "").lower()
        if al.startswith("en"):
            return "en"
        return cfg["ui"]["default_lang"]

    def page_ctx(request: Request, **kw) -> dict:
        return {"request": request, "title": cfg["instance"]["title"], "lang": lang_of(request),
                "public": cfg.is_public, "admin_name": cfg["admin"].get("name") or "Admin", "portal_url": portal_url, **kw}

    # ------------------------------------------------------------ login
    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        s = session_of(request)
        if s and s.user:
            return RedirectResponse(url("/"), status_code=303)
        return templates.TemplateResponse(request, "login.html", page_ctx(request, step="email"))

    @app.post("/login/code", response_class=HTMLResponse)
    async def login_code(request: Request, bg: BackgroundTasks):
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()[:254]
        if "@" not in email:
            return templates.TemplateResponse(request, "login.html", page_ctx(request, step="email", error="email"),
                                              status_code=400)
        ip = client_ip(request, cfg)
        ua = request.headers.get("user-agent", "")[:300]
        # Mail goes out in the background: equal response time for invited and unknown addresses.
        bg.add_task(st.auth.request_code, email, ip, ua, origin + url("/login"))
        return templates.TemplateResponse(request, "login.html", page_ctx(request, step="code", email=email))

    @app.post("/login/verify", response_class=HTMLResponse)
    async def login_verify(request: Request, bg: BackgroundTasks):
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()[:254]
        code = str(form.get("code", ""))[:20]
        remember = form.get("remember") == "1"
        ip = client_ip(request, cfg)
        user = st.auth.verify_code(email, code, ip, st.limiter)
        if not user:
            return templates.TemplateResponse(request, "login.html",
                                              page_ctx(request, step="code", email=email, error="code"),
                                              status_code=400)
        ua = request.headers.get("user-agent", "")[:300]
        token, max_age = st.auth.create_session(user, remember, ip, ua)
        log.info("login %s remember=%s ip=%s", user.email, remember, ip)
        bg.add_task(_new_device_mail, user.email, user.name, ua, ip)
        resp = RedirectResponse(url("/"), status_code=303)
        set_cookie(resp, token, max_age)
        return resp

    def _new_device_mail(email: str, name: str, ua: str, ip: str) -> None:
        title = cfg["instance"]["title"]
        try:
            st.mailer.send(email, f"Neue Anmeldung – {title}",
                           f"Hallo {name},\n\nsoeben hat sich ein Gerät mit deinem Zugang zu „{title}“ angemeldet:\n"
                           f"  {ua[:160]}\n  {time.strftime('%d.%m.%Y %H:%M')}\n\n"
                           f"Warst du das nicht? Dann melde das Gerät unter „Ich → Meine Geräte“ ab "
                           f"und sag {cfg['admin'].get('name') or 'dem Admin'} Bescheid: {origin + url('/me')}\n")
        except Exception:
            pass

    @app.post("/logout")
    async def logout(request: Request):
        s = session_of(request)
        resp = RedirectResponse(url("/login"), status_code=303)
        if s:
            st.auth.revoke_session(s.id)
            await st.hub.kick_session(s.id)
        resp.delete_cookie(SESSION_COOKIE, path=cookie_path)
        resp.headers["Clear-Site-Data"] = '"cache"'
        return resp

    # ------------------------------------------------------------ access requests (public albums)
    @app.get("/request-access", response_class=HTMLResponse)
    def request_access_page(request: Request):
        if not cfg.is_public:
            raise HTTPException(404)
        return templates.TemplateResponse(request, "request_access.html", page_ctx(request, ts=st.auth.sign_ts()))

    @app.post("/request-access", response_class=HTMLResponse)
    async def request_access(request: Request, bg: BackgroundTasks):
        if not cfg.is_public:
            raise HTTPException(404)
        form = await request.form()
        name = str(form.get("name", "")).strip()[:100]
        email = str(form.get("email", "")).strip().lower()[:254]
        message = str(form.get("message", "")).strip()[:1000]
        ip = client_ip(request, cfg)
        bot = bool(form.get("website")) or not st.auth.check_ts(str(form.get("ts", "")))
        if not name or "@" not in email:
            return templates.TemplateResponse(request, "request_access.html",
                                              page_ctx(request, ts=st.auth.sign_ts(), error="fields",
                                                       name=name, email=email, message=message), status_code=400)
        if bot:  # pretend success, store nothing
            return templates.TemplateResponse(request, "request_access.html", page_ctx(request, done=True))
        now = time.time()
        if (not st.limiter.hit("access_ip", ip, 3, 3600)
                or st.db.q1("SELECT count(*) FROM access_request WHERE ts>?", (now - 86400,))[0] >= 20):
            return templates.TemplateResponse(request, "request_access.html",
                                              page_ctx(request, ts=st.auth.sign_ts(), error="later"), status_code=429)
        with st.db.tx() as c:
            c.execute("INSERT INTO access_request(name, email, message, ip, ts) VALUES (?,?,?,?,?)",
                      (name, email, message, ip, now))
        adm = cfg["admin"].get("email")
        if adm:
            yaml_line = json.dumps({"email": email, "name": name}, ensure_ascii=False).replace('"email"', "email").replace('"name"', "name")
            bg.add_task(st.mailer.send, adm, f"Zugangsanfrage {cfg['instance']['title']}: {name}",
                        f"{name} <{email}> möchte Zugang zu „{cfg['instance']['title']}“.\n\n"
                        f"Nachricht:\n{message or '(keine)'}\n\nIP: {ip}\n\n"
                        f"Zum Freischalten in {cfg.path or 'config.yaml'} unter users: einfügen:\n"
                        f"  - {yaml_line}\n")
        return templates.TemplateResponse(request, "request_access.html", page_ctx(request, done=True))

    # ------------------------------------------------------------ app shell (SPA routes)
    def shell(request: Request):
        s = session_of(request)
        if not s:
            return RedirectResponse(url("/login"), status_code=303)
        if not s.user:   # logged in for other albums, but not on this album's list
            resp = templates.TemplateResponse(request, "no_access.html", page_ctx(request), status_code=403)
            return finish(request, resp)
        boot = {"root": root, "csrf": s.csrf, "portal_url": portal_url, "me": {"email": s.user.email, "name": s.user.name,
                "admin": s.user.is_admin}, "lang": lang_of(request), "title": cfg["instance"]["title"],
                "version": __version__, "admin_name": cfg["admin"].get("name") or "Admin", "upload": {k: cfg["upload"][k] for k in ("max_photos", "max_file_mb", "chunk_mb", "default_location")},
                "map": {"attribution": cfg["map"]["attribution"]} if cfg["map"]["enabled"] else None}
        resp = templates.TemplateResponse(request, "app.html", page_ctx(request, boot=json.dumps(boot).replace("<", "\\u003c")))
        return finish(request, resp)

    for path in ("/", "/p/{n}", "/photo/{pid}", "/photo/{pid}/full", "/me", "/arrange", "/map", "/map/{pid}"):
        app.add_api_route(path, shell, methods=["GET"], response_class=HTMLResponse, include_in_schema=False)

    # ------------------------------------------------------------ JSON API
    @app.get("/api/album")
    def api_album(request: Request):
        need(request)
        state = album.album_state(st.db, st.names())
        state["located"] = len(routemap.located_photos(st.db)) if cfg["map"]["enabled"] else 0
        return finish(request, JSONResponse(state))

    tiles = routemap.TileCache(cfg.data_dir / "cache" / "tiles", cfg["map"]["tile_url"], cfg["map"]["cache_days"])

    @app.get("/api/route")
    def api_route(request: Request):
        need(request)
        if not cfg["map"]["enabled"]:
            raise HTTPException(404)
        return finish(request, JSONResponse({"stops": routemap.route(st.db)}))

    @app.get("/tiles/{z}/{x}/{y}.png")
    async def tile(z: int, x: int, y: int, request: Request):
        s = need(request)
        if not cfg["map"]["enabled"] or not tiles.valid(z, x, y):
            raise HTTPException(404)
        if not st.limiter.hit("tile", s.user.email, 600, 60):
            raise HTTPException(429)
        p = await asyncio.to_thread(tiles.get, z, x, y)
        if not p:
            raise HTTPException(502, "map tile not available")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/trash")
    def api_trash(request: Request):
        """Removed photos (admin): restore them from here (spec C2/U7)."""
        s = need(request)
        if not s.user.is_admin:
            raise HTTPException(403)
        names = st.names()
        texts = album.current_texts(st.db)
        rows = st.db.q("SELECT id, sha256, width, height, uploader, deleted_by, deleted_at FROM photo"
                       " WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC")
        return [{"id": r["id"], "sha": r["sha256"], "w": r["width"], "h": r["height"],
                 "title": texts.get(r["id"], {}).get("title", {}),
                 "uploader": names.get(r["uploader"], r["uploader"].split("@")[0]),
                 "deleted_by": names.get(r["deleted_by"] or "", (r["deleted_by"] or "?").split("@")[0]),
                 "deleted_at": r["deleted_at"]} for r in rows]

    @app.get("/api/photo/{pid}")
    def api_photo(pid: int, request: Request):
        s = need(request)
        d = album.photo_detail(st.db, pid, st.names())
        if not d or (d["deleted"] and not s.user.is_admin):
            raise HTTPException(404)
        d["comments"] = comments_for(pid)
        return d

    def comments_for(pid: int) -> list[dict]:
        names = st.names()
        rows = st.db.q("SELECT id, show_id, author, body, ts, edited_at, deleted_at, device FROM chat_msg"
                       " WHERE photo_id=? ORDER BY id", (pid,))
        return [{"id": r["id"], "show": r["show_id"], "author": r["author"],
                 "author_name": names.get(r["author"], r["author"].split("@")[0]) + (f" ({r['device']})" if r["device"] else ""),
                 "body": None if r["deleted_at"] else r["body"], "ts": r["ts"],
                 "edited": bool(r["edited_at"]), "deleted": bool(r["deleted_at"])} for r in rows]

    @app.get("/api/history")
    def api_history(request: Request, field: str, lang: str, photo: int | None = None, page: int | None = None):
        need(request)
        if lang not in album.LANGS or field not in album.MAX_TEXT:
            raise HTTPException(400)
        return album.text_history(st.db, photo, page, field, lang, st.names())

    @app.post("/api/text")
    async def api_text(request: Request):
        s = need(request)
        need_csrf(request, s)
        d = await body_json(request)
        if not st.limiter.hit("text", s.user.email, 60, 60):
            raise HTTPException(429)
        try:
            res = album.save_text(st.db, photo_id=d.get("photo"), page_id=d.get("page"), field=str(d.get("field")),
                                  lang=str(d.get("lang")), body=str(d.get("body", "")), author=s.user.email,
                                  parent_id=d.get("parent"))
        except album.OpError as e:
            code = str(e)
            if code == "conflict":
                col = "photo" if d.get("photo") is not None else "page"
                hist = album.text_history(st.db, d.get("photo"), d.get("page"), str(d.get("field")),
                                          str(d.get("lang")), st.names())
                return JSONResponse({"error": "conflict", "current": hist[0] if hist else None}, status_code=409)
            raise HTTPException(404 if code == "not_found" else 400, code)
        if not res["unchanged"]:
            await st.hub.broadcast({"t": "text.changed", "photo": d.get("photo"), "page": d.get("page"),
                                    "field": d.get("field"), "lang": d.get("lang"), "version": res["id"],
                                    "body": str(d.get("body", "")).strip(), "user": s.user.name})
        return res

    @app.post("/api/op")
    async def api_op(request: Request):
        s = need(request)
        need_csrf(request, s)
        op = await body_json(request, 4000)
        if not st.limiter.hit("op", s.user.email, 120, 60):
            raise HTTPException(429)
        if op.get("op") == "photo.delete":
            ph = st.db.q1("SELECT uploader FROM photo WHERE id=?", (op.get("photo"),))
            if not ph:
                raise HTTPException(404)
            if ph["uploader"] != s.user.email and not s.user.is_admin:
                raise HTTPException(403, "only the uploader or the admin can remove a photo")
        if op.get("op") == "photo.restore" and not s.user.is_admin:
            raise HTTPException(403)
        try:
            res = album.apply_op(st.db, op, s.user.email)
        except album.OpError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "bad op")
        await st.hub.broadcast({"t": "album.changed", "rev": res.rev, "op": res.op, "user": s.user.name})
        return {"rev": res.rev, "op": res.op}

    @app.post("/api/undo")
    async def api_undo(request: Request):
        s = need(request)
        need_csrf(request, s)
        try:
            res = album.undo_last(st.db, s.user.email)
        except album.OpError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        await st.hub.broadcast({"t": "album.changed", "rev": res.rev, "op": res.op, "user": s.user.name})
        return {"rev": res.rev}

    @app.post("/api/feedback")
    async def api_feedback(request: Request, bg: BackgroundTasks):
        s = need(request)
        need_csrf(request, s)
        d = await body_json(request, 16000)
        body = str(d.get("body", "")).strip()[:5000]
        cat = d.get("category") if d.get("category") in FEEDBACK_CATEGORIES else "other"
        ctx = d.get("context") if isinstance(d.get("context"), dict) else {}
        ctx = {k: str(v)[:300] for k, v in list(ctx.items())[:10]}
        ctx["user_agent"] = request.headers.get("user-agent", "")[:300]
        if not body:
            raise HTTPException(400, "empty")
        if not st.limiter.hit("feedback", s.user.email, 10, 3600):
            raise HTTPException(429)
        with st.db.tx() as c:
            c.execute("INSERT INTO feedback(author, category, body, context_json) VALUES (?,?,?,?)",
                      (s.user.email, cat, body, json.dumps(ctx)))
        adm = cfg["admin"].get("email")
        if adm:
            ctx_txt = "\n".join(f"  {k}: {v}" for k, v in ctx.items())
            bg.add_task(st.mailer.send, adm, f"Feedback ({cat}) von {s.user.name} – {cfg['instance']['title']}",
                        f"{s.user.name} <{s.user.email}> schreibt:\n\n{body}\n\nKontext:\n{ctx_txt}\n",
                        s.user.email)
        return {"ok": True}

    @app.get("/api/me")
    def api_me(request: Request):
        s = need(request)
        devs = st.auth.devices(s.email)
        for d in devs:
            d["current"] = d["id"] == s.id
        return {"email": s.user.email, "name": s.user.name, "admin": s.user.is_admin, "devices": devs}

    @app.post("/api/devices/{sid}/logout")
    async def api_device_logout(sid: int, request: Request):
        s = need(request)
        need_csrf(request, s)
        owner = st.auth.session_email(sid)
        # own devices; the album admin may also log out devices of this album's members
        if not owner or (owner != s.email and not (s.user.is_admin and cfg.user(owner))):
            raise HTTPException(404)
        st.auth.revoke_session(sid)
        await st.hub.kick_session(sid)
        return {"ok": True}

    # ------------------------------------------------------------ uploads (spec-upload.md §2)
    def upload_error(e: UploadError) -> JSONResponse:
        return JSONResponse({"error": e.code, **e.extra}, status_code=e.status,
                            headers={"Upload-Offset": str(e.extra["offset"])} if "offset" in e.extra else None)

    @app.post("/api/uploads")
    async def up_create(request: Request):
        s = need(request)
        need_csrf(request, s)
        d = await body_json(request, 4000)
        if not st.limiter.hit("up_create", s.user.email, 1200, 3600):
            raise HTTPException(429)
        try:
            res = st.uploads.create(s.user.email, d)
        except UploadError as e:
            return upload_error(e)
        return JSONResponse(res, status_code=200 if "duplicate" in res else 201)

    @app.get("/api/uploads")
    def up_mine(request: Request):
        s = need(request)
        return st.uploads.mine(s.user.email)

    @app.head("/api/uploads/{uid}")
    def up_head(uid: str, request: Request):
        s = need(request)
        try:
            off = st.uploads.offset(uid, s.user.email)
        except UploadError as e:
            return upload_error(e)
        return Response(headers={"Upload-Offset": str(off)})

    @app.patch("/api/uploads/{uid}")
    async def up_patch(uid: str, request: Request):
        s = need(request)
        need_csrf(request, s)
        if not st.limiter.hit("up_chunk", s.user.email, 600, 60):
            raise HTTPException(429)
        try:
            offset = int(request.headers.get("upload-offset", "-1"))
        except ValueError:
            raise HTTPException(400)
        limit = int(cfg["upload"]["chunk_mb"] * 1024 * 1024)
        chunks = []
        n = 0
        async for part in request.stream():
            n += len(part)
            if n > limit:
                raise HTTPException(413, "chunk too large")
            chunks.append(part)
        try:
            new = await asyncio.to_thread(st.uploads.append, uid, s.user.email, offset, b"".join(chunks))
        except UploadError as e:
            return upload_error(e)
        return Response(status_code=204, headers={"Upload-Offset": str(new)})

    @app.post("/api/uploads/{uid}/complete")
    async def up_complete(uid: str, request: Request):
        s = need(request)
        need_csrf(request, s)
        try:
            res = await asyncio.to_thread(st.uploads.complete, uid, s.user.email)
        except UploadError as e:
            return upload_error(e)
        st.worker.wake()
        return res

    @app.delete("/api/uploads/{uid}")
    def up_delete(uid: str, request: Request):
        s = need(request)
        need_csrf(request, s)
        try:
            st.uploads.abort(uid, s.user.email)
        except UploadError as e:
            return upload_error(e)
        return {"ok": True}

    @app.post("/api/photo/{pid}/location")
    async def photo_location_remove(pid: int, request: Request):
        """keep -> remove afterwards (spec-upload §5); irreversible."""
        s = need(request)
        need_csrf(request, s)
        ph = st.db.q1("SELECT * FROM photo WHERE id=?", (pid,))
        if not ph:
            raise HTTPException(404)
        if ph["uploader"] != s.user.email and not s.user.is_admin:
            raise HTTPException(403)
        if ph["location_policy"] == "remove":
            return {"ok": True}
        src = cfg.data_dir / "library" / ph["rel_path"]
        await asyncio.to_thread(media.strip_location, src)
        exif = json.loads(ph["exif_json"] or "{}")
        exif.pop("lat", None)
        exif.pop("lon", None)
        sc = src.with_name(src.name + ".txt")
        if sc.exists():
            txt = sc.read_text(encoding="utf-8")
            txt = re.sub(r"## Locations\n.*?(?=\n## |\Z)", "", txt, flags=re.S)
            sc.write_text(txt, encoding="utf-8")
        with st.db.tx() as c:
            c.execute("UPDATE photo SET location_policy='remove', location_json=NULL, exif_json=?, bytes=? WHERE id=?",
                      (json.dumps(exif), src.stat().st_size, pid))
        return {"ok": True}

    # ------------------------------------------------------------ media
    @app.get("/m/{sha}/{variant}.{fmt}")
    def media_file(sha: str, variant: str, fmt: str, request: Request):
        s = need(request)
        if not SHA_RE.match(sha) or variant not in media.VARIANTS or fmt not in media.FORMATS:
            raise HTTPException(404)
        ph = st.db.q1("SELECT deleted_at FROM photo WHERE sha256=?", (sha,))
        if not ph or (ph["deleted_at"] and not s.user.is_admin):
            raise HTTPException(404)
        p = cfg.data_dir / "derived" / sha / f"{variant}.{fmt}"
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type=f"image/{fmt}", headers={
            "Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/dl/{pid}")
    def download(pid: int, request: Request, jpeg: int = 0):
        s = need(request)
        ph = st.db.q1("SELECT * FROM photo WHERE id=?", (pid,))
        if not ph or (ph["deleted_at"] and not s.user.is_admin):
            raise HTTPException(404)
        if not st.limiter.hit("dl", s.user.email, 120, 60):
            raise HTTPException(429)
        src = cfg.data_dir / "library" / ph["rel_path"]
        title = album.current_texts(st.db, [pid]).get(pid, {}).get("title", {})
        t = title.get(lang_of(request)) or title.get("de") or title.get("en") or ""
        slug = re.sub(r"[^\w-]+", "-", t, flags=re.UNICODE).strip("-")[:60]
        date = (ph["taken_at"] or "")[:10]
        stem = "_".join(x for x in (date, slug) if x) or Path(ph["orig_name"]).stem
        if jpeg:
            out = cfg.data_dir / "derived" / ph["sha256"] / "full.jpg"
            if not out.exists():
                media.make_jpeg(src, out)
            src, ext = out, "jpg"
        else:
            ext = ph["ext"]
        fname = f"{stem}.{ext}"
        ascii_name = fname.encode("ascii", "ignore").decode() or f"photo.{ext}"
        return FileResponse(src, headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(fname)}",
            "Cache-Control": "private, no-store"})

    # ------------------------------------------------------------ websocket
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if ws.headers.get("origin") != origin:
            await ws.close(code=4403)
            return
        token = ws.cookies.get(SESSION_COOKIE)
        s, _ = st.auth.resolve(token, client_ip(ws, cfg))
        if not s:
            await ws.close(code=4401)
            return
        s.user = cfg.user(s.email)
        if not s.user:   # not a member of this album
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            first = await asyncio.wait_for(ws.receive_json(), timeout=10)
        except Exception:
            await ws.close(code=4403)
            return
        if not isinstance(first, dict) or not secrets.compare_digest(str(first.get("csrf", "")), s.csrf):
            await ws.close(code=4403)
            return
        st.hub.loop = asyncio.get_running_loop()
        client = Client(ws=ws, email=s.user.email, name=s.user.name, session_id=s.id)
        st.hub.add(client)
        await ws.send_json({"t": "hello", "rev": st.db.album_rev(), "conn": client.conn, "version": __version__})
        await st.live.on_connect(client)

        async def writer():
            while True:
                msg = await client.queue.get()
                await ws.send_text(msg)

        async def pinger():
            while True:
                await asyncio.sleep(25)
                await client.queue.put(json.dumps({"t": "ping"}))

        tasks = [asyncio.create_task(writer()), asyncio.create_task(pinger())]
        try:
            while True:
                raw = await ws.receive_text()
                if len(raw) > 4096:
                    break
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    break
                if not isinstance(msg, dict):
                    break
                if msg.get("t") == "pong":
                    continue
                if not cfg.user(s.email):  # removed from this album's list meanwhile
                    break
                await st.live.handle(client, msg, s.user.is_admin, st.limiter)
        except WebSocketDisconnect:
            pass
        except Exception:
            log.exception("websocket error")
        finally:
            st.hub.remove(client)
            await st.live.on_disconnect(client)
            for t in tasks:
                t.cancel()

    return app
