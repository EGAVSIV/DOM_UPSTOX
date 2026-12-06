"""FastAPI server: REST + WebSocket hub for the order-flow dashboard."""
from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from typing import Optional

import os
import signal
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import auth, security
from .alerts import AlertManager
from .config import settings
from .engine import Engine, FIELDS
from .feed import LiveFeed
from .instruments import Sym, load_universe
from .simulator import Simulator


def dumps(o) -> str:
    return json.dumps(o, separators=(",", ":"), allow_nan=False, default=str)


class Client:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.sym: Optional[str] = None
        self.win = 900
        self.prof_min = 15
        self.seq = 0
        self.snap = 0
        self.last_prof = 0.0


class Hub:
    def __init__(self) -> None:
        self.universe: list[Sym] = []
        self.universe_error = ""
        self.alerts = AlertManager()
        self.engine: Optional[Engine] = None
        self.feed = None
        self.mode = "none"
        self.state = "idle"
        self.msg = "Not connected. Choose Live (Upstox) or Demo."
        self.clients: dict[WebSocket, Client] = {}
        self.tasks: list[asyncio.Task] = []

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        eng = self.engine
        return {
            "mode": self.mode, "state": self.state, "msg": self.msg,
            "universe": len(self.universe), "universe_error": self.universe_error,
            "has_token": bool(auth.load_token()), "has_app": bool(settings.api_key and settings.api_secret),
            "msgs": eng.msg_count if eng else 0, "market": eng.market_status if eng else {},
            "flow_source": settings.flow_source, "d30": settings.d30_selected,
            "telegram": bool(settings.telegram_token and settings.telegram_chat),
            "redirect_uri": settings.redirect_uri, "server_ts": int(time.time() * 1000),
            "auth": bool(settings.app_password), "cloud": settings.cloud,
        }

    def set_status(self, state: str, msg: str) -> None:
        self.state, self.msg = state, msg
        asyncio.get_event_loop().create_task(self.broadcast({"t": "status", "s": self.status()}))

    # ---------------------------------------------------------------- feed control
    async def stop_feed(self) -> None:
        if self.feed is not None:
            try:
                await self.feed.stop()
            except Exception:
                pass
            self.feed = None

    async def start_feed(self, mode: str) -> None:
        await self.stop_feed()
        if not self.universe:
            self.set_status("error", self.universe_error or "Instrument universe is empty")
            return
        self.engine = Engine(self.universe, self.alerts)        # fresh state per session
        for c in self.clients.values():
            c.sym = None
        await self.broadcast({"t": "reset"})
        if mode == "demo":
            self.mode = "demo"
            self.feed = Simulator(self.universe, self.engine.on_message)
            self.feed.start()
            self.set_status("connected", f"DEMO mode - synthetic data for {len(self.universe)} symbols")
        elif mode == "live":
            tok = auth.load_token()
            if not tok:
                self.mode = "none"
                self.set_status("auth", "No access token. Use 'Login with Upstox' or paste a token.")
                return
            self.mode = "live"
            self.set_status("connecting", "Connecting to Upstox market data feed...")
            self.feed = LiveFeed(tok, [s.key for s in self.universe], self.engine.on_message,
                                 lambda st, m: self.set_status(st, m))
            self.feed.start()
        else:
            self.mode = "none"
            self.set_status("idle", "Feed stopped")

    # ---------------------------------------------------------------- websockets
    async def broadcast(self, obj: dict) -> None:
        if not self.clients:
            return
        data = dumps(obj)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.pop(ws, None)

    async def send(self, c: Client, obj: dict) -> bool:
        try:
            await c.ws.send_text(dumps(obj))
            return True
        except Exception:
            self.clients.pop(c.ws, None)
            return False

    async def select(self, c: Client, sym: str, win: int, prof_min: int) -> None:
        if not self.engine:
            return
        c.sym, c.win, c.prof_min = sym, max(60, min(win, settings.history_s)), prof_min
        h = self.engine.history(sym, c.win, prof_min)
        if h is None:
            return
        c.seq = h["seq"]
        c.snap = h["snaps"][-1][0] if h["snaps"] else 0
        c.last_prof = time.time()
        await self.send(c, h)
        if settings.d30_selected and isinstance(self.feed, LiveFeed):
            st = self.engine.state(sym)
            if st:
                await self.feed.set_deep(st.info.key)

    async def tick_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                if not self.engine:
                    continue
                rows = self.engine.tick()
                alerts = self.alerts.drain()
                if self.clients:
                    await self.broadcast({"t": "scan", "f": FIELDS, "r": rows, "ts": int(time.time() * 1000),
                                          "n": self.engine.msg_count})
                    for a in alerts:
                        await self.broadcast({"t": "alert", "a": a})
            except Exception as e:  # noqa
                print("[tick] error:", repr(e))

    async def detail_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                if not self.engine:
                    continue
                for c in list(self.clients.values()):
                    if not c.sym:
                        continue
                    now = time.time()
                    want_prof = c.prof_min if now - c.last_prof >= 2.0 else None
                    u = self.engine.update(c.sym, c.seq, c.snap, want_prof)
                    if not u:
                        continue
                    c.seq = u["seq"]
                    if u["snap"]:
                        c.snap = u["snap"][0]
                    if want_prof is not None:
                        c.last_prof = now
                    await self.send(c, u)
            except Exception as e:  # noqa
                print("[detail] error:", repr(e))


hub = Hub()
IST = ZoneInfo("Asia/Kolkata")


async def restart_loop() -> None:
    """Exit once a day so the host (Render etc.) restarts us with fresh instruments / expiries."""
    try:
        hh, mm = [int(x) for x in settings.restart_at.split(":")]
    except Exception:
        return
    while True:
        now = datetime.now(IST)
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        print("[restart] daily restart for fresh instruments", flush=True)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.public and not settings.app_password:
        msg = ("REFUSING TO START: the server is reachable from other machines (HOST=%s) but APP_PASSWORD is empty. "
               "Set APP_PASSWORD (and keep it secret) - this app holds your Upstox token." % settings.host)
        print(msg, flush=True)
        raise RuntimeError(msg)
    try:
        hub.universe = await asyncio.get_running_loop().run_in_executor(None, load_universe)
        print(f"[universe] {len(hub.universe)} symbols ({sum(1 for s in hub.universe if s.source == 'EQ')} cash, "
              f"{sum(1 for s in hub.universe if s.source == 'FUT')} futures)")
    except Exception as e:  # noqa
        hub.universe_error = str(e)
        print("[universe] ERROR:", e)
    hub.engine = Engine(hub.universe, hub.alerts) if hub.universe else None
    hub.tasks = [asyncio.create_task(hub.tick_loop()), asyncio.create_task(hub.detail_loop())]
    if settings.restart_at:
        hub.tasks.append(asyncio.create_task(restart_loop()))
    mode = settings.autostart
    if mode == "auto":
        mode = "live" if auth.load_token() else "none"
    if hub.universe and mode in ("live", "demo"):
        await hub.start_feed(mode)
    yield
    for t in hub.tasks:
        t.cancel()
    await hub.stop_feed()


app = FastAPI(title="Upstox Order-Flow Dashboard", lifespan=lifespan)




def _client_ip(request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    if not settings.app_password or path in ("/healthz", "/login"):
        return await call_next(request)
    if security.valid_session(request.cookies.get(security.COOKIE)):
        return await call_next(request)
    if path.startswith("/api/") or path.startswith("/static/"):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@app.get("/healthz")
async def healthz():
    return {"ok": True, "mode": hub.mode, "state": hub.state}


@app.get("/login")
async def login_page():
    return HTMLResponse(security.LOGIN_HTML.replace("__ERR__", ""))


@app.post("/login")
async def login_submit(request: Request):
    ip = _client_ip(request)
    if security.locked_out(ip):
        return HTMLResponse(security.LOGIN_HTML.replace("__ERR__", "Too many attempts - wait 10 minutes."), status_code=429)
    form = (await request.body()).decode("utf-8", "ignore")
    from urllib.parse import parse_qs
    pw = (parse_qs(form).get("password") or [""])[0]
    if not settings.app_password or security.password_ok(pw):
        resp = RedirectResponse("/", status_code=303)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        resp.set_cookie(security.COOKIE, security.make_session(), max_age=settings.session_days * 86400,
                        httponly=True, samesite="lax", secure=secure)
        return resp
    security.note_failure(ip)
    await asyncio.sleep(1.0)
    return HTMLResponse(security.LOGIN_HTML.replace("__ERR__", "Wrong password."), status_code=401)


@app.post("/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(security.COOKIE)
    return resp

@app.get("/")
async def index():
    return FileResponse(settings.static_dir / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")


@app.get("/api/status")
async def api_status():
    return hub.status()


@app.get("/api/symbols")
async def api_symbols():
    return [{"sym": s.sym, "name": s.name, "kind": s.kind, "lot": s.lot, "tick": s.tick, "src": s.source,
             "expiry": s.expiry} for s in hub.universe]


@app.get("/api/rules")
async def api_rules():
    return hub.alerts.rules_public()


@app.post("/api/rules")
async def api_rules_save(request: Request):
    body = await request.json()
    hub.alerts.apply_user_rules(body.get("rules") or {}, save=True)
    return hub.alerts.rules_public()


@app.get("/api/alerts")
async def api_alerts(limit: int = 200):
    return list(hub.alerts.history)[-limit:]


@app.post("/api/token")
async def api_token(request: Request):
    body = await request.json()
    tok = (body.get("token") or "").strip()
    if len(tok) < 20:
        return JSONResponse({"ok": False, "error": "That does not look like an access token"}, status_code=400)
    auth.save_token(tok)
    await hub.start_feed("live")
    return {"ok": True}


@app.post("/api/feed")
async def api_feed(request: Request):
    body = await request.json()
    mode = body.get("mode", "none")
    if mode not in ("live", "demo", "none"):
        return JSONResponse({"ok": False}, status_code=400)
    await hub.start_feed(mode)
    return {"ok": True, "status": hub.status()}


@app.post("/api/telegram/test")
async def api_tg():
    return {"result": await asyncio.get_running_loop().run_in_executor(None, hub.alerts.test_telegram)}


@app.get("/auth/login")
async def auth_login():
    try:
        return RedirectResponse(auth.login_url())
    except Exception as e:  # noqa
        return JSONResponse({"error": str(e)}, status_code=400)


@app.get("/auth/callback")
async def auth_callback(code: str = "", error: str = ""):
    if not code:
        return JSONResponse({"error": error or "No code returned"}, status_code=400)
    try:
        await asyncio.get_running_loop().run_in_executor(None, auth.exchange_code, code)
    except Exception as e:  # noqa
        return JSONResponse({"error": str(e)}, status_code=400)
    await hub.start_feed("live")
    return RedirectResponse("/?login=ok")


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if settings.app_password and not security.valid_session(ws.cookies.get(security.COOKIE)):
        await ws.close(code=4401)
        return
    origin = ws.headers.get("origin")
    if origin and settings.app_password:
        host = ws.headers.get("host", "")
        if origin.split("://", 1)[-1].split("/")[0] != host:
            await ws.close(code=4403)          # blocks cross-site WebSocket hijacking
            return
    await ws.accept()
    c = Client(ws)
    hub.clients[ws] = c
    await hub.send(c, {"t": "hello", "s": hub.status(), "fields": FIELDS})
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            cmd = msg.get("cmd")
            if cmd == "select":
                await hub.select(c, msg.get("sym", ""), int(msg.get("win", 900)), int(msg.get("prof", 15)))
            elif cmd == "ping":
                await hub.send(c, {"t": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa
        print("[ws] closed:", repr(e))
    finally:
        hub.clients.pop(ws, None)
