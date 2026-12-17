import asyncio
import hmac
import json
import logging
import os
import secrets
import sys
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import vision
from roaster import generate_roast

from dotenv import load_dotenv
load_dotenv()

logger = logging.getLogger("sentry")

VERSION = "2.0.0"

BASE_DIR = Path(__file__).resolve().parent

SESSION_COOKIE = "sentry_session"
SESSION_TTL_SECONDS = 12 * 3600
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 60


class State(str, Enum):
    DISARMED = "disarmed"
    IDLE = "idle"
    SCANNING = "scanning"
    UNKNOWN_ALERT = "unknown_alert"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    host: str = "127.0.0.1"  # set SENTRY_HOST=0.0.0.0 for LAN phone access
    port: int = 8000
    auth_token: str = ""
    token_is_ephemeral: bool = True
    camera_index: int = 0
    cooldown_seconds: float = 15.0
    trusted_faces_dir: str = str(BASE_DIR / "trusted_faces")
    captures_dir: str = str(BASE_DIR / "captures")
    alerts_log: str = str(BASE_DIR / "captures" / "alerts.jsonl")
    save_captures: bool = False  # opt-in: write snapshots to disk locally
    discord_webhook_url: str = ""  # empty = Discord fully disabled
    discord_send_photos: bool = False  # opt-in: attach snapshots to Discord

    @classmethod
    def from_env(cls) -> "Config":
        def env(*names: str, default: str = "") -> str:
            for name in names:
                value = os.environ.get(name)
                if value is not None and value.strip():
                    return value.strip()
            return default

        token = env("SENTRY_AUTH_TOKEN")
        ephemeral = not token
        if ephemeral:
            token = secrets.token_urlsafe(32)
        return cls(
            host=env("SENTRY_HOST", default="127.0.0.1"),
            port=int(env("SENTRY_PORT", default="8000")),
            auth_token=token,
            token_is_ephemeral=ephemeral,
            camera_index=int(env("SENTRY_CAMERA_INDEX", "CAMERA_INDEX", default="0")),
            cooldown_seconds=float(env("SENTRY_COOLDOWN_SECONDS", "COOLDOWN_SECONDS", default="15")),
            trusted_faces_dir=env("SENTRY_TRUSTED_FACES_DIR", default=str(BASE_DIR / "trusted_faces")),
            captures_dir=env("SENTRY_CAPTURES_DIR", default=str(BASE_DIR / "captures")),
            alerts_log=env("SENTRY_ALERTS_LOG", default=str(BASE_DIR / "captures" / "alerts.jsonl")),
            save_captures=_env_bool("SENTRY_SAVE_CAPTURES", False),
            discord_webhook_url=env("SENTRY_DISCORD_WEBHOOK_URL", "DISCORD_WEBHOOK_URL"),
            discord_send_photos=_env_bool("SENTRY_DISCORD_SEND_PHOTOS", False),
        )


def log_alert(path: str, entry: dict) -> None:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except Exception:
        logger.exception("failed to write alert log")


def tail_alerts(path: str, limit: int = 100) -> list:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:  # skip a half-written line
            continue
    return out


async def send_discord(webhook_url: str, send_photos: bool, text: str,
                       photo_jpeg: bytes | None = None) -> bool:
    if not webhook_url:
        return False
    photo = photo_jpeg if send_photos else None
    client = httpx.AsyncClient(timeout=10.0)
    try:
        if photo is None:
            resp = await client.post(webhook_url, json={"content": text})
        else:
            resp = await client.post(
                webhook_url,
                data={"payload_json": json.dumps({"content": text})},
                files={"file": ("snapshot.jpg", photo, "image/jpeg")},
            )
        if not 200 <= resp.status_code < 300:
            logger.warning("Discord webhook returned HTTP %s", resp.status_code)
            return False
        return True
    except Exception:
        logger.exception("Discord dispatch failed")
        return False
    finally:
        await client.aclose()


def new_session(sessions: dict) -> str:
    sid = secrets.token_urlsafe(32)
    sessions[sid] = time.time() + SESSION_TTL_SECONDS
    return sid


def session_ok(sessions: dict, sid: str | None) -> bool:
    expiry = sessions.get(sid) if sid else None
    if expiry is None:
        return False
    if expiry < time.time():
        del sessions[sid]
        return False
    return True


def login_allowed(failures: dict, client: str) -> bool:
    now = time.time()
    recent = failures[client]
    while recent and recent[0] < now - LOGIN_WINDOW_SECONDS:
        recent.popleft()
    return len(recent) < LOGIN_MAX_FAILURES


async def broadcast(sockets: set, message: dict) -> None:
    dead = []
    for ws in list(sockets):
        try:
            await ws.send_json(message)
        except Exception:
            dead.append(ws)
    for ws in dead:
        sockets.discard(ws)


class Sentry:

    def __init__(self, config: Config, pipeline, sockets: set):
        self.config = config
        self.pipeline = pipeline
        self.sockets = sockets
        self.armed = False
        self.state = State.DISARMED
        self.last_alert_at = None
        self.last_face_kind = None
        self.monitor_task = None

    async def set_armed(self, armed: bool) -> None:
        self.armed = armed
        if not armed:
            self.last_alert_at = None
        logger.info("sentry %s", "armed" if armed else "disarmed")
        await self.set_state(State.IDLE if armed else State.DISARMED)

    async def set_state(self, state: State) -> None:
        self.state = state
        await broadcast(self.sockets, {"type": "state", "state": state})

    async def start(self) -> None:
        try:
            await self.pipeline.start()
        except Exception:
            logger.exception("camera pipeline failed to start; running without it")
            self.pipeline = None
        if self.pipeline is not None:
            self.monitor_task = asyncio.create_task(self.monitor())

    async def stop(self) -> None:
        if self.monitor_task:
            self.monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.monitor_task
        if self.pipeline is not None:
            with suppress(Exception):
                await self.pipeline.stop()

    async def monitor(self) -> None:
        try:
            async for event in self.pipeline.events():
                await self.handle_event(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("vision pipeline crashed; monitor stopped")

    async def handle_event(self, event: vision.VisionEvent) -> None:
        if not self.armed:
            return
        if event.kind == "face_detected":
            await self.set_state(State.SCANNING)
            return
        if event.kind == "trusted_face":
            self.last_face_kind = "trusted"
            await self.set_state(State.IDLE)
            return
        if event.kind != "unknown_face":
            logger.warning("ignoring unrecognized vision event kind %r", event.kind)
            return

        self.last_face_kind = "unknown"
        now = time.monotonic()
        if (self.last_alert_at is not None
                and now - self.last_alert_at < self.config.cooldown_seconds):
            logger.info("unknown face inside cooldown; not alerting again")
            return
        self.last_alert_at = now
        await self.set_state(State.UNKNOWN_ALERT)

        roast = await generate_roast()
        if self.last_face_kind != "unknown":
            logger.info("trusted face seen while roasting; dropping alert")
            return
        await broadcast(self.sockets, {"type": "roast", "text": roast})

        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        detail = (event.detail or "unknown_face")[:100]
        log_alert(self.config.alerts_log, {"ts": timestamp, "kind": "unknown_face",
                                           "detail": detail, "roast": roast})
        if self.config.save_captures and event.snapshot_jpeg:
            self.save_capture(event.snapshot_jpeg)
        await send_discord(
            self.config.discord_webhook_url, self.config.discord_send_photos,
            f"SENTRY alert ({timestamp}): unrecognized person detected. {roast}",
            photo_jpeg=event.snapshot_jpeg,
        )
        logger.info("unknown-face alert handled (detail=%s)", detail)

    def save_capture(self, jpeg: bytes) -> None:
        try:
            outdir = Path(self.config.captures_dir)
            outdir.mkdir(parents=True, exist_ok=True)
            name = "capture-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".jpg"
            (outdir / name).write_bytes(jpeg)
            logger.info("snapshot saved locally to %s", name)
        except Exception:
            logger.exception("failed to save snapshot locally")


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()
    pipeline = vision.VisionPipeline(
    camera_index=config.camera_index,
    trusted_faces_dir=config.trusted_faces_dir,
    poll_seconds=0.15,
    match_tolerance=0.6,
    )
    sentry = Sentry(config, pipeline, sockets=set())
    sessions = {}
    failures = defaultdict(deque)

    def token_ok(candidate: str | None) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(candidate, config.auth_token)

    def request_authed(request: Request) -> bool:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer ") and token_ok(auth[7:].strip()):
            return True
        return session_ok(sessions, request.cookies.get(SESSION_COOKIE))

    async def require_api_auth(request: Request) -> None:
        if not request_authed(request):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="invalid or missing credentials")

    def page_or_login(request: Request) -> RedirectResponse | None:
        if request_authed(request):
            return None
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await sentry.start()
        yield
        await sentry.stop()

    app = FastAPI(title="SENTRY", version=VERSION, lifespan=lifespan)
    app.state.sentry = sentry
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    def render_login(error: str = "") -> HTMLResponse:
        html = (BASE_DIR / "templates" / "login.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("{error}", error))

    @app.get("/login", response_class=HTMLResponse)
    async def login_page():
        return render_login()

    @app.post("/login")
    async def login_submit(request: Request):
        client = request.client.host if request.client else "unknown"
        if not login_allowed(failures, client):
            return render_login("Too many attempts. Wait a minute and try again.")
        token = ""
        ctype = request.headers.get("content-type", "")
        if "application/json" in ctype:
            try:
                body = await request.json()
            except (json.JSONDecodeError, UnicodeDecodeError):
                body = None
            token = str(body.get("token", "")) if isinstance(body, dict) else ""
        else:
            form = await request.form()
            token = str(form.get("token", ""))
        if not token_ok(token):
            failures[client].append(time.time())
            logger.warning("failed login attempt from %s", client)
            return render_login("Wrong token.")
        sid = new_session(sessions)
        secure = request.url.scheme == "https"
        if "application/json" in ctype:
            resp: Response = JSONResponse({"ok": True})
        else:
            resp = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        resp.set_cookie(SESSION_COOKIE, sid, max_age=SESSION_TTL_SECONDS,
                        httponly=True, samesite="strict", secure=secure)
        logger.info("login success from %s", client)
        return resp

    @app.post("/api/logout")
    async def api_logout(request: Request):
        sessions.pop(request.cookies.get(SESSION_COOKIE), None)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        redirect = page_or_login(request)
        if redirect:
            return redirect
        return HTMLResponse((BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8"))

    @app.get("/dashboard", response_class=HTMLResponse)
    async def dashboard(request: Request):
        redirect = page_or_login(request)
        if redirect:
            return redirect
        return HTMLResponse((BASE_DIR / "templates" / "dashboard.html").read_text(encoding="utf-8"))

    @app.get("/api/status")
    async def api_status(_: None = Depends(require_api_auth)):
        return {
            "armed": sentry.armed,
            "state": sentry.state,
            "discord_enabled": bool(config.discord_webhook_url),
            "discord_photos_opt_in": bool(config.discord_send_photos),
            "save_captures": bool(config.save_captures),
            "cooldown_seconds": config.cooldown_seconds,
            "vision_pipeline": type(sentry.pipeline).__name__ if sentry.pipeline else None,
            "version": VERSION,
        }

    @app.post("/api/arm")
    async def api_arm(_: None = Depends(require_api_auth)):
        await sentry.set_armed(True)
        return {"armed": True, "state": sentry.state}

    @app.post("/api/disarm")
    async def api_disarm(_: None = Depends(require_api_auth)):
        await sentry.set_armed(False)
        return {"armed": False, "state": sentry.state}

    @app.get("/feed")
    async def feed(_: None = Depends(require_api_auth)):
        async def frames():
            while True:
                jpeg = pipeline.latest_annotated_jpeg()
                if jpeg is None:
                    await asyncio.sleep(0.5)
                    continue
                yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                       + jpeg + b"\r\n")
                await asyncio.sleep(0.2)
        return StreamingResponse(
            frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/alerts")
    async def api_alerts(_: None = Depends(require_api_auth)):
        return {"alerts": tail_alerts(config.alerts_log)}

    @app.post("/api/config")
    async def api_config(request: Request, _: None = Depends(require_api_auth)):
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="JSON body required")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON object required")
        updated = {}
        if "cooldown_seconds" in body:
            try:
                value = float(body["cooldown_seconds"])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="cooldown_seconds must be a number")
            if not 1 <= value <= 3600:
                raise HTTPException(status_code=400, detail="cooldown_seconds must be 1..3600")
            config.cooldown_seconds = value
            updated["cooldown_seconds"] = value
        if "sensitivity" in body:
            setter = getattr(sentry.pipeline, "set_sensitivity", None)
            if callable(setter):
                try:
                    setter(int(body["sensitivity"]))
                    updated["sensitivity"] = int(body["sensitivity"])
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="sensitivity must be an integer")
            else:
                updated["sensitivity"] = "unsupported_by_pipeline"
        return {"ok": True, "updated": updated}

    @app.post("/api/test/alert")
    async def api_test_alert(_: None = Depends(require_api_auth)):
        await sentry.handle_event(vision.VisionEvent(kind="unknown_face",
                                                     detail="manual_test"))
        return {"ok": True, "state": sentry.state}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        authed = False
        auth = websocket.headers.get("authorization", "")
        if auth.lower().startswith("bearer ") and token_ok(auth[7:].strip()):
            authed = True
        elif session_ok(sessions, websocket.cookies.get(SESSION_COOKIE)):
            authed = True
        if not authed:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        sentry.sockets.add(websocket)
        try:
            await websocket.send_json({"type": "state", "state": sentry.state})
            while True:
                try:
                    message = await websocket.receive_json()
                except ValueError:
                    continue
                mtype = message.get("type") if isinstance(message, dict) else None
                if mtype == "arm":
                    await sentry.set_armed(True)
                elif mtype == "disarm":
                    await sentry.set_armed(False)
                elif mtype == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        finally:
            sentry.sockets.discard(websocket)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        return JSONResponse({"detail": "not found"}, status_code=404)

    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    if config.token_is_ephemeral:
        print(f"SENTRY_AUTH_TOKEN not set; one-time token for this run: "
              f"{config.auth_token}", file=sys.stderr)
    if config.host != "127.0.0.1":
        print(f"warning: listening on {config.host} (beyond localhost)",
              file=sys.stderr)
    import uvicorn
    uvicorn.run(create_app(config), host=config.host, port=config.port)


if __name__ == "__main__":
    main()
