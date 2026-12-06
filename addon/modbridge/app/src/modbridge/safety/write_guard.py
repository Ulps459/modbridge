"""Write guard: every write command passes these checks, in this order (CLAUDE.md):

1. global write_lock active?                  -> reject
2. device write_enabled?                      -> otherwise reject
3. point has access: rw?                      -> otherwise reject
   points with write.confirm: the command waits for a release in the web UI
   (PENDING_TIMEOUT); on release it runs through ALL checks again
4. parse value, check write.allowed / min/max, encode (scale backwards)
   (device must be online)
5. rate limit per point
6. write (FC05/FC06/FC16) - skipped in dry-run mode
7. read-back and compare (write.readback)
8. result -> callback (MQTT .../result) and audit log

Nothing else in modbridge writes to devices except the watchdog, which goes through
`write_raw` and therefore also respects write_lock, write_enabled and dry-run.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import math
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modbridge.config import DeviceConfig
from modbridge.modbus.client import (
    DeviceClient,
    ModbusConnectionError,
    ModbusReadError,
    ModbusUnconfirmedWrite,
    ModbusWriteError,
)
from modbridge.modbus.codec import CodecError, DecodedValue, decode_point, encode_point, parse_input
from modbridge.modbus.planner import point_block
from modbridge.modbus.poller import DevicePoller, StateSink
from modbridge.modbus.proxy import ProxyServer
from modbridge.profiles.model import Point, Profile

log = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT = 1.0  # seconds, when a point defines no write.rate_limit
PENDING_TIMEOUT = 300.0  # seconds a confirm command waits for its release
AUDIT_MAX_BYTES = 1_000_000
AUDIT_BACKUPS = 5


# --- write lock ---------------------------------------------------------------------


class WriteLock:
    """Global write protection, persisted in state.json.

    At start the lock is active if devices.yaml says so OR it was active when
    modbridge stopped - a restart never lifts the protection.
    """

    def __init__(self, state_file: Path | None, configured: bool = False) -> None:
        self.state_file = state_file
        persisted = self._load()
        self._active = configured or persisted
        self._listeners: list[Callable[[bool], None]] = []
        if self._active != persisted:
            self._save()

    @property
    def active(self) -> bool:
        return self._active

    def on_change(self, callback: Callable[[bool], None]) -> None:
        self._listeners.append(callback)

    def set(self, active: bool, source: str = "mqtt") -> None:
        if active == self._active:
            return
        self._active = active
        self._save()
        log.warning("Schreibschutz %s (Quelle: %s)", "AKTIV" if active else "aufgehoben", source)
        for cb in self._listeners:
            cb(active)

    def _load(self) -> bool:
        if self.state_file is None or not self.state_file.exists():
            return False
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.error(
                "%s nicht lesbar – Schreibschutz wird sicherheitshalber aktiviert", self.state_file
            )
            return True
        return bool(data.get("write_lock", False))

    def _save(self) -> None:
        if self.state_file is None:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        data = {"write_lock": self._active}
        # atomic replace: a crash never leaves a half-written state file
        fd, tmp = tempfile.mkstemp(dir=self.state_file.parent, prefix=".state-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.state_file)


# --- audit log ------------------------------------------------------------------------


class AuditLog:
    """One JSON line per write attempt (also rejected ones), rotated at 1 MB."""

    def __init__(self, path: Path | None) -> None:
        self._logger = logging.getLogger(f"modbridge.audit.{id(self)}")
        self._logger.propagate = False
        self._logger.setLevel(logging.INFO)
        self.path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=AUDIT_MAX_BYTES, backupCount=AUDIT_BACKUPS, encoding="utf-8"
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)

    def write(self, entry: dict[str, Any]) -> None:
        self._logger.info(json.dumps(entry, ensure_ascii=False, default=str))

    def close(self) -> None:
        for h in list(self._logger.handlers):
            h.close()
            self._logger.removeHandler(h)


# --- guard ---------------------------------------------------------------------------


@dataclass
class DeviceContext:
    config: DeviceConfig
    profile: Profile
    client: DeviceClient
    poller: DevicePoller
    proxy: ProxyServer | None = None  # read-only Modbus proxy, if configured

    def point(self, point_id: str) -> Point | None:
        return next((p for p in self.profile.points if p.id == point_id), None)


@dataclass
class WriteResult:
    ok: bool
    device: str
    point: str
    value: DecodedValue = None  # requested (engineering) value
    error: str | None = None
    dry_run: bool = False
    old_value: DecodedValue = None
    readback: DecodedValue = None
    unconfirmed: bool = False  # device did not acknowledge; the read-back confirmed the value
    pending_id: str | None = None  # set when the command waits for a release
    ts: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def as_payload(self) -> dict[str, Any]:
        """Payload for .../result (CLAUDE.md: {ok, value, error, ts})."""
        data: dict[str, Any] = {
            "ok": self.ok,
            "value": self.value,
            "error": self.error,
            "ts": self.ts,
        }
        if self.dry_run:
            data["dry_run"] = True
        if self.pending_id:
            data["pending"] = True
            data["pending_id"] = self.pending_id
        return data


@dataclass
class PendingWrite:
    id: str
    device: str
    point: str
    point_name: str
    payload: object
    value: DecodedValue
    source: str
    expires_at: float  # guard clock
    created: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))


class WriteRejected(Exception):
    pass


class WriteUnconfirmed(WriteRejected):
    """The request went out, but the device sent no valid answer."""


class WriteGuard:
    def __init__(
        self,
        devices: dict[str, DeviceContext],
        lock: WriteLock,
        audit: AuditLog,
        sink: StateSink,
        dry_run: bool = True,
        on_result: Callable[[WriteResult], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.devices = devices
        self.lock = lock
        self.audit = audit
        self.sink = sink
        self.dry_run = dry_run
        self.on_result = on_result
        self.clock = clock
        self._last_write: dict[tuple[str, str], float] = {}
        self.pending: dict[str, PendingWrite] = {}

    # --- pending releases (write.confirm) ---------------------------------------------

    def list_pending(self) -> list[PendingWrite]:
        now = self.clock()
        for pid in [k for k, v in self.pending.items() if v.expires_at <= now]:
            item = self.pending.pop(pid)
            log.info("Freigabe abgelaufen: %s.%s = %r", item.device, item.point, item.value)
            expired = WriteResult(
                False, item.device, item.point, item.value, error="Freigabe abgelaufen"
            )
            self._audit(expired, item.source, item.payload)
        return sorted(self.pending.values(), key=lambda p: p.expires_at)

    async def approve(self, pending_id: str, source: str = "web") -> WriteResult:
        """Release a waiting command; it runs through all checks again."""
        self.list_pending()  # drop expired ones first
        item = self.pending.pop(pending_id, None)
        if item is None:
            return WriteResult(False, "?", "?", error="Freigabe nicht gefunden oder abgelaufen")
        log.info("Freigabe erteilt (%s): %s.%s = %r", source, item.device, item.point, item.value)
        return await self.write(
            item.device,
            item.point,
            item.payload,
            source=f"{source} (Freigabe für {item.source})",
            confirmed=True,
        )

    def reject(self, pending_id: str, source: str = "web") -> WriteResult:
        item = self.pending.pop(pending_id, None)
        if item is None:
            return WriteResult(False, "?", "?", error="Freigabe nicht gefunden oder abgelaufen")
        result = WriteResult(
            False, item.device, item.point, item.value, error="Freigabe verweigert"
        )
        log.info(
            "Freigabe verweigert (%s): %s.%s = %r", source, item.device, item.point, item.value
        )
        self._audit(result, f"{source} (verweigert für {item.source})", item.payload)
        if self.on_result is not None:
            self.on_result(result)
        return result

    # --- write -------------------------------------------------------------------------

    async def write(
        self,
        device_id: str,
        point_id: str,
        payload: object,
        source: str = "mqtt",
        confirmed: bool = False,
    ) -> WriteResult:
        """Run a write command through all checks. Never raises for user errors.

        confirmed=True means a human released it in the web UI (write.confirm points).
        """
        result = WriteResult(ok=False, device=device_id, point=point_id)
        ctx = self.devices.get(device_id)
        try:
            if ctx is None:
                raise WriteRejected(f"Unbekanntes Gerät {device_id!r}")
            point = ctx.point(point_id)
            if point is None:
                raise WriteRejected(f"Unbekannter Punkt {point_id!r}")
            result.old_value = ctx.poller.last_values.get(point_id)

            # 1-3: permissions
            self._check_permissions(ctx, point)

            # 4: value
            value = self._parse_and_check(point, payload)
            result.value = value
            registers = self._encode(ctx, point, value)
            if not ctx.poller.online or not ctx.client.connected:
                raise WriteRejected("Gerät ist offline")

            if point.write is not None and point.write.confirm and not confirmed:
                result.pending_id = self._add_pending(device_id, point, payload, value, source)
                raise WriteRejected(
                    f"wartet auf Freigabe im Web-UI ({PENDING_TIMEOUT / 60:.0f} min)"
                )

            # 5: rate limit
            self._check_rate_limit(device_id, point)

            # 6: write
            if self.dry_run:
                result.ok = True
                result.dry_run = True
                log.info(
                    "DRY-RUN: %s.%s = %r würde geschrieben (%s)",
                    device_id,
                    point_id,
                    value,
                    registers,
                )
            else:
                # write-only registers cannot be read back
                readback = point.is_readable and (point.write is None or point.write.readback)
                try:
                    await self._write_registers(ctx, point, registers)
                except WriteUnconfirmed as err:
                    # sent, but not acknowledged: only the read-back can tell what happened
                    if not readback:
                        raise
                    log.warning(
                        "%s.%s: Gerät hat das Schreiben nicht bestätigt (%s) – prüfe per Read-back",
                        device_id,
                        point_id,
                        err,
                    )
                    try:
                        if not ctx.client.connected:
                            await ctx.client.connect()
                    except ModbusConnectionError as conn_err:
                        raise WriteRejected(f"{err}; Read-back nicht möglich") from conn_err
                    result.unconfirmed = True
                log.info(
                    "Geschrieben: %s.%s = %r (vorher %r)",
                    device_id,
                    point_id,
                    value,
                    result.old_value,
                )
                # 7: read-back
                if readback:
                    result.readback = await self._readback(ctx, point, registers)
                result.ok = True
        except WriteRejected as err:
            result.error = str(err)
            log.warning("Schreiben abgelehnt: %s.%s = %r: %s", device_id, point_id, payload, err)

        # 8: result + audit
        self._audit(result, source, payload)
        if self.on_result is not None:
            self.on_result(result)
        return result

    def _add_pending(
        self, device_id: str, point: Point, payload: object, value: DecodedValue, source: str
    ) -> str:
        # one waiting command per point: a newer one replaces the older
        same = [k for k, v in self.pending.items() if (v.device, v.point) == (device_id, point.id)]
        for pid in same:
            del self.pending[pid]
        pid = uuid.uuid4().hex[:12]
        self.pending[pid] = PendingWrite(
            pid,
            device_id,
            point.id,
            point.name,
            payload,
            value,
            source,
            expires_at=self.clock() + PENDING_TIMEOUT,
        )
        log.info("Wartet auf Freigabe: %s.%s = %r (Quelle %s)", device_id, point.id, value, source)
        return pid

    def _audit(self, result: WriteResult, source: str, payload: object) -> None:
        self.audit.write(
            {
                "ts": result.ts,
                "source": source,
                "device": result.device,
                "point": result.point,
                "payload": payload,
                "old_value": result.old_value,
                "new_value": result.value,
                "readback": result.readback,
                "ok": result.ok,
                "dry_run": result.dry_run,
                "pending": bool(result.pending_id),
                "error": result.error,
            }
        )

    async def write_raw(self, device_id: str, point: Point, value: DecodedValue) -> bool:
        """Watchdog path: respects lock, write_enabled, rw and dry-run; no rate limit/audit.

        Returns True if the value was actually written.
        """
        ctx = self.devices[device_id]
        try:
            self._check_permissions(ctx, point)
            registers = self._encode(ctx, point, value)
        except WriteRejected as err:
            log.debug("Watchdog %s.%s pausiert: %s", device_id, point.id, err)
            return False
        if self.dry_run or not ctx.client.connected:
            return False
        try:
            await self._write_registers(ctx, point, registers)
        except WriteRejected as err:
            log.warning("Watchdog %s.%s: %s", device_id, point.id, err)
            return False
        return True

    # --- steps ----------------------------------------------------------------------

    def _check_permissions(self, ctx: DeviceContext, point: Point) -> None:
        if self.lock.active:
            raise WriteRejected("Schreibschutz aktiv (write_lock)")
        if not ctx.config.write_enabled:
            raise WriteRejected(
                "Schreiben für dieses Gerät nicht freigegeben (Übersicht: „Schreiben freigeben“)"
            )
        if not point.is_writable:
            raise WriteRejected("Punkt ist nur lesbar (access: r)")

    @staticmethod
    def _parse_and_check(point: Point, payload: object) -> bool | int | float | str:
        try:
            value = parse_input(point, payload)
        except CodecError as err:
            raise WriteRejected(f"Ungültiger Wert: {err}") from err
        w = point.write
        if w is not None and not isinstance(value, bool | str):
            if w.allowed is not None and not any(
                math.isclose(value, a, abs_tol=1e-9) for a in w.allowed
            ):
                allowed = ", ".join(_fmt(a, point) for a in w.allowed)
                raise WriteRejected(f"Wert {_fmt(value, point)} nicht erlaubt (erlaubt: {allowed})")
            if w.min is not None and w.max is not None and not w.min <= value <= w.max:
                raise WriteRejected(f"Wert {value} außerhalb {w.min}..{w.max}")
        is_enum_value = isinstance(value, int) and not isinstance(value, bool)
        if point.options and is_enum_value and value not in point.options:
            raise WriteRejected(f"Wert {value} ist keine gültige Auswahl")
        return value

    @staticmethod
    def _encode(ctx: DeviceContext, point: Point, value: object) -> list[int] | list[bool]:
        try:
            return encode_point(point, ctx.profile.defaults, value)
        except CodecError as err:
            raise WriteRejected(f"Wert nicht darstellbar: {err}") from err

    def _check_rate_limit(self, device_id: str, point: Point) -> None:
        limit = DEFAULT_RATE_LIMIT
        if point.write is not None and point.write.rate_limit is not None:
            limit = point.write.rate_limit
        key = (device_id, point.id)
        now = self.clock()
        last = self._last_write.get(key)
        if last is not None and now - last < limit:
            raise WriteRejected(
                f"Rate-Limit: nächster Schreibzugriff in {limit - (now - last):.0f} s möglich"
            )
        self._last_write[key] = now

    async def _write_registers(
        self, ctx: DeviceContext, point: Point, registers: list[Any]
    ) -> None:
        address = point.protocol_address(ctx.profile.defaults.address_base)
        try:
            await ctx.client.write(
                point.register_type,
                address,
                registers,
                multiple=ctx.profile.defaults.write_function == "fc16",
            )
        except ModbusWriteError as err:
            raise WriteRejected(str(err)) from err
        except ModbusUnconfirmedWrite as err:
            raise WriteUnconfirmed(f"Verbindungsfehler beim Schreiben: {err}") from err
        except ModbusConnectionError as err:
            raise WriteRejected(f"Verbindungsfehler beim Schreiben: {err}") from err

    async def _readback(self, ctx: DeviceContext, point: Point, written: list[Any]) -> DecodedValue:
        defaults = ctx.profile.defaults
        try:
            data = await ctx.client.read(point_block(point, defaults.address_base))
        except (ModbusConnectionError, ModbusReadError) as err:
            raise WriteRejected(f"Geschrieben, aber Read-back fehlgeschlagen: {err}") from err
        actual = decode_point(point, defaults, data)
        expected = decode_point(point, defaults, written)
        ctx.poller.last_values[point.id] = actual
        self.sink.publish_point(ctx.config.id, point, actual)  # show the new state right away
        if actual != expected:
            raise WriteRejected(
                f"Read-back abweichend: geschrieben {expected!r}, gelesen {actual!r}"
            )
        return actual


def _fmt(value: float, point: Point) -> str:
    if point.options and float(value).is_integer() and int(value) in point.options:
        return f"{int(value)} ({point.options[int(value)]})"
    return (
        f"{int(value)}"
        if float(value).is_integer() and not (point.type is not None and point.type.is_float)
        else str(value)
    )
