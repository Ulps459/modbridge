"""Decode and encode Modbus register values for all profile data types.

Terminology (bytes A = most significant ... D = least significant):
- byte_order: order of the two bytes inside each 16-bit register
  ("big" = high byte first, "little" = swapped).
- word_order: order of the registers for 32/64-bit values
  ("big" = most significant register first, "little" = reversed).

  byte_order  word_order  32-bit layout
  big         big         ABCD
  big         little      CDAB
  little      big         BADC
  little      little      DCBA

Strings use byte_order only (characters are stored in register order).
Scaling: value = raw * scale + offset; encoding reverses it and refuses values that
are not exactly representable (no silent rounding when writing).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from decimal import Decimal

from modbridge.profiles.model import DataType, Point, ProfileDefaults

Number = int | float
DecodedValue = bool | int | float | str | dict[str, bool] | None

STRING_ENCODING = "latin-1"  # superset of ASCII, never fails on decode

_STRUCT: dict[DataType, str] = {
    DataType.UINT16: ">H",
    DataType.INT16: ">h",
    DataType.UINT32: ">I",
    DataType.INT32: ">i",
    DataType.FLOAT32: ">f",
    DataType.FLOAT64: ">d",
    DataType.UINT64: ">Q",
    DataType.INT64: ">q",
}

_INT_RANGE: dict[DataType, tuple[int, int]] = {
    DataType.UINT16: (0, 2**16 - 1),
    DataType.INT16: (-(2**15), 2**15 - 1),
    DataType.UINT32: (0, 2**32 - 1),
    DataType.INT32: (-(2**31), 2**31 - 1),
    DataType.UINT64: (0, 2**64 - 1),
    DataType.INT64: (-(2**63), 2**63 - 1),
}

_WORDS: dict[DataType, int] = {
    DataType.UINT16: 1,
    DataType.INT16: 1,
    DataType.INT8: 1,
    DataType.BITFIELD: 1,
    DataType.BOOL: 1,
    DataType.UINT32: 2,
    DataType.INT32: 2,
    DataType.FLOAT32: 2,
    DataType.FLOAT64: 4,
    DataType.UINT64: 4,
    DataType.INT64: 4,
}


class CodecError(ValueError):
    """Value cannot be decoded/encoded; message is meant for the user (German)."""


# --- low level: registers <-> bytes ------------------------------------------


def _swap16(reg: int) -> int:
    return ((reg & 0xFF) << 8) | (reg >> 8)


def _check_registers(regs: Sequence[int], expected: int) -> None:
    if len(regs) != expected:
        raise CodecError(f"{expected} Register erwartet, {len(regs)} erhalten")
    for r in regs:
        if not isinstance(r, int) or isinstance(r, bool) or not 0 <= r <= 0xFFFF:
            raise CodecError(f"Ungültiger Registerwert {r!r} (0..65535 erwartet)")


def registers_to_bytes(regs: Sequence[int], byte_order: str, word_order: str) -> bytes:
    """Bring registers into canonical big-endian byte order (ABCD...)."""
    words = [_swap16(r) for r in regs] if byte_order == "little" else list(regs)
    if word_order == "little":
        words.reverse()
    return b"".join(w.to_bytes(2, "big") for w in words)


def bytes_to_registers(data: bytes, byte_order: str, word_order: str) -> list[int]:
    """Inverse of registers_to_bytes."""
    if len(data) % 2:
        raise CodecError("Bytelänge muss gerade sein")
    words = [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]
    if word_order == "little":
        words.reverse()
    return [_swap16(w) for w in words] if byte_order == "little" else words


# --- raw values (no scaling) --------------------------------------------------


def decode_raw(
    regs: Sequence[int],
    dtype: DataType,
    byte_order: str = "big",
    word_order: str = "big",
) -> int | float | str | None:
    """Decode registers into the raw number/string of `dtype` (no scale/offset).

    bool and bitfield return the plain uint16 register value here.
    float32 NaN is returned as None (device reports "no value").
    """
    if dtype is DataType.STRING:
        if not regs:
            raise CodecError("String braucht mindestens 1 Register")
        _check_registers(regs, len(regs))
        raw = b"".join(
            (_swap16(r) if byte_order == "little" else r).to_bytes(2, "big") for r in regs
        )
        return raw.split(b"\x00", 1)[0].decode(STRING_ENCODING).rstrip()

    _check_registers(regs, _WORDS[dtype])
    if dtype is DataType.INT8:
        # signed value in the low byte; right whether the device fills the high byte
        # with zeros or sign-extends
        word = decode_raw(regs, DataType.UINT16, byte_order, word_order)
        assert isinstance(word, int)
        low = word & 0xFF
        return low - 256 if low > 127 else low
    if dtype in (DataType.BOOL, DataType.BITFIELD):
        dtype = DataType.UINT16
    data = registers_to_bytes(regs, byte_order, word_order)
    unpacked: tuple[int | float] = struct.unpack(_STRUCT[dtype], data)
    value = unpacked[0]
    if dtype.is_float and math.isnan(value):
        return None
    return value


def encode_raw(
    value: int | float | str,
    dtype: DataType,
    byte_order: str = "big",
    word_order: str = "big",
    length: int | None = None,
) -> list[int]:
    """Encode a raw number/string into registers (no scale/offset)."""
    if dtype is DataType.STRING:
        if length is None or length < 1:
            raise CodecError("String braucht 'length' (Register)")
        if not isinstance(value, str):
            raise CodecError(f"Text erwartet, {type(value).__name__} erhalten")
        try:
            data = value.encode(STRING_ENCODING)
        except UnicodeEncodeError as err:
            raise CodecError(f"Text enthält nicht darstellbare Zeichen: {value!r}") from err
        if len(data) > length * 2:
            raise CodecError(f"Text zu lang: {len(data)} Zeichen, maximal {length * 2}")
        data = data.ljust(length * 2, b"\x00")
        regs = [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]
        return [_swap16(r) for r in regs] if byte_order == "little" else regs

    if dtype in (DataType.BOOL, DataType.BITFIELD):
        dtype = DataType.UINT16
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CodecError(f"Zahl erwartet, {value!r} erhalten")

    if dtype is DataType.INT8:
        # only the simulator encodes int8 (profiles allow it read-only): low byte
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if not isinstance(value, int) or not -128 <= value <= 127:
            raise CodecError(f"Wert {value} außerhalb des Bereichs int8 (-128..127)")
        return encode_raw(value & 0xFF, DataType.UINT16, byte_order, word_order)
    if dtype.is_float:
        if not math.isfinite(value):
            raise CodecError(f"{dtype}: NaN/Unendlich kann nicht geschrieben werden")
        try:
            data = struct.pack(_STRUCT[dtype], value)
        except OverflowError as err:
            raise CodecError(f"Wert {value} außerhalb des {dtype}-Bereichs") from err
    else:
        if isinstance(value, float):
            if not value.is_integer():
                raise CodecError(f"Ganzzahl erwartet, {value} erhalten")
            value = int(value)
        lo, hi = _INT_RANGE[dtype]
        if not lo <= value <= hi:
            raise CodecError(f"Wert {value} außerhalb des Bereichs {dtype} ({lo}..{hi})")
        data = struct.pack(_STRUCT[dtype], value)
    return bytes_to_registers(data, byte_order, word_order)


# --- scaling ------------------------------------------------------------------


def _decimals(x: float) -> int:
    """Number of decimal places of a scale/offset as written (0.1 -> 1, 0.25 -> 2)."""
    exp = Decimal(repr(x)).normalize().as_tuple().exponent
    return max(0, -exp) if isinstance(exp, int) else 0


def apply_scale(raw: Number, scale: float = 1.0, offset: float = 0.0) -> Number:
    """raw * scale + offset; integer result stays int, float noise is removed."""
    if scale == 1.0 and offset == 0.0:
        return raw
    decimals = max(_decimals(scale), _decimals(offset))
    if isinstance(raw, float):
        return raw * scale + offset
    value = round(raw * scale + offset, decimals)
    return int(value) if decimals == 0 else value


def remove_scale(
    value: Number, scale: float = 1.0, offset: float = 0.0, integer: bool = True
) -> Number:
    """Inverse of apply_scale. For integer targets the result must be (nearly) whole."""
    if scale == 0:
        raise CodecError("Skalierung 0 ist ungültig")
    raw = (value - offset) / scale
    if not integer:
        return raw
    rounded = round(raw)
    if abs(raw - rounded) > 1e-6 * max(1.0, abs(raw)):
        step = repr(scale).rstrip("0").rstrip(".") if scale != int(scale) else str(int(scale))
        raise CodecError(f"Wert {value} passt nicht zur Auflösung {step} (Skalierung)")
    return rounded


def _float32_round(value: float) -> float:
    """float32 has ~7 significant digits; drop the binary noise (21.3 not 21.2999992)."""
    return float(f"{value:.7g}")


# --- point level --------------------------------------------------------------


def decode_point(
    point: Point, defaults: ProfileDefaults, data: Sequence[int] | Sequence[bool]
) -> DecodedValue:
    """Decode the registers (or coil/discrete bits) of one point into its final value.

    - coil / discrete_input: `data` is a sequence with one bool
    - bool on a register: True if register != 0
    - bitfield: {bit_id: bool}
    - numbers: scaled, offset applied, rounded to `precision` if given
    """
    dtype = point.type
    if dtype is None:
        raise CodecError(f"Punkt {point.id!r} hat keinen Datentyp")

    if point.register_type.is_bit:
        if len(data) != 1:
            raise CodecError(f"1 Bit erwartet, {len(data)} erhalten")
        return bool(data[0])

    regs = [int(r) for r in data]
    bo, wo = defaults.byte_order, defaults.word_order

    if dtype is DataType.BOOL:
        return decode_raw(regs, DataType.UINT16, bo, wo) != 0
    if dtype is DataType.BITFIELD:
        raw = decode_raw(regs, DataType.UINT16, bo, wo)
        assert isinstance(raw, int) and point.bits is not None
        return {bit.id: bool(raw >> n & 1) != bit.invert for n, bit in sorted(point.bits.items())}
    if dtype is DataType.STRING:
        return decode_raw(regs, dtype, bo, wo)

    raw = decode_raw(regs, dtype, bo, wo)
    if raw is None:
        return None
    assert isinstance(raw, int | float)
    value = apply_scale(raw, point.scale, point.offset)
    if dtype is DataType.FLOAT32:
        value = _float32_round(value)
    if point.precision is not None:
        value = round(value, point.precision)
        if point.precision == 0:
            value = int(value)
    return value


def parse_input(point: Point, value: object) -> bool | int | float | str:
    """Turn a user/MQTT value into a typed engineering value for `point`.

    Accepts option labels (e.g. "Automatik"), "ON"/"OFF"/"true"/"false" for bools,
    and numeric strings ("21.5", also "21,5").
    """
    dtype = point.type
    if dtype is DataType.STRING:
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        if point.options:
            for key, label in point.options.items():
                if text == label:
                    return key
        if dtype is DataType.BOOL:
            lowered = text.lower()
            if lowered in ("on", "true", "1", "an", "ein"):
                return True
            if lowered in ("off", "false", "0", "aus"):
                return False
            raise CodecError(f"Ein/Aus erwartet, {value!r} erhalten")
        try:
            number = float(text.replace(",", "."))
        except ValueError as err:
            raise CodecError(f"Zahl erwartet, {value!r} erhalten") from err
        is_float = dtype is not None and dtype.is_float
        return int(number) if number.is_integer() and not is_float else number
    if dtype is DataType.BOOL:
        if isinstance(value, bool):
            return value
        if value in (0, 1):
            return bool(value)
        raise CodecError(f"Ein/Aus erwartet, {value!r} erhalten")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CodecError(f"Zahl erwartet, {value!r} erhalten")
    return value


def encode_point(point: Point, defaults: ProfileDefaults, value: object) -> list[int] | list[bool]:
    """Encode an engineering value for writing.

    Returns [bool] for coils, otherwise a list of register values. Range/whitelist
    checks (write.allowed, min/max) are NOT done here; that is the write guard's job.
    """
    dtype = point.type
    if dtype is None:
        raise CodecError(f"Punkt {point.id!r} hat keinen Datentyp")
    if dtype is DataType.BITFIELD:
        raise CodecError("Bitfelder sind nicht schreibbar")
    typed = parse_input(point, value)
    bo, wo = defaults.byte_order, defaults.word_order

    if dtype is DataType.BOOL:
        flag = bool(typed)
        if point.register_type.is_bit:
            return [flag]
        return encode_raw(int(flag), DataType.UINT16, bo, wo)
    if dtype is DataType.STRING:
        assert isinstance(typed, str)
        return encode_raw(typed, dtype, bo, wo, point.length)

    assert isinstance(typed, int | float) and not isinstance(typed, bool)
    raw = remove_scale(typed, point.scale, point.offset, integer=not dtype.is_float)
    return encode_raw(raw, dtype, bo, wo)


def option_label(point: Point, value: DecodedValue) -> str | None:
    """Text for an enum value, e.g. 1 -> 'Automatik'. None if unknown/no options."""
    if not point.options or isinstance(value, dict | str) or value is None:
        return None
    return point.options.get(int(value))
