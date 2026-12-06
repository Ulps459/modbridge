"""Watchdog/heartbeat per device (optional, configured in devices.yaml).

modbridge writes a counter (or toggles a value) every `interval`. The device logic
(e.g. a LOGO program) can detect when it stops and fall back to a safe state.

The watchdog writes through WriteGuard.write_raw, so it pauses whenever
write_lock is active, the device is not write_enabled, or dry-run is on.
That is intended: the write lock then acts like an emergency stop of remote control.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from modbridge.config import WatchdogConfig
from modbridge.profiles.model import DataType, Point
from modbridge.safety.write_guard import WriteGuard

log = logging.getLogger(__name__)

_INT_MAX = {
    DataType.UINT16: 2**16 - 1,
    DataType.INT16: 2**15 - 1,
    DataType.UINT32: 2**32 - 1,
    DataType.INT32: 2**31 - 1,
    DataType.UINT64: 2**64 - 1,
    DataType.INT64: 2**63 - 1,
}


def watchdog_problem(point: Point | None, cfg: WatchdogConfig) -> str | None:
    """Why `point` cannot be used as watchdog target, or None if it can."""
    if point is None:
        return f"Watchdog-Punkt {cfg.point!r} nicht im Profil"
    if not point.is_writable or not isinstance(point.address, int):
        return f"Watchdog-Punkt {cfg.point!r} muss schreibbar sein (access: rw/w, feste Adresse)"
    if point.write is not None and point.write.confirm:
        return f"Watchdog-Punkt {cfg.point!r} darf kein confirm haben"
    if cfg.mode == "toggle":
        if point.type is DataType.BOOL:
            return None
        if point.type is not None and point.type.is_integer and len(_values(point, cfg)) == 2:
            return None
        return (
            f"Watchdog toggle braucht bool oder einen Zahlenpunkt, "
            f"der 0 und 1 erlaubt ({cfg.point!r})"
        )
    if point.type is None or not point.type.is_integer:
        return f"Watchdog counter braucht einen ganzzahligen Punkt ({cfg.point!r})"
    if len(_values(point, cfg)) < 2:
        return f"Watchdog counter: Wertebereich von {cfg.point!r} zu klein"
    return None


def _values(point: Point, cfg: WatchdogConfig) -> list[float]:
    """Sequence of values the watchdog cycles through."""
    if point.type is DataType.BOOL:
        return [False, True]
    w = point.write
    if cfg.mode == "toggle":
        if w is not None and w.allowed is not None:
            return [v for v in (0, 1) if v in w.allowed]
        if w is not None and w.min is not None and w.max is not None:
            return [v for v in (0, 1) if w.min <= v <= w.max]
        return []
    if w is not None and w.allowed is not None:
        return sorted(w.allowed)
    lo: float = 0
    hi: float = _INT_MAX.get(point.type, 0)  # type: ignore[arg-type]
    if w is not None and w.min is not None and w.max is not None:
        lo, hi = w.min, w.max
    count = min(round((hi - lo) / point.scale) + 1, 10_000)
    return [lo + i * point.scale for i in range(count)] if count >= 2 else []


class Watchdog:
    def __init__(
        self, device_id: str, point: Point, cfg: WatchdogConfig, guard: WriteGuard
    ) -> None:
        problem = watchdog_problem(point, cfg)
        if problem:
            raise ValueError(problem)
        self.device_id = device_id
        self.point = point
        self.cfg = cfg
        self.guard = guard
        self.values = _values(point, cfg)
        self._index = 0
        self.writes = 0
        self._active: bool | None = None

    def next_value(self) -> float:
        return self.values[self._index % len(self.values)]

    async def tick(self) -> bool:
        written = await self.guard.write_raw(self.device_id, self.point, self.next_value())
        if written:
            self._index = (self._index + 1) % len(self.values)
            self.writes += 1
        if written is not self._active:
            self._active = written
            if written:
                log.info(
                    "Watchdog %s.%s aktiv (alle %.0f s)",
                    self.device_id,
                    self.point.id,
                    self.cfg.interval,
                )
            else:
                log.warning(
                    "Watchdog %s.%s pausiert (Schreibschutz, Dry-Run, write_enabled oder offline)",
                    self.device_id,
                    self.point.id,
                )
        return written

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self.cfg.interval)
