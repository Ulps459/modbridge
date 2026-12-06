"""SunSpec detection & model reading (scale factors applied automatically).

A SunSpec device starts with the marker "SunS" (0x5375 0x6E53) at one of the base
addresses 40000, 0 or 50000, followed by a chain of models: [ID, L, L registers...]
and the end marker ID 0xFFFF. Model definitions are the official SunSpec JSON files
in `sunspec_models/` (Apache-2.0).

Profile points use `sunspec_model` + `field` instead of a fixed address. After the
device is connected, `resolve_profile` turns them into concrete points (address and
type from the model definition) plus hidden scale-factor points; `SunSpecResolution`
then applies value * 10^SF and maps "not implemented" values to None.
A model may end with one repeating group (e.g. the MPPT modules of model 160): a point
with `sunspec_index: n` (1-based) reads `field` from the n-th block of that group.
Nested or several groups are not supported. SunSpec points are read-only.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from modbridge.modbus.client import DeviceClient, ModbusReadError
from modbridge.modbus.codec import DecodedValue, decode_raw
from modbridge.modbus.planner import ReadBlock
from modbridge.profiles.model import DataType, Point, Profile, RegisterType

log = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).parent / "sunspec_models"
MARKER = [0x5375, 0x6E53]  # "SunS"
BASE_ADDRESSES = (40000, 0, 50000)
END_ID = 0xFFFF
MAX_MODELS = 64
HIDDEN_PREFIX = "_sf_"

# SunSpec type -> (modbridge type, "not implemented" raw value or None)
_TYPES: dict[str, tuple[DataType, int | None]] = {
    "int16": (DataType.INT16, -0x8000),
    "sunssf": (DataType.INT16, -0x8000),
    "uint16": (DataType.UINT16, 0xFFFF),
    "enum16": (DataType.UINT16, 0xFFFF),
    "bitfield16": (DataType.UINT16, 0xFFFF),
    "count": (DataType.UINT16, 0),
    "int32": (DataType.INT32, -0x80000000),
    "uint32": (DataType.UINT32, 0xFFFFFFFF),
    "acc32": (DataType.UINT32, 0),
    "enum32": (DataType.UINT32, 0xFFFFFFFF),
    "bitfield32": (DataType.UINT32, 0xFFFFFFFF),
    "acc64": (DataType.UINT64, 0),
    "uint64": (DataType.UINT64, 0xFFFFFFFFFFFFFFFF),
    "int64": (DataType.INT64, -0x8000000000000000),
    "float32": (DataType.FLOAT32, None),  # NaN = not implemented (codec -> None)
    "string": (DataType.STRING, None),
}


# SunSpec unit names -> the units Home Assistant expects
_UNITS = {"C": "°C", "Pct": "%", "%WHRtg": "%", "Secs": "s", "var": "var", "VAr": "var"}


def ha_unit(unit: str | None) -> str | None:
    return _UNITS.get(unit, unit) if unit else None


class SunSpecError(Exception):
    """SunSpec problem; message is meant for the user (German)."""


# --- model definitions -----------------------------------------------------------------


@dataclass(frozen=True)
class FieldDef:
    name: str
    type: str
    size: int
    offset: int  # registers from the model ID register
    sf: str | int | None = None
    units: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class GroupDef:
    """The repeating group at the end of a model; field offsets count from a block start."""

    name: str
    length: int  # registers per block
    fields: dict[str, FieldDef]


@dataclass(frozen=True)
class ModelDef:
    id: int
    name: str
    label: str
    length: int  # L: registers after ID and L (fixed part)
    fields: dict[str, FieldDef]
    group: GroupDef | None = None

    def blocks_in(self, device_length: int) -> int:
        """Number of repeating blocks a device with model length L provides."""
        if self.group is None or self.group.length == 0:
            return 0
        return max(0, device_length - self.length) // self.group.length


def _fields(points: list[dict[str, Any]]) -> tuple[dict[str, FieldDef], int]:
    fields: dict[str, FieldDef] = {}
    offset = 0
    for p in points:
        fields[p["name"]] = FieldDef(
            p["name"],
            p["type"],
            int(p["size"]),
            offset,
            p.get("sf"),
            p.get("units"),
            p.get("label"),
        )
        offset += int(p["size"])
    return fields, offset


@cache
def load_model(model_id: int) -> ModelDef | None:
    path = MODELS_DIR / f"model_{model_id}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    group = data["group"]
    fields, size = _fields(group["points"])
    repeating = None
    subgroups = group.get("groups") or []
    if len(subgroups) == 1 and not subgroups[0].get("groups"):
        gfields, gsize = _fields(subgroups[0]["points"])
        repeating = GroupDef(subgroups[0]["name"], gsize, gfields)
    label = group.get("label", group["name"])
    return ModelDef(model_id, group["name"], label, size - 2, fields, repeating)


def field_def(model_id: int, name: str, index: int | None = None) -> FieldDef:
    """Definition of a field: fixed part, or (with `index`) the repeating group."""
    model = load_model(model_id)
    if model is None:
        raise SunSpecError(f"SunSpec-Modell {model_id} ist nicht bekannt (sunspec_models/)")
    if index is not None:
        if model.group is None:
            raise SunSpecError(
                f"SunSpec-Modell {model_id} hat keine Wiederholblöcke (sunspec_index weglassen)"
            )
        fdef = model.group.fields.get(name)
        if fdef is None:
            raise SunSpecError(
                f"Feld {name!r} gibt es im Wiederholblock von SunSpec-Modell {model_id} nicht"
            )
        if fdef.type == "pad":
            raise SunSpecError(f"Feld {name!r} in Modell {model_id} ist kein Messwert")
        return fdef
    fdef = model.fields.get(name)
    if fdef is None:
        hint = ""
        if model.group is not None and name in model.group.fields:
            hint = " – es liegt im Wiederholblock: 'sunspec_index' angeben"
        raise SunSpecError(
            f"Feld {name!r} gibt es in SunSpec-Modell {model_id} nicht (fester Teil){hint}"
        )
    if fdef.type == "pad" or fdef.name in ("ID", "L"):
        raise SunSpecError(f"Feld {name!r} in Modell {model_id} ist kein Messwert")
    return fdef


def check_profile(profile: Profile) -> list[str]:
    """Problems with the SunSpec points of a profile (checked without a device)."""
    problems = []
    has_sunspec = any(p.is_sunspec for p in profile.points)
    d = profile.defaults
    if has_sunspec and (d.byte_order, d.word_order) != ("big", "big"):
        problems.append("SunSpec verlangt byte_order: big und word_order: big")
    for p in profile.points:
        if not p.is_sunspec:
            continue
        if p.access != "r":
            problems.append(f"{p.id}: SunSpec-Punkte sind nur lesbar (access: r)")
        try:
            fdef = field_def(p.sunspec_model, p.field, p.sunspec_index)  # type: ignore[arg-type]
        except SunSpecError as err:
            problems.append(f"{p.id}: {err}")
            continue
        if fdef.type not in _TYPES:
            problems.append(f"{p.id}: SunSpec-Typ {fdef.type!r} nicht unterstützt")
        if p.scale != 1.0 or p.offset != 0.0:
            problems.append(f"{p.id}: scale/offset nicht angeben – SunSpec liefert Scale-Factors")
    return problems


def field_unit(point: Point) -> str | None:
    """Unit of a SunSpec point: from the profile, else from the model definition."""
    if point.unit or not point.is_sunspec:
        return point.unit
    try:
        fdef = field_def(point.sunspec_model, point.field, point.sunspec_index)  # type: ignore[arg-type]
        return ha_unit(fdef.units)
    except SunSpecError:
        return None


# --- device map ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoundModel:
    id: int
    start: int  # protocol address of the ID register
    length: int


@dataclass
class SunSpecMap:
    base: int
    models: list[FoundModel] = field(default_factory=list)

    def find(self, model_id: int) -> FoundModel | None:
        return next((m for m in self.models if m.id == model_id), None)

    def summary(self) -> str:
        return ", ".join(str(m.id) for m in self.models)


async def _read(client: DeviceClient, start: int, count: int) -> list[int]:
    block = ReadBlock(RegisterType.HOLDING, start, count, "sunspec", ())
    return list(await client.read(block))  # type: ignore[arg-type]


async def detect(client: DeviceClient) -> SunSpecMap | None:
    """Find the SunSpec marker and walk the model chain. None if not a SunSpec device."""
    for base in BASE_ADDRESSES:
        try:
            if await _read(client, base, 2) != MARKER:
                continue
        except ModbusReadError:
            continue
        smap = SunSpecMap(base)
        addr = base + 2
        for _ in range(MAX_MODELS):
            try:
                model_id, length = await _read(client, addr, 2)
            except ModbusReadError:
                break  # some devices end the chain without 0xFFFF
            if model_id == END_ID or model_id == 0:
                break
            smap.models.append(FoundModel(model_id, addr, length))
            addr += 2 + length
            if addr > 0xFFFF:
                break
        log.info("SunSpec bei %d erkannt, Modelle: %s", base, smap.summary() or "keine")
        return smap
    return None


async def read_common(client: DeviceClient, smap: SunSpecMap) -> dict[str, str]:
    """Manufacturer, model, options, version, serial number from model 1."""
    common = smap.find(1)
    if common is None:
        return {}
    mdef = load_model(1)
    assert mdef is not None
    regs = await _read(client, common.start, min(2 + common.length, 125))
    result = {}
    for name in ("Mn", "Md", "Opt", "Vr", "SN"):
        f = mdef.fields[name]
        chunk = regs[f.offset : f.offset + f.size]
        if len(chunk) == f.size:
            result[name] = str(decode_raw(chunk, DataType.STRING))
    return result


# --- resolving profile points ---------------------------------------------------------


@dataclass
class _Meta:
    sunspec_type: str
    sf_point: str | None  # hidden point id of the scale factor
    sf_fixed: int | None


@dataclass
class SunSpecResolution:
    """Turns raw decoded values of resolved points into final values."""

    meta: dict[str, _Meta] = field(default_factory=dict)
    sf_values: dict[str, int | None] = field(default_factory=dict)

    @staticmethod
    def is_hidden(point_id: str) -> bool:
        return point_id.startswith(HIDDEN_PREFIX)

    def store_sf(self, point_id: str, raw: DecodedValue) -> None:
        self.sf_values[point_id] = None if raw in (None, -0x8000) else int(raw)  # type: ignore[arg-type]

    def apply(self, point: Point, raw: DecodedValue) -> DecodedValue:
        meta = self.meta.get(point.id)
        if meta is None:
            return raw
        if raw is None or isinstance(raw, bool | dict):
            return raw
        if isinstance(raw, str):
            return raw or None
        not_impl = _TYPES[meta.sunspec_type][1]
        if not_impl is not None and raw == not_impl:
            return None
        sf = meta.sf_fixed
        if meta.sf_point is not None:
            sf = self.sf_values.get(meta.sf_point)
            if sf is None:
                return None  # scale factor missing/not implemented -> value unusable
        if sf is None or sf == 0:
            value: float | int = raw
        else:
            value = raw * 10.0**sf
            value = round(value, max(0, -sf)) if sf < 0 else int(value)
        if point.precision is not None and isinstance(value, float):
            value = round(value, point.precision)
        if isinstance(value, float) and math.isnan(value):
            return None
        return value


def resolve_profile(
    profile: Profile, smap: SunSpecMap
) -> tuple[Profile, SunSpecResolution, list[str]]:
    """Replace SunSpec points by concrete points (+ hidden scale-factor points).

    Returns (resolved profile, resolution, problems). Points whose model is not on the
    device are dropped and reported in `problems`.
    """
    resolution = SunSpecResolution()
    problems: list[str] = []
    new_points: list[dict[str, Any]] = []
    hidden: dict[str, dict[str, Any]] = {}

    base = profile.defaults.address_base
    for p in profile.points:
        if not p.is_sunspec:
            data = p.model_dump(by_alias=True, exclude_none=True)
            if isinstance(p.address, int):
                data["address"] = p.protocol_address(base)  # resolved profile uses base 0
            new_points.append(data)
            continue
        found = smap.find(p.sunspec_model)  # type: ignore[arg-type]
        if found is None:
            problems.append(
                f"{p.id}: Modell {p.sunspec_model} nicht im Gerät (gefunden: {smap.summary()})"
            )
            continue
        try:
            fdef = field_def(found.id, p.field, p.sunspec_index)  # type: ignore[arg-type]
        except SunSpecError as err:
            problems.append(f"{p.id}: {err}")
            continue
        offset = fdef.offset
        if p.sunspec_index is not None:
            mdef = load_model(found.id)
            assert mdef is not None and mdef.group is not None
            blocks = mdef.blocks_in(found.length)
            if p.sunspec_index > blocks:
                problems.append(
                    f"{p.id}: Block {p.sunspec_index} von Modell {found.id} gibt es im Gerät "
                    f"nicht (vorhanden: {blocks})"
                )
                continue
            offset += 2 + mdef.length + (p.sunspec_index - 1) * mdef.group.length
        if offset + fdef.size > found.length + 2:
            problems.append(f"{p.id}: Feld {fdef.name} liegt außerhalb des Modells im Gerät")
            continue
        dtype, _ = _TYPES[fdef.type]
        data = p.model_dump(by_alias=True, exclude_none=True)
        for key in ("sunspec_model", "sunspec_index", "field", "scale", "offset"):
            data.pop(key, None)
        data.update(address=found.start + offset, type=dtype.value)
        if dtype is DataType.STRING:
            data["length"] = fdef.size
        if not p.unit and fdef.units:
            data["unit"] = ha_unit(fdef.units)
        new_points.append(data)

        sf_point, sf_fixed = None, None
        if isinstance(fdef.sf, int):
            sf_fixed = fdef.sf
        elif isinstance(fdef.sf, str):
            sdef = load_model(found.id).fields.get(fdef.sf)  # type: ignore[union-attr]
            if sdef is None:
                problems.append(f"{p.id}: Scale-Factor {fdef.sf} fehlt in Modell {found.id}")
                continue
            # one hidden SF point per poll class, so it is read together with the value
            poll = re.sub(r"[^a-z0-9_]", "_", p.poll.lower())
            sf_point = f"{HIDDEN_PREFIX}{found.id}_{sdef.name.lower()}_{poll}"
            hidden.setdefault(
                sf_point,
                {
                    "id": sf_point,
                    "name": f"SF {sdef.name}",
                    "register": "holding",
                    "address": found.start + sdef.offset,
                    "type": "int16",
                    "poll": p.poll,
                },
            )
        resolution.meta[p.id] = _Meta(fdef.type, sf_point, sf_fixed)

    data = profile.model_dump(by_alias=True, exclude_none=True)
    data["points"] = new_points + list(hidden.values())
    data["defaults"] = {**data["defaults"], "address_base": 0}
    return Profile.model_validate(data), resolution, problems
