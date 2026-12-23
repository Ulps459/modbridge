"""FastAPI application: overview, device view, register explorer, audit log.

Security:
- Requests are only accepted from private/loopback addresses (LAN only).
- Ingress mode (HA app): only the Supervisor (172.30.32.2) may connect, no own login
  (HA already authenticated the user); the HA user name comes from X-Remote-User-*
  headers, which the Supervisor sets and strips from incoming requests.
- With WEB_PASSWORD: login required for every /api route (signed session cookie,
  HttpOnly, SameSite=Strict). Without password the server binds to 127.0.0.1 only.
- State-changing requests must be JSON (blocks cross-site form posts).
- The HTML pages contain no data; everything comes from /api.
- All writes go through the write guard (source "web").
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from modbridge import __version__
from modbridge.common import format_validation_error
from modbridge.config import ConfigError, load_config
from modbridge.diagnostics import build_diagnostics
from modbridge.modbus.client import ModbusConnectionError, ModbusReadError
from modbridge.modbus.sunspec import field_unit
from modbridge.mqtt.discovery import point_warnings
from modbridge.mqtt.publisher import format_value
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, ProfileLibrary, load_profiles
from modbridge.profiles.model import DataType, Point, Profile
from modbridge.safety.write_guard import DeviceContext, PendingWrite, WriteGuard, WriteLock
from modbridge.scanner import DEFAULT_PORTS, DEFAULT_UNIT_IDS, ScanError, scan
from modbridge.web.explorer import ExplorerRequest, decode_table, read_registers
from modbridge.web.importapi import create_router

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "modbridge_session"
SESSION_SECONDS = 12 * 3600
SUPERVISOR_IP = "172.30.32.2"
PAGES = {
    "": "index.html",
    "scanner": "scanner.html",
    "import": "import.html",
    "device": "device.html",
    "explorer": "explorer.html",
    "audit": "audit.html",
    "help": "help.html",
    "setup": "setup.html",
    "settings": "settings.html",
    "login": "login.html",
}


@dataclass
class WebState:
    devices: dict[str, DeviceContext]
    guard: WriteGuard
    lock: WriteLock
    dry_run: bool
    audit_path: Path | None = None
    password: str | None = None
    mqtt_connected: Callable[[], bool] = lambda: False
    library: ProfileLibrary | None = None
    ingress: bool = False  # running as HA app behind ingress
    config_dir: Path | None = None  # for imported profiles and devices.yaml
    remove_device: Callable[[str], Awaitable[None]] | None = None  # stop a device at runtime
    # apply devices.yaml/profile changes to one device; returns a problem text or None
    sync_device: Callable[[str], Awaitable[str | None]] | None = None
    secret: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    def source_of(self, request: Request) -> str:
        """'web', or 'web (HA user)' behind ingress - for the audit log."""
        if self.ingress:
            user = request.headers.get("x-remote-user-display-name") or request.headers.get(
                "x-remote-user-name"
            )
            if user:
                return f"web ({user[:64]})"
        return "web"

    # --- sessions -----------------------------------------------------------------

    def make_session(self) -> str:
        expires = str(int(time.time()) + SESSION_SECONDS)
        sig = hmac.new(self.secret, expires.encode(), hashlib.sha256).hexdigest()
        return f"{expires}.{sig}"

    def valid_session(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        expires, sig = token.split(".", 1)
        expected = hmac.new(self.secret, expires.encode(), hashlib.sha256).hexdigest()
        return (
            hmac.compare_digest(sig, expected) and expires.isdigit() and int(expires) > time.time()
        )


# --- request models ---------------------------------------------------------------------


class LoginBody(BaseModel):
    password: str


class WriteBody(BaseModel):
    value: str | float | int | bool
    confirmed: bool = False


class LockBody(BaseModel):
    active: bool


class ScanBody(BaseModel):
    network: str
    ports: list[int] = list(DEFAULT_PORTS)
    unit_ids: list[int] = list(DEFAULT_UNIT_IDS)
    rtu: bool = True  # also try RTU over TCP where no unit answers Modbus TCP


# --- helpers ------------------------------------------------------------------------------


def _client_allowed(host: str | None) -> bool:
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def _sunspec_label(point: Point) -> str | None:
    if not point.is_sunspec:
        return None
    block = f"[{point.sunspec_index}]" if point.sunspec_index is not None else ""
    return f"{point.sunspec_model}{block}.{point.field}"


def _point_info(point: Point, value: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "id": point.id,
        "name": point.name,
        "name_en": point.name_en,  # shown instead when the web UI runs in English
        "register": point.register_type.value,
        "address": point.address,
        "type": point.type.value if point.type else None,
        "unit": field_unit(point),
        "access": point.access,
        "poll": point.poll,
        "todo": point.is_todo,
        "sunspec": _sunspec_label(point),
        "component": point.effective_ha_component(),
        "value": value if not isinstance(value, dict) else None,
        "display": None,
        "warnings": point_warnings(point, value),
    }
    if point.type is DataType.BITFIELD:
        bits = value if isinstance(value, dict) else {}
        info["bits"] = [
            {
                "id": b.id,
                "name": b.name,
                "name_en": b.name_en,
                "value": bits.get(b.id),
                "problem": b.device_class == "problem",
            }
            for b in (point.bits or {}).values()
        ]
    else:
        info["display"] = None if value is None else format_value(point, value)
    if point.options:
        keys = list(point.options)
        if point.write is not None and point.write.allowed is not None:
            keys = [k for k in keys if k in point.write.allowed]
        info["options"] = [{"value": k, "label": point.options[k]} for k in keys]
    w = point.write
    if point.is_writable:
        info["write"] = {
            "min": w.min if w else None,
            "max": w.max if w else None,
            "allowed": w.allowed if w else None,
            "confirm": bool(w and w.confirm),
            "rate_limit": w.rate_limit if w else None,
            "step": None if point.type is DataType.FLOAT32 else point.scale,
            "length": point.length,
        }
    return info


def _calculated_info(profile: Profile, values: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {**_point_info(c.as_point(), values.get(c.id)), "calculated": True, "formula": c.formula}
        for c in profile.calculated
    ]


def _pending_info(p: PendingWrite, now: float) -> dict[str, Any]:
    return {
        "id": p.id,
        "device": p.device,
        "point": p.point,
        "point_name": p.point_name,
        "value": p.value,
        "payload": p.payload,
        "source": p.source,
        "created": p.created,
        "expires_in": max(0, round(p.expires_at - now)),
    }


def read_audit(
    path: Path | None, limit: int = 200, device: str = "", point: str = ""
) -> list[dict[str, Any]]:
    """Newest entries first (current file plus the most recent rotated one)."""
    if path is None:
        return []
    lines: list[str] = []
    for f in (path.with_name(path.name + ".1"), path):
        if f.exists():
            lines.extend(f.read_text(encoding="utf-8", errors="replace").splitlines())
    entries = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if device and entry.get("device") != device:
            continue
        if point and entry.get("point") != point:
            continue
        entries.append(entry)
        if len(entries) >= limit:
            break
    return entries


# --- app --------------------------------------------------------------------------------------


def create_app(state: WebState) -> FastAPI:
    app = FastAPI(title="modbridge", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def lan_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        host = request.client.host if request.client else None
        allowed = host == SUPERVISOR_IP if state.ingress else _client_allowed(host)
        if not allowed:
            if state.ingress:
                log.warning("Web-Zugriff von %s abgelehnt (nur über HA-Ingress)", host)
                return JSONResponse({"detail": "Zugriff nur über Home Assistant"}, status_code=403)
            log.warning("Web-Zugriff von %s abgelehnt (nur LAN/localhost)", host)
            return JSONResponse({"detail": "Zugriff nur aus dem lokalen Netz"}, status_code=403)
        return await call_next(request)

    def require_login(request: Request) -> None:
        if state.ingress:
            return  # HA has authenticated the user
        if state.password and not state.valid_session(request.cookies.get(SESSION_COOKIE)):
            raise HTTPException(401, "Anmeldung erforderlich")

    async def require_json(request: Request) -> None:
        if request.method in ("POST", "PUT", "DELETE"):
            ctype = request.headers.get("content-type", "")
            if not ctype.startswith("application/json"):
                raise HTTPException(415, "Nur JSON-Anfragen erlaubt")

    auth = [Depends(require_json), Depends(require_login)]

    source = state.source_of

    # --- pages ---
    # version and content of the assets in their links: after an update - or a rebuild
    # with the same version number - the browser must not keep using its cached copies
    digest = hashlib.sha256()
    for asset in sorted(STATIC_DIR.glob("*")):
        if asset.suffix in (".js", ".css"):
            digest.update(asset.read_bytes())
    stamp = f"{__version__}-{digest.hexdigest()[:8]}"

    for route, filename in PAGES.items():

        def page(filename: str = filename) -> Response:
            html = (STATIC_DIR / filename).read_text(encoding="utf-8")
            html = html.replace('.css"', f'.css?v={stamp}"')
            html = html.replace('.js"', f'.js?v={stamp}"')
            return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})

        app.add_api_route(f"/{route}", page, methods=["GET"], include_in_schema=False)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # --- auth ---
    @app.get("/api/session")
    def session(request: Request) -> dict[str, Any]:
        if state.ingress:
            return {"password_required": False, "logged_in": True, "ingress": True}
        logged_in = not state.password or state.valid_session(request.cookies.get(SESSION_COOKIE))
        return {"password_required": bool(state.password), "logged_in": logged_in}

    @app.post("/api/login", dependencies=[Depends(require_json)])
    async def login(body: LoginBody, response: Response) -> dict[str, Any]:
        if not state.password:
            return {"ok": True}
        if not hmac.compare_digest(body.password.encode(), state.password.encode()):
            await asyncio.sleep(1.0)  # slows down guessing
            log.warning("Web-UI: fehlgeschlagene Anmeldung")
            raise HTTPException(401, "Passwort falsch")
        response.set_cookie(
            SESSION_COOKIE,
            state.make_session(),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return {"ok": True}

    @app.post("/api/logout", dependencies=[Depends(require_json)])
    def logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    # --- status / devices ---
    @app.get("/api/status", dependencies=auth)
    def status() -> dict[str, Any]:
        devices = []
        for dev_id, ctx in state.devices.items():
            cfg, prof = ctx.config, ctx.profile
            devices.append(
                {
                    "id": dev_id,
                    "name": cfg.name,
                    "profile": prof.id,
                    "manufacturer": prof.manufacturer,
                    "model": prof.model,
                    "host": cfg.host,
                    "port": ctx.client.port,
                    "unit_id": ctx.client.unit_id,
                    "framer": cfg.framer,
                    "write_enabled": cfg.write_enabled,
                    "online": bool(ctx.poller.online),
                    "diag": ctx.poller.diag.as_dict(),
                    "proxy": ctx.proxy.status() if ctx.proxy else None,
                    "points": len(prof.active_points),
                    "todo_points": len(prof.todo_points),
                    "watchdog": cfg.watchdog.model_dump() if cfg.watchdog else None,
                }
            )
        # devices in devices.yaml that are not running (added since start, switched off, broken)
        inactive = []
        if state.config_dir is not None:
            try:
                configured = load_config(state.config_dir / "devices.yaml").devices
            except ConfigError:
                configured = []
            inactive = [
                {
                    "id": d.id,
                    "name": d.name,
                    "profile": d.profile,
                    "host": d.host,
                    "port": d.port,
                    "unit_id": d.unit_id,
                    "framer": d.framer,
                    "enabled": d.enabled,
                }
                for d in configured
                if d.id not in state.devices
            ]
        return {
            "version": __version__,
            "inactive_devices": inactive,
            "dry_run": state.dry_run,
            "write_lock": state.lock.active,
            "mqtt_connected": state.mqtt_connected(),
            "pending": len(state.guard.list_pending()),
            "devices": devices,
        }

    @app.get("/api/diagnostics", dependencies=auth)
    def diagnostics() -> Response:
        """Download for bug reports; addresses, names and passwords are redacted."""
        data = build_diagnostics(status(), state.config_dir, state.library, state.ingress)
        name = f"modbridge-diagnose-{time.strftime('%Y-%m-%d')}.json"
        return Response(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            },
        )

    def _ctx(device_id: str) -> DeviceContext:
        ctx = state.devices.get(device_id)
        if ctx is None:
            raise HTTPException(404, f"Unbekanntes Gerät {device_id!r}")
        return ctx

    def _inactive_device(device_id: str) -> dict[str, Any]:
        """Device from devices.yaml that is not running: its points without values, so
        the registers can be prepared before the device is switched on."""
        unknown = HTTPException(404, f"Unbekanntes Gerät {device_id!r}")
        if state.config_dir is None:
            raise unknown
        try:
            configured = load_config(state.config_dir / "devices.yaml").devices
        except ConfigError as err:
            raise unknown from err
        cfg = next((d for d in configured if d.id == device_id), None)
        if cfg is None:
            raise unknown
        profile = load_profiles(
            [BUNDLED_PROFILE_DIR, state.config_dir / "profiles"], quiet=True
        ).get(cfg.profile)
        if profile is None:
            raise HTTPException(
                404, f"Profil {cfg.profile!r} von Gerät {device_id!r} fehlt oder ist fehlerhaft"
            )
        return {
            "id": device_id,
            "name": cfg.name,
            "profile": profile.id,
            "write_enabled": cfg.write_enabled,
            "online": False,
            "inactive": True,
            "enabled": cfg.enabled,
            "diag": {},
            "skipped": [],
            "unreadable": {},
            "points": [_point_info(p, None) for p in profile.points]
            + _calculated_info(profile, {}),
        }

    @app.get("/api/devices/{device_id}", dependencies=auth)
    def device(device_id: str) -> dict[str, Any]:
        ctx = state.devices.get(device_id)
        if ctx is None:
            return _inactive_device(device_id)
        values = ctx.poller.last_values
        return {
            "id": device_id,
            "name": ctx.config.name,
            "profile": ctx.profile.id,
            "write_enabled": ctx.config.write_enabled,
            "online": bool(ctx.poller.online),
            "inactive": False,
            "diag": ctx.poller.diag.as_dict(),
            "skipped": list(ctx.poller.skipped_points),
            "unreadable": dict(ctx.poller.diag.unreadable),
            "points": [_point_info(p, values.get(p.id)) for p in ctx.profile.points]
            + _calculated_info(ctx.profile, values),
        }

    @app.post("/api/devices/{device_id}/points/{point_id}/write", dependencies=auth)
    async def write(
        device_id: str, point_id: str, body: WriteBody, request: Request
    ) -> dict[str, Any]:
        _ctx(device_id)
        result = await state.guard.write(
            device_id, point_id, body.value, source=source(request), confirmed=body.confirmed
        )
        return {"device": device_id, "point": point_id, **result.as_payload()}

    # --- write lock / pending ---
    @app.post("/api/write_lock", dependencies=auth)
    def write_lock(body: LockBody, request: Request) -> dict[str, Any]:
        state.lock.set(body.active, source=source(request))
        return {"write_lock": state.lock.active}

    @app.get("/api/pending", dependencies=auth)
    def pending() -> list[dict[str, Any]]:
        now = state.guard.clock()
        return [_pending_info(p, now) for p in state.guard.list_pending()]

    @app.post("/api/pending/{pending_id}/approve", dependencies=auth)
    async def approve(pending_id: str, request: Request) -> dict[str, Any]:
        result = await state.guard.approve(pending_id, source=source(request))
        return {"device": result.device, "point": result.point, **result.as_payload()}

    @app.post("/api/pending/{pending_id}/reject", dependencies=auth)
    def reject(pending_id: str, request: Request) -> dict[str, Any]:
        result = state.guard.reject(pending_id, source=source(request))
        return {"device": result.device, "point": result.point, **result.as_payload()}

    # --- explorer (read only) ---
    @app.post("/api/explorer/read", dependencies=auth)
    async def explorer(request: Request) -> dict[str, Any]:
        try:
            req = ExplorerRequest.model_validate(await request.json())
        except ValidationError as err:
            raise HTTPException(422, "Eingabe ungültig:\n" + format_validation_error(err)) from err
        except ValueError as err:
            raise HTTPException(422, "Eingabe ungültig") from err
        # reuse the connection of a configured device -> no parallel requests to it
        client, device_id = None, None
        for dev_id, ctx in state.devices.items():
            c = ctx.client
            if (c.host, c.port, c.unit_id) == (req.host, req.port, req.unit_id):
                client, device_id = c, dev_id
                break
        try:
            info: dict[str, Any] = {}
            values = await read_registers(req, client, info)
        except ModbusReadError as err:
            raise HTTPException(
                502,
                f"Gerät antwortet mit Modbus-Exception {err.exception_code}",
                headers={"X-Modbridge-Slow-Start": "1"} if info.get("slow_start") else None,
            ) from err
        except ModbusConnectionError as err:
            raise HTTPException(502, f"Keine Verbindung: {err}") from err
        log.info(
            "Explorer: %s:%d Unit %d %s %d..%d gelesen",
            req.host,
            req.port,
            req.unit_id,
            req.register_type.value,
            req.start,
            req.start + req.count - 1,
        )
        return {
            "request": req.model_dump(mode="json", by_alias=True),
            "device": device_id,
            "rows": decode_table(req.register_type, req.start, values),
            **info,
        }

    # --- scanner (read only) ---
    scan_lock = asyncio.Lock()

    @app.post("/api/scanner", dependencies=auth)
    async def scanner(body: ScanBody) -> dict[str, Any]:
        if scan_lock.locked():
            raise HTTPException(409, "Es läuft bereits ein Scan")
        async with scan_lock:
            try:
                results = await scan(
                    body.network, body.ports, body.unit_ids, state.library, rtu=body.rtu
                )
            except ScanError as err:
                raise HTTPException(422, str(err)) from err
        configured = {(c.client.host, c.client.port) for c in state.devices.values()}
        return {
            "network": body.network,
            "results": [
                {**r.as_dict(), "configured": (r.host, r.port) in configured} for r in results
            ],
        }

    # --- import of register lists, adding devices ---
    app.include_router(create_router(state), dependencies=auth)

    # --- audit ---
    @app.get("/api/audit", dependencies=auth)
    def audit(limit: int = 200, device: str = "", point: str = "") -> list[dict[str, Any]]:
        return read_audit(state.audit_path, max(1, min(limit, 2000)), device, point)

    return app


# --- server ----------------------------------------------------------------------------------


class _Server(uvicorn.Server):
    """uvicorn without its own signal handling - modbridge decides when to stop."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def bind_socket(host: str, port: int) -> socket.socket:
    """Bind exclusively (no SO_REUSEADDR), so a busy port fails loudly also on Windows."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    sock.listen(64)
    sock.setblocking(False)
    return sock


async def serve_web(state: WebState, host: str, port: int, stop: asyncio.Event) -> None:
    try:
        sock = bind_socket(host, port)
    except OSError as err:
        log.error(
            "Web-UI kann %s:%d nicht öffnen (%s) – Gateway läuft ohne Web-UI weiter",
            host,
            port,
            err,
        )
        return
    config = uvicorn.Config(
        create_app(state), log_level="warning", lifespan="off", access_log=False
    )
    server = _Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    if state.ingress:
        log.info("Web-UI über Home-Assistant-Ingress (Port %d, nur Supervisor)", port)
    else:
        log.info(
            "Web-UI: http://%s:%d/%s",
            "127.0.0.1" if host in ("0.0.0.0", "") else host,
            port,
            "" if state.password else "  (ohne Passwort, nur lokal)",
        )
    try:
        await stop.wait()
    finally:
        server.should_exit = True
        with contextlib.suppress(asyncio.CancelledError):
            await task
        sock.close()
