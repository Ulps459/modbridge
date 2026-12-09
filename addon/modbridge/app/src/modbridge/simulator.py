"""Modbus TCP server that simulates a device from a profile.

Every point with a known address gets a plausible, slowly changing value
(random walk within a unit-based range, counters that only increase, rarely
toggling bits). Writable points (access: rw) accept writes and keep the value;
writes to read-only points or values outside write.allowed/min/max are answered
with a Modbus exception, like a strict real device.

Values are encoded with modbridge's own codec, so byte/word order of the profile
is honoured. Points with address TODO or SunSpec points are skipped.

Usage:
    python -m modbridge.simulator --profile demo_heatpump [--port 5020]
    python -m modbridge.simulator --sunspec [1,103,160]   # fake SunSpec inverter
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import logging
import math
import random
import socket
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pymodbus import FramerType
from pymodbus.constants import ExcCodes
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType as SimType
from pymodbus.simulator import SimData, SimDevice
from pymodbus.simulator.simutils import SimUtils

from modbridge.modbus.codec import (
    CodecError,
    apply_scale,
    decode_point,
    encode_point,
    encode_raw,
)
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file, load_profiles
from modbridge.profiles.model import DataType, Point, Profile, RegisterType

log = logging.getLogger("modbridge.simulator")

DEFAULT_PORT = 5020
TICK_SECONDS = 1.0

# Function code -> register type
_FC_REGISTER = {
    1: RegisterType.COIL,
    5: RegisterType.COIL,
    15: RegisterType.COIL,
    2: RegisterType.DISCRETE_INPUT,
    3: RegisterType.HOLDING,
    6: RegisterType.HOLDING,
    16: RegisterType.HOLDING,
    22: RegisterType.HOLDING,
    23: RegisterType.HOLDING,
    4: RegisterType.INPUT,
}

# Plausible ranges for read-only numbers by unit (engineering values).
_UNIT_RANGES: dict[str, tuple[float, float]] = {
    "°C": (25.0, 45.0),
    "K": (2.0, 8.0),
    "%": (10.0, 90.0),
    "bar": (1.5, 2.5),
    "W": (300.0, 3000.0),
    "kW": (1.0, 9.0),
    "V": (226.0, 234.0),
    "A": (0.5, 12.0),
    "Hz": (49.95, 50.05),
    "l/min": (8.0, 20.0),
    "rpm": (800.0, 3000.0),
}
_DEFAULT_RANGE = (10.0, 90.0)

_INT_LIMITS = {
    DataType.UINT16: (0, 2**16 - 1),
    DataType.INT16: (-(2**15), 2**15 - 1),
    DataType.INT8: (-128, 127),
    DataType.UINT32: (0, 2**32 - 1),
    DataType.INT32: (-(2**31), 2**31 - 1),
    DataType.UINT64: (0, 2**64 - 1),
    DataType.INT64: (-(2**63), 2**63 - 1),
}


@dataclass
class _Slot:
    point: Point
    start: int  # protocol address
    count: int  # registers (1 for bits)


def _stable_fraction(text: str) -> float:
    """Deterministic 0..1 value per point id (gives each point its own base value)."""
    return (zlib.crc32(text.encode()) % 1000) / 1000


def _value_range(point: Point) -> tuple[float, float]:
    pid = point.id.lower()
    if point.unit == "°C" and any(k in pid for k in ("aussen", "outdoor", "outside")):
        return (-5.0, 15.0)
    if point.unit == "°C" and any(k in pid for k in ("warmwasser", "ww_", "dhw")):
        return (42.0, 52.0)
    return _UNIT_RANGES.get(point.unit or "", _DEFAULT_RANGE)


def quantize(point: Point, value: float) -> float | int:
    """Snap a value to what the point's type/scale can represent."""
    assert point.type is not None
    if point.type.is_float:
        return float(f"{value:.7g}")
    raw = round((value - point.offset) / point.scale)
    lo, hi = _INT_LIMITS[point.type]
    return apply_scale(min(max(raw, lo), hi), point.scale, point.offset)


class SimulatedDevice:
    """Holds the simulated values of one profile and serves them via pymodbus."""

    def __init__(
        self, profile: Profile, seed: int | None = None, fixed: dict[str, object] | None = None
    ) -> None:
        self.profile = profile
        self.fixed = dict(fixed or {})  # point id -> constant value (never simulated)
        self.defaults = profile.defaults
        self.rng = random.Random(seed)
        self.values: dict[str, object] = {}
        self.slots: dict[RegisterType, list[_Slot]] = {t: [] for t in RegisterType}
        self.skipped: list[Point] = []

        for p in profile.points:
            if p.is_todo or p.is_sunspec or p.type is None:
                self.skipped.append(p)
                continue
            start = p.protocol_address(self.defaults.address_base)
            count = 1 if p.register_type.is_bit else p.register_count
            self.slots[p.register_type].append(_Slot(p, start, count))
            self.values[p.id] = self.fixed[p.id] if p.id in self.fixed else self._initial_value(p)
        for slots in self.slots.values():
            slots.sort(key=lambda s: s.start)
        self._check_overlaps()

    # --- setup ----------------------------------------------------------------

    def _check_overlaps(self) -> None:
        for rtype, slots in self.slots.items():
            for a, b in itertools.pairwise(slots):
                if a.start + a.count > b.start:
                    raise ValueError(
                        f"Profil {self.profile.id!r}: {rtype} {a.point.id!r} und "
                        f"{b.point.id!r} überlappen sich"
                    )

    def _initial_value(self, p: Point) -> object:
        t = p.type
        if t is DataType.BITFIELD:
            assert p.bits is not None
            return {b.id: b.invert for b in p.bits.values()}  # "no fault" state
        if t is DataType.BOOL:
            return False
        if t is DataType.STRING:
            assert p.length is not None
            if p.is_writable:
                return ""
            return f"SIM-{zlib.crc32(p.id.encode()) % 10**6:06d}"[: p.length * 2]
        if p.is_writable:
            w = p.write
            if w is not None and w.allowed is not None:
                return quantize(p, w.allowed[0])
            if w is not None and w.min is not None and w.max is not None:
                return quantize(p, (w.min + w.max) / 2)
            return quantize(p, 0)
        if p.options:
            return next(iter(p.options))
        if p.state_class == "total_increasing":
            return quantize(p, 1000 + 4000 * _stable_fraction(p.id))
        lo, hi = _value_range(p)
        return quantize(p, lo + (hi - lo) * (0.3 + 0.4 * _stable_fraction(p.id)))

    def build_simdevice(self, unit_id: int | None = None) -> SimDevice:
        """pymodbus device with one block per register type; content comes from `values`."""
        blocks: list[list[SimData]] = []
        for rtype in (
            RegisterType.COIL,
            RegisterType.DISCRETE_INPUT,
            RegisterType.HOLDING,
            RegisterType.INPUT,
        ):
            slots = self.slots[rtype]
            if rtype.is_bit:
                if slots:
                    span = slots[-1].start - slots[0].start + 1
                    blocks.append(
                        [SimData(slots[0].start, values=[False] * span, datatype=SimType.BITS)]
                    )
                else:  # pymodbus needs a non-empty block; unknown addresses are rejected in _action
                    blocks.append([SimData(0, values=[False], datatype=SimType.BITS)])
            elif slots:
                span = slots[-1].start + slots[-1].count - slots[0].start
                blocks.append(
                    [SimData(slots[0].start, count=span, values=0, datatype=SimType.REGISTERS)]
                )
            else:
                blocks.append([SimData(0, datatype=SimType.INVALID)])
        unit = self.defaults.unit_id if unit_id is None else unit_id
        return SimDevice(
            id=unit,
            simdata=(blocks[0], blocks[1], blocks[2], blocks[3]),
            use_bit_addressing=True,
            action=self._action,
        )

    # --- encoding -------------------------------------------------------------

    def encode(self, p: Point) -> list[int] | list[bool]:
        value = self.values[p.id]
        if p.type is DataType.BITFIELD:
            assert p.bits is not None and isinstance(value, dict)
            raw = 0
            for n, bit in p.bits.items():
                if bool(value[bit.id]) != bit.invert:
                    raw |= 1 << n
            return encode_raw(
                raw, DataType.UINT16, self.defaults.byte_order, self.defaults.word_order
            )
        return encode_point(p, self.defaults, value)

    def _sync_registers(
        self, rtype: RegisterType, start_address: int, registers: list[int]
    ) -> None:
        """Write the current simulated values into the pymodbus register block (in place)."""
        slots = self.slots[rtype]
        if not slots:
            return
        if rtype.is_bit:
            bits = SimUtils.registersToBits(registers)
            base = start_address * 16
            for s in slots:
                bits[s.start - base] = bool(self.encode(s.point)[0])
            registers[:] = SimUtils.bitsToRegisters(bits)
        else:
            for s in slots:
                offset = s.start - start_address
                registers[offset : offset + s.count] = self.encode(s.point)

    # --- pymodbus callback ----------------------------------------------------

    async def _action(
        self,
        function_code: int,
        start_address: int,
        address: int,
        count: int,
        registers: list[int],
        set_values: list[int] | list[bool] | None,
    ) -> ExcCodes | None:
        rtype = _FC_REGISTER.get(function_code)
        if rtype is None:
            return ExcCodes.ILLEGAL_FUNCTION
        if not self.slots[rtype]:
            return ExcCodes.ILLEGAL_ADDRESS
        if set_values:
            result = self._handle_write(rtype, address, list(set_values))
            if result is not None:
                return result
        self._sync_registers(rtype, start_address, registers)
        return None

    def _handle_write(
        self, rtype: RegisterType, address: int, values: list[Any]
    ) -> ExcCodes | None:
        end = address + len(values)
        touched = [s for s in self.slots[rtype] if s.start < end and s.start + s.count > address]
        covered = sum(s.count for s in touched)
        # Every written address must belong to a writable point, and points are written whole.
        if not touched or covered != len(values):
            log.warning(
                "Schreibzugriff abgelehnt: %s %d..%d gehört zu keinem Punkt",
                rtype,
                address,
                end - 1,
            )
            return ExcCodes.ILLEGAL_ADDRESS
        updates: dict[str, object] = {}
        for s in touched:
            p = s.point
            if not p.is_writable or s.start < address or s.start + s.count > end:
                log.warning("Schreibzugriff abgelehnt: %r ist nicht (vollständig) schreibbar", p.id)
                return ExcCodes.ILLEGAL_ADDRESS
            chunk = values[s.start - address : s.start - address + s.count]
            try:
                new = decode_point(p, self.defaults, chunk)
            except CodecError:
                return ExcCodes.ILLEGAL_VALUE
            if not self._write_allowed(p, new):
                log.warning("Schreibzugriff abgelehnt: %r = %r außerhalb der Grenzen", p.id, new)
                return ExcCodes.ILLEGAL_VALUE
            updates[p.id] = new
        for pid, accepted in updates.items():
            log.info("Schreibzugriff: %s = %r (vorher %r)", pid, accepted, self.values[pid])
            self.values[pid] = accepted
        return None

    @staticmethod
    def _write_allowed(p: Point, value: object) -> bool:
        w = p.write
        if w is None or not isinstance(value, int | float) or isinstance(value, bool):
            return True
        if w.allowed is not None:
            return any(math.isclose(value, a, abs_tol=1e-9) for a in w.allowed)
        if w.min is not None and w.max is not None:
            return w.min - 1e-9 <= value <= w.max + 1e-9
        return True

    # --- simulation -----------------------------------------------------------

    def tick(self) -> None:
        """Advance the simulation by one step (read-only points only)."""
        rng = self.rng
        for slots in self.slots.values():
            for s in slots:
                p = s.point
                if p.is_writable or p.id in self.fixed:
                    continue
                self.values[p.id] = self._next_value(p, self.values[p.id], rng)

    def _next_value(self, p: Point, current: object, rng: random.Random) -> object:
        t = p.type
        if t is DataType.STRING:
            return current
        if t is DataType.BITFIELD:
            assert p.bits is not None and isinstance(current, dict)
            return {
                b.id: self._next_bool(b.device_class, current[b.id], b.invert, rng)
                for b in p.bits.values()
            }
        if t is DataType.BOOL:
            return self._next_bool(p.device_class, bool(current), False, rng)
        if p.options:
            if rng.random() < 1 / 120:
                return rng.choice(list(p.options))
            return current
        assert isinstance(current, int | float)
        if p.state_class == "total_increasing":
            step = max(p.scale, 0.001) * rng.choice((0, 0, 1, 2))
            return quantize(p, current + step)
        lo, hi = _value_range(p)
        mid, width = (lo + hi) / 2, hi - lo
        new = current + (rng.random() - 0.5) * 0.04 * width + 0.02 * (mid - current)
        return quantize(p, min(max(new, lo), hi))

    @staticmethod
    def _next_bool(
        device_class: str | None, current: bool, invert: bool, rng: random.Random
    ) -> bool:
        """Faults (device_class problem) are rare and clear quickly; other bits toggle sometimes."""
        normal = invert  # decoded "ok" state (True for inverted bits)
        if device_class == "problem":
            if current == normal:
                return (not normal) if rng.random() < 1 / 900 else current
            return normal if rng.random() < 1 / 20 else current
        return (not current) if rng.random() < 1 / 90 else current


# --- SunSpec -------------------------------------------------------------------------

SUNSPEC_BASE = 40000
DEFAULT_SUNSPEC_MODELS = (1, 103, 160)
# Fixed scale factors of the simulated device (raw = value / 10^SF)
_SIM_SF = {
    "A_SF": -2,
    "V_SF": -1,
    "Hz_SF": -2,
    "PF_SF": -2,
    "Tmp_SF": -1,
    "DCA_SF": -2,
    "DCV_SF": -1,
}


def sunspec_profile(
    models: tuple[int, ...] = DEFAULT_SUNSPEC_MODELS,
    manufacturer: str = "modbridge",
    model_name: str = "SunSpec-Demo",
    serial: str = "SIM0001",
    blocks: int = 2,
) -> tuple[Profile, dict[str, object]]:
    """Simulator profile of a SunSpec device built from the official model definitions.

    Returns (profile, fixed values). Marker, model headers, scale factors and strings
    are constant; measured values change slowly. Models with a repeating group (e.g.
    160, MPPT modules) get `blocks` blocks; their points are named m<id>_<n>_<field>.
    """
    from modbridge.modbus.sunspec import END_ID, FieldDef, load_model

    points: list[dict[str, Any]] = []
    fixed: dict[str, object] = {}

    def add(pid: str, address: int, dtype: str, value: object = None, **extra: Any) -> None:
        points.append(
            {
                "id": pid,
                "name": pid,
                "register": "holding",
                "address": address,
                "type": dtype,
                **extra,
            }
        )
        if value is not None:
            fixed[pid] = value

    add("sunspec_marker", SUNSPEC_BASE, "uint32", 0x53756E53)
    addr = SUNSPEC_BASE + 2
    strings = {"Mn": manufacturer, "Md": model_name, "Opt": "", "Vr": "1.0", "SN": serial}
    for mid in models:
        mdef = load_model(mid)
        if mdef is None:
            raise SystemExit(f"SunSpec-Modell {mid} unbekannt")
        sfs = {n: _SIM_SF.get(n, 0) for n, f in mdef.fields.items() if f.type == "sunssf"}
        n_blocks = blocks if mdef.group is not None else 0
        length = mdef.length + (n_blocks * mdef.group.length if mdef.group is not None else 0)
        fields: list[tuple[str, int, FieldDef, int | None]] = [
            (f"m{mid}_", addr, f, None) for f in mdef.fields.values()
        ]
        for n in range(1, n_blocks + 1):
            assert mdef.group is not None
            start = addr + 2 + mdef.length + (n - 1) * mdef.group.length
            fields += [(f"m{mid}_{n}_", start, f, n) for f in mdef.group.fields.values()]
        for prefix, start, f, block in fields:
            pid = f"{prefix}{f.name.lower()}"
            a = start + f.offset
            if block is not None and f.name == "ID":
                add(pid, a, "uint16", block)
            elif f.name == "ID":
                add(pid, a, "uint16", mid)
            elif f.name == "L":
                add(pid, a, "uint16", length)
            elif f.name == "N" and f.type == "count":
                add(pid, a, "uint16", n_blocks)
            elif f.type == "pad":
                continue
            elif f.type == "string":
                text = strings.get(f.name, "") if mid == 1 else ""
                add(pid, a, "string", text[: f.size * 2], length=f.size)
            elif f.type == "sunssf":
                add(pid, a, "int16", sfs[f.name])
            elif f.type in ("enum16", "bitfield16", "count", "enum32", "bitfield32"):
                add(pid, a, "uint32" if f.size == 2 else "uint16", 4 if f.name == "St" else 0)
            elif f.name == "DA":
                add(pid, a, "uint16", 1)
            else:
                dtype = {
                    "int16": "int16",
                    "uint16": "uint16",
                    "acc32": "uint32",
                    "uint32": "uint32",
                    "int32": "int32",
                    "acc64": "uint64",
                    "float32": "float32",
                }.get(f.type)
                if dtype is None:
                    continue
                extra: dict[str, Any] = {}
                sf = sfs.get(f.sf) if isinstance(f.sf, str) else None
                if sf:
                    extra["scale"] = 10.0**sf
                if f.units:
                    extra["unit"] = {"C": "°C"}.get(f.units, f.units)
                if f.type.startswith("acc"):
                    extra["state_class"] = "total_increasing"
                add(pid, a, dtype, **extra)
        addr += 2 + length
    add("sunspec_end", addr, "uint16", END_ID)
    add("sunspec_end_l", addr + 1, "uint16", 0)
    profile = Profile.model_validate(
        {
            "id": "sunspec_sim",
            "manufacturer": manufacturer,
            "model": model_name,
            "points": points,
        }
    )
    return profile, fixed


async def run_simulation(
    device: SimulatedDevice, stop: asyncio.Event, tick: float = TICK_SECONDS
) -> None:
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=tick)
        device.tick()


def resolve_profile(name: str, profile_dirs: list[Path]) -> Profile:
    """Profile by file path or by id (searched in the given directories)."""
    path = Path(name)
    if path.suffix in (".yaml", ".yml") and path.exists():
        return load_profile_file(path)
    lib = load_profiles(profile_dirs)
    profile = lib.get(name)
    if profile is None:
        known = ", ".join(sorted(lib.profiles)) or "keine"
        raise SystemExit(f"Profil {name!r} nicht gefunden. Verfügbar: {known}")
    return profile


def port_in_use(host: str, port: int) -> bool:
    """True if something already listens on host:port.

    Needed because pymodbus binds with SO_REUSEADDR, which on Windows lets a second
    server silently share the port instead of failing.
    """
    target = "127.0.0.1" if host in ("", "0.0.0.0") else host
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((target, port)) == 0


async def serve(
    profile: Profile,
    host: str,
    port: int,
    unit_id: int | None = None,
    seed: int | None = None,
    fixed: dict[str, object] | None = None,
    framer: str = "tcp",
) -> None:
    if port_in_use(host, port):
        raise SystemExit(f"Port {port} ist bereits belegt – läuft schon ein Simulator?")
    device = SimulatedDevice(profile, seed=seed, fixed=fixed)
    # like many real devices: no answer for unknown unit ids
    server = ModbusTcpServer(
        device.build_simdevice(unit_id),
        address=(host, port),
        ignore_missing_devices=True,
        framer=FramerType.RTU if framer == "rtu" else FramerType.SOCKET,
    )
    unit = profile.defaults.unit_id if unit_id is None else unit_id
    log.info(
        "Simulator für %r (%s) läuft auf %s:%d, Unit-ID %d, %d Punkte (%d übersprungen: %s)",
        profile.id,
        profile.model,
        host or "0.0.0.0",
        port,
        unit,
        len(device.values),
        len(device.skipped),
        ", ".join(p.id for p in device.skipped) or "-",
    )
    stop = asyncio.Event()
    sim_task = asyncio.create_task(run_simulation(device, stop))
    try:
        await server.serve_forever()
    finally:
        stop.set()
        await sim_task
        await server.shutdown()  # type: ignore[no-untyped-call]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m modbridge.simulator",
        description="Simuliert ein Gerät aus einem Profil als Modbus-TCP-Server.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--profile", help="Profil-ID oder Pfad zu einer YAML-Datei")
    source.add_argument(
        "--sunspec",
        nargs="?",
        const=",".join(map(str, DEFAULT_SUNSPEC_MODELS)),
        metavar="MODELLE",
        help="SunSpec-Gerät simulieren, z. B. --sunspec 1,103,160",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind-Adresse (Standard: 0.0.0.0)")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"TCP-Port (Standard: {DEFAULT_PORT})"
    )
    parser.add_argument(
        "--unit-id", type=int, default=None, help="Unit-ID (Standard: aus dem Profil)"
    )
    parser.add_argument(
        "--profile-dir",
        type=Path,
        action="append",
        default=None,
        help="Zusätzlicher Profilordner (mehrfach möglich, überschreibt mitgelieferte)",
    )
    parser.add_argument(
        "--seed", type=int, default=None, help="Zufalls-Seed für reproduzierbare Werte"
    )
    parser.add_argument(
        "--framer",
        choices=["tcp", "rtu"],
        default="tcp",
        help="tcp = Modbus TCP (Standard), rtu = RTU über TCP wie ein serieller Wandler",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("pymodbus").setLevel(logging.ERROR)  # hide deprecation/info noise

    fixed = None
    if args.sunspec:
        models = tuple(int(m) for m in args.sunspec.split(",") if m.strip())
        profile, fixed = sunspec_profile(models)
    else:
        profile = resolve_profile(args.profile, [BUNDLED_PROFILE_DIR, *(args.profile_dir or [])])
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(
            serve(profile, args.host, args.port, args.unit_id, args.seed, fixed, args.framer)
        )


if __name__ == "__main__":
    main()
