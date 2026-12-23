"""Web API for importing register lists and adding devices.

    GET  api/profiles          profiles (bundled + own), for selection lists
    POST api/import/upload     {filename, data: base64}  -> token, sheets, first sheet
    POST api/import/sheet      {token, sheet}            -> header guess, mapping, rows
    POST api/import/preview    {token, sheet, settings}  -> row results + YAML
    POST api/import/probe      {..., host, port, unit_id, framer?}  read some points, save nothing
    POST api/import/save       {..., overwrite}          -> /config/profiles/<id>.yaml
    POST api/devices/add       {id, name, profile, host, port?, unit_id?, framer?}
    POST api/devices/update    {id, name?, profile?, host?, port?, unit_id?, enabled?}
    POST api/devices/remove    {id}
    GET  api/profiles/<id>     profile as written in its file (points as plain data)
    POST api/profiles/<id>/points  {point_id?, point?}  add, change or delete one point
    GET  api/profiles/<id>/export  the profile file as download (for sharing)
    POST api/profiles/upload   {filename, data: base64, overwrite?}  take over a profile file
    POST api/devices/<id>/probe  {point}  read one point as entered, before it is saved

Uploaded tables are kept in memory for a short time (MAX_UPLOADS, UPLOAD_TTL).
New devices are never write-enabled. Added, changed and removed devices take effect
right away (state.sync_device / state.remove_device); without these callbacks (tests)
a restart is needed.

Changed points are saved to /config/profiles/<id>.yaml. For a bundled profile this
creates an own copy that overrides it. All devices using the profile are reloaded.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError

from modbridge import importer
from modbridge.backup import (
    MAX_BACKUP_BYTES,
    BackupError,
    check_backup,
    make_backup,
    restore_backup,
)
from modbridge.common import format_validation_error
from modbridge.config import (
    SLUG_PATTERN,
    ConfigError,
    append_device,
    load_config,
    remove_device,
    set_write_enabled,
    update_device,
)
from modbridge.modbus.client import DeviceClient, ModbusConnectionError, ModbusReadError
from modbridge.modbus.codec import CodecError, decode_point
from modbridge.modbus.planner import ReadBlock
from modbridge.mqtt.discovery import device_class_problem
from modbridge.mqtt.publisher import format_value
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, ProfileLibrary, load_profiles
from modbridge.profiles.model import DataType, Point, Profile, ProfileDefaults, ProfileFile

if TYPE_CHECKING:
    from modbridge.web.app import WebState

log = logging.getLogger(__name__)

MAX_UPLOADS = 5
UPLOAD_TTL = 3600.0
PREVIEW_ROWS = 40
MAX_B64 = importer.MAX_FILE_BYTES * 4 // 3 + 16
MAX_PROFILE_BYTES = 1_000_000
PROBE_POINTS = 8  # points read by the live check of the setup assistant
PROBE_SHIFTS = (-1, 0, 1)
# what decides how a point is read and shown - the rest of the dialog does not matter here
PROBE_FIELDS = (
    "register",
    "address",
    "type",
    "length",
    "scale",
    "offset",
    "unit",
    "precision",
    "options",
    "bits",
)


@dataclass
class _Upload:
    filename: str
    sheets: dict[str, list[list[str]]]
    created: float = field(default_factory=time.monotonic)


class UploadBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    data: str = Field(min_length=1, max_length=MAX_B64)


class SheetBody(BaseModel):
    token: str
    sheet: str


class PreviewBody(SheetBody):
    settings: importer.ImportSettings


class SaveBody(PreviewBody):
    overwrite: bool = False


class ImportProbeBody(PreviewBody):
    """Live check before saving: read some points of the list from a device."""

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    unit_id: int = Field(ge=0, le=255)
    framer: Literal["tcp", "rtu"] = "tcp"


class AddDeviceBody(BaseModel):
    id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    profile: str = Field(min_length=1, max_length=60)
    host: str = Field(min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    unit_id: int | None = Field(default=None, ge=0, le=255)
    framer: Literal["tcp", "rtu"] | None = None


class UpdateDeviceBody(BaseModel):
    """Fields left out (or null) stay as they are."""

    id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=40)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    profile: str | None = Field(default=None, min_length=1, max_length=60)
    host: str | None = Field(default=None, min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    unit_id: int | None = Field(default=None, ge=0, le=255)
    framer: Literal["tcp", "rtu"] | None = None
    enabled: bool | None = None


class WriteEnabledBody(BaseModel):
    """Enabling needs `confirm` - the web UI sets it only after the warning was accepted."""

    id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=40)
    enabled: bool
    confirm: bool = False


class PointBody(BaseModel):
    """point_id null = new point; point null = delete point_id.

    `point` holds the fields to set; a field with value null is removed (back to its
    default). Fields not mentioned keep their value (e.g. bits, options).
    """

    point_id: str | None = Field(default=None, pattern=SLUG_PATTERN, max_length=60)
    point: dict[str, Any] | None = None
    calculated: bool = False  # the entry is a calculated point (profile key `calculated`)


class ProfileUploadBody(BaseModel):
    filename: str = Field(default="", max_length=200)
    data: str = Field(max_length=MAX_PROFILE_BYTES * 4 // 3 + 16)
    overwrite: bool = False


class CreateProfileBody(BaseModel):
    """A profile without points - the points are added on the device page."""

    id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=60)
    manufacturer: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=80)
    port: int = Field(default=502, ge=1, le=65535)
    unit_id: int = Field(default=1, ge=0, le=255)
    address_base: Literal[0, 1] = 0
    byte_order: Literal["big", "little"] = "big"
    word_order: Literal["big", "little"] = "big"


class ProbeBody(BaseModel):
    """Live check: read some points of a profile from a device that is not configured yet."""

    profile: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=60)
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    unit_id: int = Field(ge=0, le=255)
    framer: Literal["tcp", "rtu"] = "tcp"


class ProbePointBody(BaseModel):
    """One point as entered in the dialog of the device page - read once, nothing is saved."""

    point: dict[str, Any]


class AddressBaseBody(BaseModel):
    address_base: Literal[0, 1]


class RestoreBody(BaseModel):
    """`confirm` false: only check the backup and say what it contains."""

    data: str = Field(max_length=MAX_BACKUP_BYTES * 4 // 3 + 16)
    confirm: bool = False


class RemoveDeviceBody(BaseModel):
    id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=40)


def _sheet_info(rows: list[list[str]]) -> dict[str, Any]:
    header = importer.detect_header(rows)
    width = max((len(r) for r in rows[: header + PREVIEW_ROWS]), default=0)
    return {
        "header_row": header,
        "mapping": importer.suggest_mapping(rows[header] if rows else []),
        "rows": [r + [""] * (width - len(r)) for r in rows[: header + PREVIEW_ROWS]],
        "total_rows": len(rows),
        "width": width,
    }


def _probe_text(point: Point, defaults: ProfileDefaults, data: list[Any]) -> str:
    """Value of a point as shown in the live check."""
    value = decode_point(point, defaults, data)
    if isinstance(value, dict):  # bitfield: the bits that are set
        return ", ".join(bit for bit, on in value.items() if on) or "–"
    text = format_value(point, value)
    return f"{text} {point.unit}" if point.unit and not isinstance(value, (bool, str)) else text


def create_router(state: WebState) -> APIRouter:
    router = APIRouter()
    uploads: dict[str, _Upload] = {}

    def library() -> ProfileLibrary:
        dirs = [BUNDLED_PROFILE_DIR]
        if state.config_dir is not None:
            dirs.append(state.config_dir / "profiles")
        return load_profiles(dirs, quiet=True)

    def get_upload(token: str) -> _Upload:
        up = uploads.get(token)
        if up is None or time.monotonic() - up.created > UPLOAD_TTL:
            uploads.pop(token, None)
            raise HTTPException(410, "Upload abgelaufen – Datei bitte erneut hochladen")
        return up

    def get_rows(body: SheetBody) -> tuple[_Upload, list[list[str]]]:
        up = get_upload(body.token)
        if body.sheet not in up.sheets:
            raise HTTPException(422, f"Tabellenblatt {body.sheet!r} nicht gefunden")
        return up, up.sheets[body.sheet]

    def need_config_dir() -> Path:
        if state.config_dir is None:
            raise HTTPException(409, "Kein Konfigurationsordner – Speichern nicht möglich")
        return state.config_dir

    @router.get("/api/profiles")
    def profiles() -> list[dict[str, Any]]:
        lib = library()
        own = (state.config_dir / "profiles").resolve() if state.config_dir else None
        result = []
        for pid, prof in sorted(lib.profiles.items()):
            source = lib.sources.get(pid)
            result.append(
                {
                    "id": pid,
                    "manufacturer": prof.manufacturer,
                    "model": prof.model,
                    "port": prof.defaults.port,
                    "unit_id": prof.defaults.unit_id,
                    "points": sum(1 for p in prof.points if not p.is_todo),
                    "todo": len(prof.todo_points),
                    "own": bool(own and source and source.resolve().parent == own),
                }
            )
        return result

    @router.post("/api/import/upload")
    def upload(body: UploadBody) -> dict[str, Any]:
        try:
            data = base64.b64decode(body.data, validate=True)
        except (binascii.Error, ValueError) as err:
            raise HTTPException(422, "Datei nicht lesbar (Übertragung)") from err
        try:
            sheets = importer.read_table(body.filename, data)
        except importer.ImportProblem as err:
            raise HTTPException(422, str(err)) from err
        # keep only the newest uploads
        for tok in sorted(uploads, key=lambda t: uploads[t].created)[
            : max(0, len(uploads) - MAX_UPLOADS + 1)
        ]:
            del uploads[tok]
        token = secrets.token_urlsafe(16)
        uploads[token] = _Upload(Path(body.filename).name, sheets)
        first = next(iter(sheets))
        log.info("Import: %s hochgeladen (%d Tabellenblatt/-blätter)", body.filename, len(sheets))
        return {
            "token": token,
            "filename": Path(body.filename).name,
            "sheets": list(sheets),
            "sheet": first,
            "fields": importer.FIELD_LABELS,
            **_sheet_info(sheets[first]),
        }

    @router.post("/api/import/sheet")
    def sheet(body: SheetBody) -> dict[str, Any]:
        _, rows = get_rows(body)
        return {"sheet": body.sheet, **_sheet_info(rows)}

    def run(body: PreviewBody) -> tuple[_Upload, importer.ImportResult]:
        up, rows = get_rows(body)
        if body.settings.header_row >= len(rows):
            raise HTTPException(422, "Kopfzeile liegt hinter dem Tabellenende")
        return up, importer.build_profile(rows, body.settings)

    @router.post("/api/import/preview")
    def preview(body: PreviewBody) -> dict[str, Any]:
        up, res = run(body)
        exists = bool(
            state.config_dir
            and (state.config_dir / "profiles" / f"{body.settings.profile_id}.yaml").exists()
        )
        return {
            "counts": res.counts,
            "errors": res.errors,
            "rows": [
                {"row": r.row, "status": r.status, "messages": r.messages, "point": r.point}
                for r in res.rows
            ],
            "yaml": importer.profile_yaml(res.profile, up.filename) if res.profile else None,
            "exists": exists,
            "bundled": body.settings.profile_id
            in {p.stem for p in BUNDLED_PROFILE_DIR.glob("*.yaml")},
        }

    @router.post("/api/import/save")
    async def save(body: SaveBody) -> dict[str, Any]:
        cdir = need_config_dir()
        up, res = run(body)
        if res.profile is None:
            raise HTTPException(422, "; ".join(res.errors) or "Kein gültiges Profil")
        try:
            path = importer.save_profile(
                res.profile, up.filename, cdir / "profiles", body.overwrite
            )
        except importer.ImportProblem as err:
            raise HTTPException(409, str(err)) from err
        log.info("Import: Profil %s gespeichert (%d Punkte)", path.name, len(res.profile["points"]))
        # devices that already use this profile get it right away
        devices = users_of(res.profile["id"])
        problems = {}
        if state.sync_device is not None:
            for device_id in devices:
                if problem := await state.sync_device(device_id):
                    problems[device_id] = problem
        return {
            "ok": True,
            "profile": res.profile["id"],
            "file": str(path.name),
            "points": len(res.profile["points"]),
            "devices": devices,
            "problems": problems,
        }

    @router.post("/api/devices/add")
    async def add_device(body: AddDeviceBody) -> dict[str, Any]:
        cdir = need_config_dir()
        if library().get(body.profile) is None:
            raise HTTPException(422, f"Profil {body.profile!r} nicht gefunden")
        entry: dict[str, Any] = {
            "id": body.id,
            "name": body.name,
            "profile": body.profile,
            "host": body.host,
        }
        if body.port is not None:
            entry["port"] = body.port
        if body.unit_id is not None:
            entry["unit_id"] = body.unit_id
        if body.framer == "rtu":
            entry["framer"] = "rtu"
        try:
            append_device(cdir / "devices.yaml", entry)
        except ConfigError as err:
            raise HTTPException(422, str(err)) from err
        except FileNotFoundError as err:
            raise HTTPException(409, "devices.yaml fehlt im Konfigurationsordner") from err
        except ValidationError as err:  # pragma: no cover - defensive
            raise HTTPException(422, format_validation_error(err)) from err
        log.info("Gerät %r (%s, %s) in devices.yaml eingetragen", body.id, body.profile, body.host)
        return await applied(body.id)

    async def applied(device_id: str) -> dict[str, Any]:
        """Make a change of devices.yaml effective for one device."""
        if state.sync_device is None:
            return {"ok": True, "restart_needed": True}
        problem = await state.sync_device(device_id)
        return {"ok": True, "restart_needed": False, "problem": problem}

    @router.post("/api/devices/update")
    async def update_device_route(body: UpdateDeviceBody) -> dict[str, Any]:
        cdir = need_config_dir()
        changes = body.model_dump(exclude={"id"}, exclude_none=True)
        if not changes:
            raise HTTPException(422, "Keine Änderung angegeben")
        if "profile" in changes and library().get(changes["profile"]) is None:
            raise HTTPException(422, f"Profil {changes['profile']!r} nicht gefunden")
        try:
            update_device(cdir / "devices.yaml", body.id, changes)
        except ConfigError as err:
            raise HTTPException(422, str(err)) from err
        except FileNotFoundError as err:
            raise HTTPException(409, "devices.yaml fehlt im Konfigurationsordner") from err
        log.info("Gerät %r geändert: %s", body.id, ", ".join(sorted(changes)))
        return await applied(body.id)

    @router.post("/api/devices/write_enabled")
    async def write_enabled_route(body: WriteEnabledBody, request: Request) -> dict[str, Any]:
        cdir = need_config_dir()
        if body.enabled and not body.confirm:
            raise HTTPException(422, "Schreiben freigeben nur mit Bestätigung der Warnung")
        try:
            set_write_enabled(cdir / "devices.yaml", body.id, body.enabled)
        except ConfigError as err:
            raise HTTPException(422, str(err)) from err
        except FileNotFoundError as err:
            raise HTTPException(409, "devices.yaml fehlt im Konfigurationsordner") from err
        if body.enabled:
            log.warning("Schreiben für Gerät %r in der Web-Oberfläche FREIGEGEBEN", body.id)
        else:
            log.info("Schreiben für Gerät %r gesperrt (nur lesen)", body.id)
        state.guard.audit.write(
            {
                "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                "source": state.source_of(request),
                "device": body.id,
                "point": "–",
                "event": "write_enabled",
                "payload": "Schreiben freigegeben" if body.enabled else "Schreiben gesperrt",
                "ok": True,
            }
        )
        return await applied(body.id)

    # --- backup -------------------------------------------------------------------

    @router.get("/api/backup")
    def backup_route() -> Response:
        cdir = need_config_dir()
        name = f"modbridge-sicherung-{datetime.now().strftime('%Y-%m-%d')}.zip"
        return Response(
            make_backup(cdir),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @router.post("/api/backup/restore")
    async def restore_route(body: RestoreBody) -> dict[str, Any]:
        cdir = need_config_dir()
        try:
            raw = base64.b64decode(body.data, validate=True)
        except (binascii.Error, ValueError) as err:
            raise HTTPException(422, "Datei nicht lesbar") from err
        try:
            if not body.confirm:
                info = check_backup(raw)
                info.pop("_entries")
                return {"ok": True, "restored": False, **info}
            info = restore_backup(cdir, raw)
        except BackupError as err:
            raise HTTPException(422, str(err)) from err
        log.warning(
            "Sicherung eingespielt: %d Gerät(e), %d Profil(e) – Neustart nötig",
            len(info["devices"]),
            len(info["profiles"]),
        )
        return {"ok": True, "restored": True, "restart_needed": True, **info}

    @router.post("/api/devices/remove")
    async def remove_device_route(body: RemoveDeviceBody) -> dict[str, Any]:
        cdir = need_config_dir()
        try:
            remove_device(cdir / "devices.yaml", body.id)
        except ConfigError as err:
            raise HTTPException(422, str(err)) from err
        except FileNotFoundError as err:
            raise HTTPException(409, "devices.yaml fehlt im Konfigurationsordner") from err
        was_active = body.id in state.devices
        if was_active:
            if state.remove_device is not None:
                await state.remove_device(body.id)
            else:
                state.devices.pop(body.id, None)
        log.info("Gerät %r aus devices.yaml entfernt", body.id)
        return {"ok": True, "was_active": was_active}

    # --- editing the points of a profile ---

    def raw_profile(profile_id: str) -> tuple[dict[str, Any], bool]:
        """Profile as written in its file, and whether that file is an own one."""
        lib = library()
        source = lib.sources.get(profile_id)
        if source is None:
            raise HTTPException(404, f"Profil {profile_id!r} nicht gefunden")
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
        own_dir = (state.config_dir / "profiles").resolve() if state.config_dir else None
        return data["profile"], bool(own_dir and source.resolve().parent == own_dir)

    def users_of(profile_id: str) -> list[str]:
        """Ids of all configured devices that use the profile."""
        ids = {i for i, ctx in state.devices.items() if ctx.profile.id == profile_id}
        if state.config_dir is not None:
            try:
                cfg = load_config(state.config_dir / "devices.yaml")
            except (ConfigError, OSError):
                cfg = None
            if cfg is not None:
                ids |= {d.id for d in cfg.devices if d.profile == profile_id}
        return sorted(ids)

    @router.get("/api/profiles/{profile_id}")
    def profile_detail(profile_id: str) -> dict[str, Any]:
        profile, own = raw_profile(profile_id)
        return {"profile": profile, "own": own, "devices": users_of(profile_id)}

    # --- sharing profiles: download and take over a profile file ---

    @router.get("/api/profiles/{profile_id}/export")
    def export_profile(profile_id: str) -> Response:
        """The profile file as it is (with comments). Profiles hold no addresses or secrets."""
        source = library().sources.get(profile_id)
        if source is None:
            raise HTTPException(404, f"Profil {profile_id!r} nicht gefunden")
        return Response(
            source.read_bytes(),
            media_type="application/yaml; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{profile_id}.yaml"'},
        )

    @router.post("/api/profiles/upload")
    async def upload_profile(body: ProfileUploadBody) -> dict[str, Any]:
        cdir = need_config_dir()
        try:
            raw = base64.b64decode(body.data, validate=True)
            text = raw.decode("utf-8-sig")
        except (binascii.Error, ValueError) as err:
            raise HTTPException(422, "Datei nicht lesbar (erwartet: Profil als YAML-Text)") from err
        if len(raw) > MAX_PROFILE_BYTES:
            raise HTTPException(413, "Datei zu groß (höchstens 1 MB)")
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as err:
            raise HTTPException(422, f"Kein gültiges YAML: {err}") from err
        if not isinstance(data, dict) or "profile" not in data:
            raise HTTPException(
                422, "Das ist keine Profildatei (oberster Eintrag „profile:“ fehlt)"
            )
        try:
            profile = ProfileFile.model_validate(data).profile
        except ValidationError as err:
            raise HTTPException(422, "Ungültig:\n" + format_validation_error(err)) from err

        target = cdir / "profiles" / f"{profile.id}.yaml"  # id is a validated slug
        if not body.overwrite:
            if target.exists():
                raise HTTPException(409, f"Profil {profile.id!r} existiert bereits")
            if profile.id in library().profiles:
                raise HTTPException(409, f"Profil {profile.id!r} wird mitgeliefert")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = target.with_name(target.name + ".bak")
            backup.write_bytes(target.read_bytes())
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        log.info("Profil %r aus Datei %r übernommen", profile.id, body.filename)

        problems = {}
        if state.sync_device is not None:
            for device_id in users_of(profile.id):
                if problem := await state.sync_device(device_id):
                    problems[device_id] = problem
        return {
            "ok": True,
            "profile": profile.id,
            "manufacturer": profile.manufacturer,
            "model": profile.model,
            "points": sum(1 for p in profile.points if not p.is_todo),
            "writable": sum(1 for p in profile.points if p.is_writable),
            "devices": users_of(profile.id),
            "problems": problems,
        }

    @router.post("/api/profiles/create")
    def create_profile(body: CreateProfileBody) -> dict[str, Any]:
        """Start an own profile without a register list."""
        cdir = need_config_dir()
        target = cdir / "profiles" / f"{body.id}.yaml"  # id is a validated slug
        if target.exists():
            raise HTTPException(409, f"Profil {body.id!r} existiert bereits")
        if body.id in library().profiles:
            raise HTTPException(409, f"Profil {body.id!r} wird mitgeliefert")
        profile = {
            "id": body.id,
            "manufacturer": body.manufacturer.strip(),
            "model": body.model.strip(),
            "version": 1,
            "defaults": {
                "port": body.port,
                "unit_id": body.unit_id,
                "address_base": body.address_base,
                "byte_order": body.byte_order,
                "word_order": body.word_order,
            },
            "points": [],
        }
        try:
            ProfileFile.model_validate({"profile": profile})
        except ValidationError as err:
            raise HTTPException(422, "Ungültig:\n" + format_validation_error(err)) from err
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "# Im modbridge-Web-UI angelegt. Punkte: Geräteseite → „Punkt hinzufügen“.\n"
        text += yaml.safe_dump({"profile": profile}, allow_unicode=True, sort_keys=False, width=100)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        log.info("Profil %r ohne Punkte angelegt (%s)", body.id, target.name)
        return {"ok": True, "profile": body.id, "file": target.name}

    async def probe_profile(
        profile: Profile, host: str, port: int, unit_id: int, framer: str, what: str
    ) -> dict[str, Any]:
        """Read the first points of a profile - at their address and one below and above.

        Read only. Shows at once whether a document counts its registers from 0 or from 1.
        """
        defaults = profile.defaults
        result: dict[str, Any] = {
            "profile": profile.id,
            "address_base": defaults.address_base,
            "sunspec": any(p.is_sunspec for p in profile.points),
            "rows": [],
        }
        if result["sunspec"]:  # addresses come from the device itself
            return result
        usable = [p for p in profile.points if not p.is_todo and p.type is not None]
        # numbers on registers show a shift best
        usable.sort(
            key=lambda p: p.register_type.is_bit or p.type in (DataType.BOOL, DataType.STRING)
        )
        points = usable[:PROBE_POINTS]

        # reuse the connection of a configured device -> no parallel requests to it
        client = next(
            (
                ctx.client
                for ctx in state.devices.values()
                if (ctx.client.host, ctx.client.port, ctx.client.unit_id) == (host, port, unit_id)
                and ctx.client.connected
            ),
            None,
        )
        temp = None
        if client is None:
            client = temp = DeviceClient(
                host,
                port,
                unit_id,
                timeout=3.0,
                request_gap=0.1,
                framer=framer,
                connect_delay=defaults.connect_delay,
            )
        try:
            if temp is not None:
                await temp.connect()
            for p in points:
                size = 1 if p.register_type.is_bit else p.register_count
                cells = []
                for shift in PROBE_SHIFTS:
                    start = p.protocol_address(defaults.address_base) + shift
                    cell: dict[str, Any] = {"shift": shift, "address": start}
                    if start < 0 or start + size > 65536:
                        cell["error"] = "–"
                    else:
                        try:
                            data = await client.read(
                                ReadBlock(p.register_type, start, size, "probe", (p,))
                            )
                            cell["text"] = _probe_text(p, defaults, data)
                        except ModbusReadError as err:
                            cell["error"] = f"Modbus-Exception {err.exception_code}"
                        except CodecError as err:
                            cell["error"] = str(err)
                    cells.append(cell)
                result["rows"].append(
                    {
                        "id": p.id,
                        "name": p.name,
                        "register": p.register_type.value,
                        "address": p.address,
                        "cells": cells,
                    }
                )
        except ModbusConnectionError as err:
            raise HTTPException(502, f"Keine Verbindung: {err}") from err
        finally:
            if temp is not None:
                await temp.close()
        log.info(
            "%s: %d Punkt(e) von Profil %r an %s:%d Unit %d probegelesen",
            what,
            len(points),
            profile.id,
            host,
            port,
            unit_id,
        )
        return result

    @router.post("/api/setup/probe")
    async def probe(body: ProbeBody) -> dict[str, Any]:
        """Live check of a saved profile on a device that need not be configured yet."""
        profile = library().profiles.get(body.profile)
        if profile is None:
            raise HTTPException(404, f"Profil {body.profile!r} nicht gefunden")
        return await probe_profile(
            profile, body.host, body.port, body.unit_id, body.framer, "Einrichtung"
        )

    @router.post("/api/import/probe")
    async def import_probe(body: ImportProbeBody) -> dict[str, Any]:
        """Live check of the register list as it is set up right now. Nothing is saved."""
        _, res = run(body)
        if res.profile is None:
            raise HTTPException(422, "; ".join(res.errors) or "Kein gültiges Profil")
        profile = Profile.model_validate(res.profile)
        return await probe_profile(
            profile, body.host, body.port, body.unit_id, body.framer, "Import"
        )

    def connection_of(device_id: str) -> tuple[DeviceClient | None, DeviceClient, ProfileDefaults]:
        """(running client or None, short-lived client, profile defaults) of a device."""
        ctx = state.devices.get(device_id)
        if ctx is not None:
            c = ctx.client
            temp = DeviceClient(
                c.host,
                c.port,
                c.unit_id,
                timeout=3.0,
                request_gap=0.1,
                framer=c.framer,
                connect_delay=c.connect_delay,
            )
            return c, temp, ctx.profile.defaults
        unknown = HTTPException(404, f"Unbekanntes Gerät {device_id!r}")
        if state.config_dir is None:
            raise unknown
        try:
            configured = load_config(state.config_dir / "devices.yaml").devices
        except (ConfigError, OSError) as err:
            raise unknown from err
        cfg = next((d for d in configured if d.id == device_id), None)
        if cfg is None:
            raise unknown
        profile = library().profiles.get(cfg.profile)
        if profile is None:
            raise HTTPException(404, f"Profil {cfg.profile!r} nicht gefunden")
        d = profile.defaults
        temp = DeviceClient(
            cfg.host,
            cfg.port if cfg.port is not None else d.port,
            cfg.unit_id if cfg.unit_id is not None else d.unit_id,
            timeout=3.0,
            request_gap=0.1,
            framer=cfg.framer,
            connect_delay=cfg.connect_delay_for(d.connect_delay),
        )
        return None, temp, d

    @router.post("/api/devices/{device_id}/probe")
    async def probe_point(device_id: str, body: ProbePointBody) -> dict[str, Any]:
        """Read one point the way it is entered in the dialog. Read only, nothing is saved."""
        running, temp, defaults = connection_of(device_id)
        raw: dict[str, Any] = {
            k: body.point[k] for k in PROBE_FIELDS if body.point.get(k) is not None
        }
        for key in ("options", "bits"):  # JSON has only text keys
            entries = raw.get(key)
            if isinstance(entries, dict):
                raw[key] = {
                    int(k) if isinstance(k, str) and k.lstrip("-").isdigit() else k: v
                    for k, v in entries.items()
                }
        if raw.get("type") == "bitfield" and not raw.get("bits"):
            raw["type"] = "uint16"  # no bit names yet: show the number
        try:
            point = Point.model_validate({"id": "probe", "name": "Probe", **raw})
        except ValidationError as err:
            raise HTTPException(422, "Ungültig:\n" + format_validation_error(err)) from err
        if point.is_todo:
            raise HTTPException(422, "Adresse fehlt (TODO) – es gibt nichts zu lesen")
        start = point.protocol_address(defaults.address_base)
        size = 1 if point.register_type.is_bit else point.register_count
        if start < 0 or start + size > 65536:
            raise HTTPException(422, f"Adresse {start} liegt außerhalb von 0…65535")
        block = ReadBlock(point.register_type, start, size, "probe", (point,))
        client = running if running is not None and running.connected else temp
        try:
            if client is temp:
                await temp.connect()
            data = await client.read(block)
            text = _probe_text(point, defaults, data)
        except ModbusReadError as err:
            raise HTTPException(
                502, f"Gerät antwortet mit Modbus-Exception {err.exception_code}"
            ) from err
        except ModbusConnectionError as err:
            raise HTTPException(502, f"Keine Verbindung: {err}") from err
        except CodecError as err:
            raise HTTPException(422, str(err)) from err
        finally:
            await temp.close()
        log.info(
            "Gerät %r: %s %d (%d Register/Bits) probegelesen",
            device_id,
            point.register_type.value,
            start,
            size,
        )
        return {
            "address": start,
            "count": size,
            "text": text,
            "raw": [bool(v) if point.register_type.is_bit else f"0x{int(v):04X}" for v in data],
        }

    @router.post("/api/profiles/{profile_id}/address_base")
    async def set_address_base(profile_id: str, body: AddressBaseBody) -> dict[str, Any]:
        """Change how the addresses of a profile count (0: protocol address, 1: from 1)."""
        cdir = need_config_dir()
        profile, own = raw_profile(profile_id)
        profile = {
            **profile,
            "defaults": {**(profile.get("defaults") or {}), "address_base": body.address_base},
        }
        try:
            ProfileFile.model_validate({"profile": profile})
        except ValidationError as err:
            raise HTTPException(422, "Ungültig:\n" + format_validation_error(err)) from err
        target = cdir / "profiles" / f"{profile_id}.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = target.with_name(target.name + ".bak")
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        text = "# Im modbridge-Web-UI bearbeitet. Vorige Fassung: gleiche Datei mit .bak\n"
        text += yaml.safe_dump({"profile": profile}, allow_unicode=True, sort_keys=False, width=100)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        log.info("Profil %r: Adressen zählen jetzt ab %d", profile_id, body.address_base)

        problems = {}
        if state.sync_device is not None:
            for device_id in users_of(profile_id):
                if problem := await state.sync_device(device_id):
                    problems[device_id] = problem
        return {
            "ok": True,
            "address_base": body.address_base,
            "copied_from_bundled": not own,
            "devices": users_of(profile_id),
            "problems": problems,
        }

    @router.post("/api/profiles/{profile_id}/points")
    async def edit_point(profile_id: str, body: PointBody) -> dict[str, Any]:
        cdir = need_config_dir()
        profile, own = raw_profile(profile_id)
        section = "calculated" if body.calculated else "points"
        points: list[dict[str, Any]] = list(profile.get(section) or [])
        index = next((i for i, p in enumerate(points) if p.get("id") == body.point_id), None)
        if body.point_id is not None and index is None:
            raise HTTPException(404, f"Punkt {body.point_id!r} nicht im Profil")
        if body.point is None:
            if index is None:
                raise HTTPException(422, "Weder Punkt noch Änderung angegeben")
            del points[index]
            action = f"Punkt {body.point_id!r} gelöscht"
        else:
            if index is not None and body.point.get("id", body.point_id) != body.point_id:
                # MQTT topic and HA entity hang on the id
                raise HTTPException(422, "Die ID eines Punkts lässt sich nicht ändern")
            old_point = points[index] if index is not None else {}
            merged = {**old_point, **body.point}
            if isinstance(old_point.get("write"), dict) and isinstance(merged.get("write"), dict):
                merged["write"] = {**old_point["write"], **merged["write"]}  # keep allowed etc.
            if isinstance(merged.get("write"), dict):
                merged["write"] = {k: v for k, v in merged["write"].items() if v is not None}
            merged = {k: v for k, v in merged.items() if v is not None and v != {}}
            for key in ("options", "bits"):  # JSON has only text keys; the file gets numbers
                if isinstance(merged.get(key), dict):
                    merged[key] = {
                        int(k) if isinstance(k, str) and k.lstrip("-").isdigit() else k: v
                        for k, v in merged[key].items()
                    }
            if isinstance(merged.get("bits"), dict):
                merged["bits"] = {
                    n: {k: v for k, v in bit.items() if v is not None}
                    if isinstance(bit, dict)
                    else bit
                    for n, bit in merged["bits"].items()
                }
            if index is None:
                points.append(merged)
                action = f"Punkt {merged.get('id')!r} hinzugefügt"
            else:
                points[index] = merged
                action = f"Punkt {body.point_id!r} geändert"
        profile = {**profile, section: points}
        if not profile.get("calculated"):
            profile.pop("calculated", None)
        try:
            checked = ProfileFile.model_validate({"profile": profile})
        except ValidationError as err:
            raise HTTPException(422, "Ungültig:\n" + format_validation_error(err)) from err
        if body.point is not None:
            # Home Assistant would drop the entity without a word in the web UI
            saved_id = body.point_id or body.point.get("id")
            saved = next((p for p in checked.profile.all_points if p.id == saved_id), None)
            if saved is not None and (problem := device_class_problem(saved)):
                raise HTTPException(422, f"Geräteklasse (HA): {problem}")

        target = cdir / "profiles" / f"{profile_id}.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = target.with_name(target.name + ".bak")
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        text = "# Im modbridge-Web-UI bearbeitet. Vorige Fassung: gleiche Datei mit .bak\n"
        text += yaml.safe_dump({"profile": profile}, allow_unicode=True, sort_keys=False, width=100)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        log.info("Profil %r: %s (%s)", profile_id, action, target.name)

        problems = {}
        if state.sync_device is not None:
            for device_id in users_of(profile_id):
                if problem := await state.sync_device(device_id):
                    problems[device_id] = problem
        return {
            "ok": True,
            "copied_from_bundled": not own,
            "devices": users_of(profile_id),
            "problems": problems,
            "restart_needed": state.sync_device is None,
        }

    return router
