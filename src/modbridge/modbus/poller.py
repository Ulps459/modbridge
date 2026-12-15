"""Poll loop of one device: schedule poll classes, read blocks, decode, report.

- All poll classes are read once at start, then each on its own interval.
- Requests are strictly sequential (one DeviceClient per device).
- Connection problems: reconnect with exponential backoff (up to 60 s);
  after 3 failed attempts in a row the device is reported offline.
- A block rejected with a Modbus exception is split into single-point reads
  for the rest of the runtime, so one bad register does not hide its neighbours.
- Profiles with SunSpec points: after connecting, the SunSpec model chain is read
  and the points are resolved (address, type, scale factor). If the device does not
  speak SunSpec, detection is retried every SUNSPEC_RETRY seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from modbridge.modbus.client import (
    Backoff,
    DeviceClient,
    ModbusConnectionError,
    ModbusReadError,
)
from modbridge.modbus.codec import CodecError, DecodedValue, decode_point
from modbridge.modbus.planner import ReadBlock, plan_reads, split_block
from modbridge.modbus.proxy import RegisterCache
from modbridge.modbus.sunspec import SunSpecMap, SunSpecResolution, detect, resolve_profile
from modbridge.profiles.formula import evaluate as evaluate_formula
from modbridge.profiles.formula import parse as parse_formula
from modbridge.profiles.model import Point, Profile

log = logging.getLogger(__name__)

OFFLINE_AFTER_FAILURES = 3
# Some devices do not answer at all (instead of a Modbus exception) when a request spans
# registers they do not have, or is too long for them.
SILENT_SPLIT_AFTER = 2  # merged block without answer this often -> read its points singly
SILENT_SKIP_AFTER = 3  # single point without answer this often -> not polled any more
DIAG_INTERVAL = 10.0
CLEAR_ERROR_AFTER = 5  # polls without any error in a row -> "last error" is history
# a working connection that is cut this often within the window: another client?
DROP_WINDOW = 120.0
DROP_HINT_AFTER = 5
DROP_HINT = (
    "Die Verbindung wird immer wieder getrennt – greift ein anderes Programm "
    "(z. B. Node-RED) auf das Gerät zu? Viele Geräte erlauben nur eine Verbindung."
)
SUNSPEC_RETRY = 60.0


class StateSink(Protocol):
    """Receiver of poll results (the MQTT publisher)."""

    def publish_point(self, device_id: str, point: Point, value: DecodedValue) -> None: ...

    def publish_availability(self, device_id: str, online: bool) -> None: ...

    def publish_diag(self, device_id: str, diag: dict[str, Any]) -> None: ...

    def publish_sunspec(self, device_id: str, absent: Collection[str]) -> None: ...


@dataclass
class Diagnostics:
    connected: bool = False
    polls: int = 0
    errors: int = 0
    latency_ms: float | None = None
    last_error: str | None = None
    last_poll: str | None = None
    sunspec: str | None = None  # detected model ids
    hint: str | None = None  # likely cause of a recurring problem, for the user
    skipped: list[str] = field(default_factory=list)  # points not polled any more
    # points the device answers with an error at the moment: id -> what it said
    unreadable: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "polls": self.polls,
            "errors": self.errors,
            "latency_ms": self.latency_ms,
            "last_error": self.last_error,
            "last_poll": self.last_poll,
            "sunspec": self.sunspec,
            "hint": self.hint,
            "skipped": list(self.skipped),
            "unreadable": dict(self.unreadable),
        }


class DevicePoller:
    def __init__(
        self,
        device_id: str,
        profile: Profile,
        client: DeviceClient,
        intervals: dict[str, float],
        sink: StateSink,
        backoff: Backoff | None = None,
    ) -> None:
        self.device_id = device_id
        self.base_profile = profile  # as configured (SunSpec points unresolved)
        self.profile = profile  # what is actually read (resolved after SunSpec detection)
        self.client = client
        self.sink = sink
        self.backoff = backoff or Backoff()
        self.plan: dict[str, list[ReadBlock]] = plan_reads(profile)
        used = {p.poll for p in profile.points if not p.is_todo}
        missing = sorted(c for c in used if c not in intervals)
        if missing:
            raise ValueError(f"Unbekannte Poll-Klasse(n): {', '.join(missing)}")
        self.intervals = {c: intervals[c] for c in used}
        self.needs_sunspec = any(p.is_sunspec for p in profile.points)
        self.sunspec: SunSpecResolution | None = None
        self.sunspec_map: SunSpecMap | None = None
        self._sunspec_logged = False
        # calculated points: (point for publishing, checked formula, ids it reads)
        self._calculated = [
            (c.as_point(), parse_formula(c.formula), c.inputs) for c in profile.calculated
        ]
        self.diag = Diagnostics()
        self.last_values: dict[str, DecodedValue] = {}  # point id -> last decoded value
        self.cache: RegisterCache | None = None  # raw registers for the Modbus proxy
        self.online: bool | None = None
        self._failures = 0
        self._last_diag = 0.0
        # block -> [reads without any answer in a row, answered reads at the first of them]
        self._silent: dict[tuple[Any, ...], list[int]] = {}
        self._reads_ok = 0  # answered reads in total
        self.skipped_points = self.diag.skipped  # points that are not polled any more
        self._clean_polls = 0  # polls without any error in a row
        self._polls_since_connect = 0
        self._polled: set[str] = set()  # poll classes read at least once
        self._drops: list[float] = []  # times a working connection was cut

    # --- main loop ------------------------------------------------------------

    async def run(self, stop: asyncio.Event) -> None:
        next_due = dict.fromkeys(self.plan, time.monotonic())
        try:
            while not stop.is_set() and (self.plan or self.needs_sunspec):
                if not self.client.connected:
                    self._note_drop()
                    try:
                        await self.client.connect()
                        self._polls_since_connect = 0
                        log.info(
                            "%s: verbunden mit %s:%d",
                            self.device_id,
                            self.client.host,
                            self.client.port,
                        )
                    except ModbusConnectionError as err:
                        await self._failed(err, stop)
                        continue

                if self.needs_sunspec and self.sunspec is None:
                    try:
                        await self.prepare_sunspec()
                    except ModbusConnectionError as err:
                        await self._failed(err, stop)
                        continue
                    for c in self.plan:
                        next_due.setdefault(c, time.monotonic())
                if not next_due:  # nothing readable yet (SunSpec not found)
                    if await _sleep(SUNSPEC_RETRY, stop):
                        break
                    continue

                poll_class = min(next_due, key=next_due.__getitem__)
                if await _sleep(next_due[poll_class] - time.monotonic(), stop):
                    break
                try:
                    await self.poll(poll_class)
                except ModbusConnectionError as err:
                    await self._failed(err, stop)
                    continue
                interval = self.intervals[poll_class]
                next_due[poll_class] = max(next_due[poll_class] + interval, time.monotonic())
        finally:
            await self.client.close()

    async def prepare_sunspec(self) -> bool:
        """Detect SunSpec and resolve the profile's SunSpec points. True on success."""
        smap = await detect(self.client)
        if smap is None:
            if not self._sunspec_logged:
                log.error(
                    "%s: kein SunSpec gefunden (Kennung 'SunS' bei 40000/0/50000) – "
                    "SunSpec-Punkte bleiben leer, neuer Versuch in %.0f s",
                    self.device_id,
                    SUNSPEC_RETRY,
                )
                self._sunspec_logged = True
            self.diag.last_error = "kein SunSpec gefunden"
            return False
        resolved, resolution, problems = resolve_profile(self.base_profile, smap)
        for problem in problems:
            log.warning("%s: SunSpec: %s", self.device_id, problem)
        self.profile = resolved
        self.plan = plan_reads(resolved)
        # scale factors may sit in other blocks than their values: read those blocks first,
        # so every value is scaled with the factor of the same poll cycle
        for blocks in self.plan.values():
            blocks.sort(key=lambda b: not any(resolution.is_hidden(pt.id) for pt in b.points))
        self.sunspec = resolution
        self.sunspec_map = smap
        found = {p.id for p in resolved.points}
        self.sink.publish_sunspec(
            self.device_id,
            [p.id for p in self.base_profile.points if p.is_sunspec and p.id not in found],
        )
        self.diag.sunspec = smap.summary()
        log.info(
            "%s: SunSpec-Modelle %s, %d Punkt(e) aufgelöst",
            self.device_id,
            smap.summary(),
            len(resolution.meta),
        )
        return True

    async def poll(self, poll_class: str) -> None:
        """Read all blocks of one poll class and hand the values to the sink."""
        started = time.monotonic()
        errors_before = self.diag.errors
        blocks = self.plan[poll_class]
        i = 0
        while i < len(blocks):
            block = blocks[i]
            try:
                data = await self.client.read(block)
            except ModbusReadError as err:
                if len(block.points) > 1:
                    log.warning("%s: %s – lese die Punkte einzeln", self.device_id, err)
                    blocks[i : i + 1] = split_block(block, self.profile.defaults.address_base)
                    continue
                self._point_error(block.points[0], str(err))
                i += 1
                continue
            except ModbusConnectionError:
                if not self._no_answer(blocks, i):
                    raise
                await self.client.connect()  # the device is there: go on with the next block
                continue
            self._reads_ok += 1
            self._silent.pop((block.register_type, block.start, block.count), None)
            if self.cache is not None:
                self.cache.store(block.register_type, block.start, data, self.intervals[poll_class])
            self._emit(block, data)
            i += 1

        self.diag.latency_ms = round((time.monotonic() - started) * 1000 / max(len(blocks), 1), 1)
        self.diag.polls += 1
        self.diag.last_poll = datetime.now(UTC).isoformat(timespec="seconds")
        self._failures = 0
        self._polls_since_connect += 1
        self._clean_polls = self._clean_polls + 1 if self.diag.errors == errors_before else 0
        if self._clean_polls >= CLEAR_ERROR_AFTER:
            self.diag.last_error = None
        if self.diag.hint is not None:
            now = time.monotonic()
            self._drops = [t for t in self._drops if now - t < DROP_WINDOW]
            if len(self._drops) < 2:
                self.diag.hint = None
        self.backoff.reset()
        self._calculate()
        # online only when every poll class was read once: until then the broker still
        # holds values of the previous run for the points not read yet
        self._polled.add(poll_class)
        if self._polled.issuperset(self.plan):
            self._set_connected(True)
        self._publish_diag()

    # --- helpers --------------------------------------------------------------

    def _emit(self, block: ReadBlock, data: list[Any]) -> None:
        base = self.profile.defaults.address_base
        resolution = self.sunspec
        if resolution is not None:  # scale factors first, values below depend on them
            for p in block.points:
                if resolution.is_hidden(p.id):
                    raw = decode_point(p, self.profile.defaults, block.slice_for(p, base, data))
                    resolution.store_sf(p.id, raw)
        for p in block.points:
            if resolution is not None and resolution.is_hidden(p.id):
                continue
            try:
                value = decode_point(p, self.profile.defaults, block.slice_for(p, base, data))
            except CodecError as err:
                self._point_error(p, str(err))
                continue
            if resolution is not None:
                value = resolution.apply(p, value)
            self.diag.unreadable.pop(p.id, None)
            self.last_values[p.id] = value
            self.sink.publish_point(self.device_id, p, value)

    def _calculate(self) -> None:
        """Work out the calculated points from the last values and hand them to the sink."""
        for point, tree, inputs in self._calculated:
            values: dict[str, float] = {}
            for name in inputs:
                value = self.last_values.get(name)
                if isinstance(value, bool):
                    value = int(value)
                if not isinstance(value, int | float):
                    break  # an input has no value (yet): no result
                values[name] = value
            else:
                result = evaluate_formula(tree, values)
                if result is None:
                    continue
                if point.precision is None:
                    result = round(result, 6)  # no 0.30000000000000004 in MQTT
                self.last_values[point.id] = result
                self.sink.publish_point(self.device_id, point, result)

    def _no_answer(self, blocks: list[ReadBlock], i: int) -> bool:
        """A read got no answer at all. If the device answers other requests, the request
        itself is the problem: split a merged block, give up a single point.

        True: the device has answered something else since this block failed first, so the
        poll may go on after a reconnect. False: treat it as a connection failure.
        """
        block = blocks[i]
        key = (block.register_type, block.start, block.count)
        state = self._silent.setdefault(key, [0, self._reads_ok])
        state[0] += 1
        count, alive = state[0], self._reads_ok > state[1]
        if alive:
            self.backoff.reset()  # no need to wait longer and longer
        if len(block.points) > 1 and count >= SILENT_SPLIT_AFTER:
            log.warning(
                "%s: keine Antwort auf %s %d..%d – lese die Punkte einzeln",
                self.device_id,
                block.register_type.value,
                block.start,
                block.start + block.count - 1,
            )
            blocks[i : i + 1] = split_block(block, self.profile.defaults.address_base)
        elif len(block.points) == 1 and count >= SILENT_SKIP_AFTER and alive:
            point = block.points[0]
            self._point_error(point, "keine Antwort vom Gerät")
            log.warning(
                "%s: Punkt %r (%s %d) bekommt keine Antwort – wird bis zum Neustart "
                "nicht mehr abgefragt",
                self.device_id,
                point.id,
                block.register_type.value,
                block.start,
            )
            self.skipped_points.append(point.id)
            self.diag.unreadable.pop(point.id, None)
            self.diag.last_error = None  # shown as "skipped" from now on
            del blocks[i]
        elif self.sunspec is None:
            # try the other blocks first next time - this one may be the only bad one
            blocks.append(blocks.pop(i))
        return alive

    def _point_error(self, point: Point, message: str) -> None:
        self.diag.errors += 1
        self.diag.last_error = f"{point.id}: {message}"
        level = logging.DEBUG if point.id in self.diag.unreadable else logging.WARNING
        log.log(level, "%s: Punkt %r nicht lesbar: %s", self.device_id, point.id, message)
        self.diag.unreadable[point.id] = message

    async def _failed(self, err: Exception, stop: asyncio.Event) -> None:
        self._failures += 1
        self.diag.errors += 1
        self.diag.last_error = str(err)
        self._clean_polls = 0
        self._note_drop()
        await self.client.close()
        delay = self.backoff.next()
        log.warning(
            "%s: %s (Versuch %d, nächster in %.0f s)", self.device_id, err, self._failures, delay
        )
        if self._failures >= OFFLINE_AFTER_FAILURES:
            self._set_connected(False)
        self._publish_diag(force=True)
        await _sleep(delay, stop)

    def _note_drop(self) -> None:
        """The connection is gone. If it had worked before, remember when: a connection
        that is cut again and again points to a second client on the device."""
        if self._polls_since_connect > 0:
            now = time.monotonic()
            self._drops = [t for t in self._drops if now - t < DROP_WINDOW] + [now]
            if len(self._drops) >= DROP_HINT_AFTER and self.diag.hint is None:
                self.diag.hint = DROP_HINT
                log.warning("%s: %s", self.device_id, DROP_HINT)
        self._polls_since_connect = 0

    def _set_connected(self, online: bool) -> None:
        self.diag.connected = online
        if self.online is not online:
            self.online = online
            if not online:
                if self.cache is not None:
                    self.cache.invalidate()
                log.error("%s: offline nach %d Fehlversuchen", self.device_id, self._failures)
            self.sink.publish_availability(self.device_id, online)
            self._publish_diag(force=True)

    def _publish_diag(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_diag >= DIAG_INTERVAL:
            self._last_diag = now
            self.sink.publish_diag(self.device_id, self.diag.as_dict())


async def _sleep(seconds: float, stop: asyncio.Event) -> bool:
    """Sleep, but wake up early when `stop` is set. Returns True if stopped."""
    if seconds > 0:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=seconds)
    return stop.is_set()
