"""Pydantic models for device profiles (the device library).

A point address may be the literal string "TODO" (address not yet known).
Such points are valid but marked incomplete and are skipped at runtime.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from modbridge.common import Duration
from modbridge.profiles.formula import names as formula_names
from modbridge.profiles.formula import parse as parse_formula

SLUG_PATTERN = r"^[a-z0-9_]+$"
TODO = "TODO"


class RegisterType(StrEnum):
    COIL = "coil"
    DISCRETE_INPUT = "discrete_input"
    INPUT = "input"
    HOLDING = "holding"

    @property
    def is_bit(self) -> bool:
        return self in (RegisterType.COIL, RegisterType.DISCRETE_INPUT)

    @property
    def is_writable(self) -> bool:
        return self in (RegisterType.COIL, RegisterType.HOLDING)


class DataType(StrEnum):
    BOOL = "bool"
    UINT16 = "uint16"
    INT16 = "int16"
    INT8 = "int8"  # one register, signed value in the low byte (read-only)
    UINT32 = "uint32"
    INT32 = "int32"
    FLOAT32 = "float32"
    FLOAT64 = "float64"
    UINT64 = "uint64"
    INT64 = "int64"
    STRING = "string"
    BITFIELD = "bitfield"

    @property
    def is_integer(self) -> bool:
        return self in _INTEGER_TYPES

    @property
    def is_numeric(self) -> bool:
        return self in _INTEGER_TYPES or self.is_float

    @property
    def is_float(self) -> bool:
        return self in (DataType.FLOAT32, DataType.FLOAT64)


_INTEGER_TYPES = {
    DataType.INT8,
    DataType.UINT16,
    DataType.INT16,
    DataType.UINT32,
    DataType.INT32,
    DataType.UINT64,
    DataType.INT64,
}

# Fixed register count per type (string: from `length`).
REGISTER_COUNT: dict[DataType, int] = {
    DataType.BOOL: 1,
    DataType.UINT16: 1,
    DataType.INT16: 1,
    DataType.INT8: 1,
    DataType.BITFIELD: 1,
    DataType.UINT32: 2,
    DataType.INT32: 2,
    DataType.FLOAT32: 2,
    DataType.FLOAT64: 4,
    DataType.UINT64: 4,
    DataType.INT64: 4,
}

ByteOrder = Literal["big", "little"]
Access = Literal["r", "rw", "w"]  # w: write-only register, never read
HaComponent = Literal["sensor", "binary_sensor", "number", "select", "switch", "text"]
StateClass = Literal["measurement", "total", "total_increasing"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ProfileDefaults(_Strict):
    port: int = Field(default=502, ge=1, le=65535)
    unit_id: int = Field(default=1, ge=0, le=255)
    address_base: Literal[0, 1] = 0
    byte_order: ByteOrder = "big"
    word_order: ByteOrder = "big"
    max_block: int = Field(default=100, ge=1, le=125)
    # how one holding register is written: "auto" = FC06, "fc16" = always FC16
    # (for devices that know "write multiple registers" only)
    write_function: Literal["auto", "fc16"] = "auto"
    gap_tolerance: int = Field(default=5, ge=0)
    # wait after connecting before the first request (devices that ignore an early one)
    connect_delay: Duration = Field(default=0.0, ge=0, le=30)


class WriteSpec(_Strict):
    allowed: list[float] | None = None
    min: float | None = None
    max: float | None = None
    rate_limit: Duration | None = None
    readback: bool = True
    confirm: bool = False

    @model_validator(mode="after")
    def _check(self) -> WriteSpec:
        has_range = self.min is not None or self.max is not None
        if self.allowed is not None and has_range:
            raise ValueError("write: entweder 'allowed' ODER 'min'/'max' angeben, nicht beides")
        if has_range and (self.min is None or self.max is None):
            raise ValueError("write: 'min' und 'max' müssen beide gesetzt sein")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("write: 'min' ist größer als 'max'")
        if self.allowed is not None and not self.allowed:
            raise ValueError("write: 'allowed' darf nicht leer sein")
        return self

    @property
    def has_constraint(self) -> bool:
        return self.allowed is not None or self.min is not None


class BitSpec(_Strict):
    id: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1)
    name_en: str | None = Field(default=None, min_length=1)  # see Point.name_en

    def label(self, language: str) -> str:
        return self.name_en if language == "en" and self.name_en else self.name

    device_class: str | None = None
    invert: bool = False


class Point(_Strict):
    id: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1)
    # English entity name for Home Assistant (language "en"); the German `name` is the
    # fallback and what the web UI shows
    name_en: str | None = Field(default=None, min_length=1)
    register_type: RegisterType = Field(alias="register")  # YAML key: register
    address: int | Literal["TODO"] | None = None
    sunspec_model: int | None = Field(default=None, ge=1)
    sunspec_index: int | None = Field(default=None, ge=1)  # block of a repeating group, from 1
    field: str | None = None
    type: DataType | None = None
    length: int | None = Field(default=None, ge=1, le=125)  # strings, in registers
    scale: float = 1.0
    offset: float = 0.0
    unit: str | None = None
    device_class: str | None = None
    state_class: StateClass | None = None
    poll: str = Field(default="normal", min_length=1)
    precision: int | None = Field(default=None, ge=0, le=10)
    access: Access = "r"
    ha_component: HaComponent | None = None
    # Home Assistant: section of the device page ("Konfiguration"/"Diagnose")
    entity_category: Literal["config", "diagnostic"] | None = None
    # False: the entity exists in Home Assistant but is switched off until the user enables it
    enabled_by_default: bool = True
    # value of this (text) point is shown in the device info of Home Assistant
    device_info: Literal["sw_version", "hw_version", "serial_number"] | None = None
    options: dict[int, str] | None = None
    write: WriteSpec | None = None
    bits: dict[int, BitSpec] | None = None

    @field_validator("address")
    @classmethod
    def _address_non_negative(cls, v: int | str | None) -> int | str | None:
        if isinstance(v, int) and v < 0:
            raise ValueError("Adresse darf nicht negativ sein")
        return v

    @model_validator(mode="after")
    def _check(self) -> Point:
        is_sunspec = self.sunspec_model is not None or self.field is not None
        if is_sunspec:
            if self.sunspec_model is None or self.field is None:
                raise ValueError("SunSpec: 'sunspec_model' und 'field' gehören zusammen")
            if self.address is not None:
                raise ValueError("SunSpec-Punkt: keine feste 'address' angeben")
        else:
            if self.sunspec_index is not None:
                raise ValueError("'sunspec_index' nur zusammen mit 'sunspec_model' und 'field'")
            if self.address is None:
                raise ValueError("'address' fehlt (unbekannt? dann 'TODO' eintragen)")
            if self.type is None:
                raise ValueError("'type' fehlt")

        t = self.type
        if t is not None:
            if self.register_type.is_bit and t is not DataType.BOOL:
                raise ValueError(f"Registertyp {self.register_type} erlaubt nur type 'bool'")
            if t is DataType.STRING:
                if self.length is None:
                    raise ValueError("type 'string' braucht 'length' (in Registern)")
            elif self.length is not None:
                raise ValueError("'length' gibt es nur bei type 'string'")
            if t is DataType.BITFIELD:
                if not self.bits:
                    raise ValueError("type 'bitfield' braucht 'bits'")
                for bit in self.bits:
                    if not 0 <= bit <= 15:
                        raise ValueError(f"Bit {bit} außerhalb 0..15")
            elif self.bits is not None:
                raise ValueError("'bits' gibt es nur bei type 'bitfield'")
            if self.options is not None and not (t.is_integer or t is DataType.BOOL):
                raise ValueError("'options' nur bei ganzzahligen Typen oder bool")
            if not t.is_numeric and (self.scale != 1.0 or self.offset != 0.0):
                raise ValueError(f"'scale'/'offset' ergeben bei type '{t}' keinen Sinn")

        if self.scale == 0:
            raise ValueError("'scale' darf nicht 0 sein")

        if self.is_writable:
            if not self.register_type.is_writable:
                raise ValueError(f"Registertyp {self.register_type} ist nicht schreibbar")
            if t is DataType.BITFIELD:
                raise ValueError("Bitfelder sind nicht schreibbar")
            if t is DataType.INT8:
                raise ValueError("type 'int8' ist nur lesbar")
            no_constraint = self.write is None or not self.write.has_constraint
            if t is not None and t.is_numeric and no_constraint:
                raise ValueError(
                    "Schreibbarer Zahlenwert braucht 'write.allowed' oder 'write.min'/'max'"
                )
        elif self.write is not None:
            raise ValueError("'write' nur bei access 'rw' oder 'w'")

        if self.write is not None and self.write.allowed is not None and self.options is not None:
            unknown = [a for a in self.write.allowed if a not in self.options]
            if unknown:
                raise ValueError(f"write.allowed enthält Werte ohne 'options'-Eintrag: {unknown}")

        if self.entity_category == "config" and not self.is_writable:
            # Home Assistant rejects sensors with the category "config"
            raise ValueError("entity_category 'config' nur bei schreibbaren Punkten (rw/w)")
        if self.device_info is not None:
            if not self.is_readable:
                raise ValueError("'device_info' geht nicht bei access 'w'")
            if t is not None and t is not DataType.STRING:
                raise ValueError("'device_info' nur bei Textpunkten (type 'string')")

        if self.ha_component is not None:
            needs_rw = {"number", "select", "switch", "text"}
            if self.ha_component in needs_rw and not self.is_writable:
                raise ValueError(f"ha_component '{self.ha_component}' braucht access 'rw' oder 'w'")
            if self.ha_component not in needs_rw and not self.is_readable:
                raise ValueError(f"ha_component '{self.ha_component}' geht nicht bei access 'w'")
            if self.ha_component == "select" and not self.options:
                raise ValueError("ha_component 'select' braucht 'options'")
        return self

    def label(self, language: str) -> str:
        """Entity name in `language` ("de"/"en"); German if there is no translation."""
        return self.name_en if language == "en" and self.name_en else self.name

    # --- derived properties -------------------------------------------------

    @property
    def is_todo(self) -> bool:
        return self.address == TODO

    @property
    def is_writable(self) -> bool:
        return self.access in ("rw", "w")

    @property
    def is_readable(self) -> bool:
        """False for write-only registers: they are never polled or read back."""
        return self.access != "w"

    @property
    def is_sunspec(self) -> bool:
        return self.sunspec_model is not None

    @property
    def register_count(self) -> int:
        if self.type is DataType.STRING:
            assert self.length is not None
            return self.length
        if self.type is None:
            raise ValueError("register_count unbekannt (SunSpec-Punkt ohne Typ)")
        return REGISTER_COUNT[self.type]

    def protocol_address(self, address_base: int) -> int:
        """Address as sent on the wire (0-based)."""
        if not isinstance(self.address, int):
            raise ValueError(f"Punkt {self.id!r} hat keine feste Adresse")
        return self.address - address_base

    def effective_ha_component(self) -> HaComponent | None:
        """Explicit ha_component or the derived default. None for bitfields (bits are separate)."""
        if self.ha_component is not None:
            return self.ha_component
        if self.type is DataType.BITFIELD:
            return None
        is_bool = self.type is DataType.BOOL
        if self.is_writable:
            if self.options:
                return "select"
            if is_bool:
                return "switch"
            if self.type is DataType.STRING:
                return "text"
            return "number"
        return "binary_sensor" if is_bool else "sensor"


class Calculated(_Strict):
    """A value calculated from other points of the device, e.g. the sum of three phases.

    Read-only; appears in MQTT and Home Assistant like a measured value. It is
    recalculated after every poll and has no value while one of its inputs has none.
    """

    id: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1)
    name_en: str | None = Field(default=None, min_length=1)
    formula: str = Field(min_length=1)
    unit: str | None = None
    device_class: str | None = None
    state_class: StateClass | None = None
    precision: int | None = Field(default=None, ge=0, le=10)
    entity_category: Literal["diagnostic"] | None = None
    enabled_by_default: bool = True

    @field_validator("formula")
    @classmethod
    def _formula_readable(cls, v: str) -> str:
        parse_formula(v)  # FormulaError is a ValueError
        return v.strip()

    @property
    def inputs(self) -> set[str]:
        return formula_names(parse_formula(self.formula))

    def as_point(self) -> Point:
        """The value as a point without a register, for publishing and discovery."""
        return Point.model_construct(
            id=self.id,
            name=self.name,
            name_en=self.name_en,
            register_type=RegisterType.HOLDING,
            address=None,
            type=DataType.FLOAT64,
            unit=self.unit,
            device_class=self.device_class,
            state_class=self.state_class,
            precision=self.precision,
            entity_category=self.entity_category,
            enabled_by_default=self.enabled_by_default,
        )


class Profile(_Strict):
    id: str = Field(pattern=SLUG_PATTERN)
    manufacturer: str = Field(min_length=1)
    model: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    defaults: ProfileDefaults = Field(default_factory=ProfileDefaults)
    points: list[Point] = Field(default_factory=list)
    calculated: list[Calculated] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Profile:
        seen: set[str] = set()
        info: set[str] = set()
        for p in self.points:
            ids = [p.id] + [b.id for b in (p.bits or {}).values()]
            for pid in ids:
                if pid in seen:
                    raise ValueError(f"Punkt-ID {pid!r} ist doppelt vergeben")
                seen.add(pid)
            if p.device_info is not None:
                if p.device_info in info:
                    raise ValueError(f"device_info {p.device_info!r} ist doppelt vergeben")
                info.add(p.device_info)
            if isinstance(p.address, int) and p.address < self.defaults.address_base:
                raise ValueError(
                    f"Punkt {p.id!r}: Adresse {p.address} kleiner als address_base "
                    f"{self.defaults.address_base}"
                )
        usable = {
            p.id
            for p in self.points
            if p.is_readable and p.type not in (DataType.STRING, DataType.BITFIELD)
        }
        for c in self.calculated:
            if c.id in seen:
                raise ValueError(f"Punkt-ID {c.id!r} ist doppelt vergeben")
            seen.add(c.id)
            unknown = sorted(c.inputs - usable)
            if unknown:
                raise ValueError(
                    f"Berechneter Punkt {c.id!r}: {', '.join(unknown)} ist kein lesbarer "
                    "Zahlenwert dieses Profils (Punkt-ID prüfen)"
                )
            if not c.inputs:
                raise ValueError(f"Berechneter Punkt {c.id!r}: die Formel nennt keinen Punkt")
        return self

    @property
    def all_points(self) -> list[Point]:
        """Points read from the device plus the calculated ones (as points without register)."""
        return [*self.points, *(c.as_point() for c in self.calculated)]

    @property
    def todo_points(self) -> list[Point]:
        return [p for p in self.points if p.is_todo]

    @property
    def active_points(self) -> list[Point]:
        """Points with a fixed, known address."""
        return [p for p in self.points if isinstance(p.address, int)]


class ProfileFile(_Strict):
    """Top-level structure of a profile YAML file."""

    profile: Profile
