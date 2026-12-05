"""Tests for the register codec: all data types, byte/word order, scaling, bits, strings."""

import math
import struct

import pytest

from modbridge.modbus.codec import (
    CodecError,
    apply_scale,
    bytes_to_registers,
    decode_point,
    decode_raw,
    encode_point,
    encode_raw,
    option_label,
    parse_input,
    registers_to_bytes,
    remove_scale,
)
from modbridge.profiles.model import DataType, Point, ProfileDefaults

ORDERS = [("big", "big"), ("big", "little"), ("little", "big"), ("little", "little")]
D = DataType


def point(**kw):
    base = {"id": "p", "name": "P", "register": "holding", "address": 0, "type": "uint16"}
    base.update(kw)
    return Point.model_validate(base)


def defaults(bo="big", wo="big"):
    return ProfileDefaults(byte_order=bo, word_order=wo)


# --- byte/word order: known vectors -------------------------------------------

INT32_VECTORS = {  # 0x12345678
    ("big", "big"): [0x1234, 0x5678],  # ABCD
    ("big", "little"): [0x5678, 0x1234],  # CDAB
    ("little", "big"): [0x3412, 0x7856],  # BADC
    ("little", "little"): [0x7856, 0x3412],  # DCBA
}

FLOAT_ONE_VECTORS = {  # 1.0 = 0x3F800000
    ("big", "big"): [0x3F80, 0x0000],
    ("big", "little"): [0x0000, 0x3F80],
    ("little", "big"): [0x803F, 0x0000],
    ("little", "little"): [0x0000, 0x803F],
}

UINT64_VECTORS = {  # 0x0102030405060708
    ("big", "big"): [0x0102, 0x0304, 0x0506, 0x0708],
    ("big", "little"): [0x0708, 0x0506, 0x0304, 0x0102],
    ("little", "big"): [0x0201, 0x0403, 0x0605, 0x0807],
    ("little", "little"): [0x0807, 0x0605, 0x0403, 0x0201],
}


@pytest.mark.parametrize("order", ORDERS)
def test_int32_orders(order):
    regs = INT32_VECTORS[order]
    assert decode_raw(regs, D.INT32, *order) == 0x12345678
    assert decode_raw(regs, D.UINT32, *order) == 0x12345678
    assert encode_raw(0x12345678, D.INT32, *order) == regs


@pytest.mark.parametrize("order", ORDERS)
def test_float32_orders(order):
    regs = FLOAT_ONE_VECTORS[order]
    assert decode_raw(regs, D.FLOAT32, *order) == 1.0
    assert encode_raw(1.0, D.FLOAT32, *order) == regs


@pytest.mark.parametrize("order", ORDERS)
def test_uint64_orders(order):
    regs = UINT64_VECTORS[order]
    assert decode_raw(regs, D.UINT64, *order) == 0x0102030405060708
    assert decode_raw(regs, D.INT64, *order) == 0x0102030405060708
    assert encode_raw(0x0102030405060708, D.UINT64, *order) == regs


def test_16bit_byte_order():
    assert decode_raw([0x0100], D.UINT16, "little") == 1
    assert decode_raw([0x0100], D.UINT16, "big") == 256
    assert encode_raw(1, D.UINT16, "little") == [0x0100]
    # word order has no effect on single registers
    assert decode_raw([0x1234], D.UINT16, "big", "little") == 0x1234


def test_registers_bytes_roundtrip():
    for order in ORDERS:
        regs = [0x0102, 0x0304, 0xA0B0]
        assert bytes_to_registers(registers_to_bytes(regs, *order), *order) == regs


def test_bytes_to_registers_odd_length():
    with pytest.raises(CodecError):
        bytes_to_registers(b"\x01\x02\x03", "big", "big")


# --- signed values and limits -------------------------------------------------


@pytest.mark.parametrize(
    ("regs", "dtype", "value"),
    [
        ([0xFFFF], D.INT16, -1),
        ([0x8000], D.INT16, -32768),
        ([0x7FFF], D.INT16, 32767),
        ([0xFFFF], D.UINT16, 65535),
        ([0x0000], D.UINT16, 0),
        ([0xFFFF, 0xFFFE], D.INT32, -2),
        ([0x8000, 0x0000], D.INT32, -(2**31)),
        ([0xFFFF, 0xFFFF], D.UINT32, 2**32 - 1),
        ([0xFFFF] * 4, D.INT64, -1),
        ([0x8000, 0, 0, 0], D.INT64, -(2**63)),
        ([0xFFFF] * 4, D.UINT64, 2**64 - 1),
    ],
)
def test_signed_and_limits(regs, dtype, value):
    assert decode_raw(regs, dtype) == value
    assert encode_raw(value, dtype) == regs


@pytest.mark.parametrize(
    ("value", "dtype"),
    [
        (65536, D.UINT16),
        (-1, D.UINT16),
        (32768, D.INT16),
        (-32769, D.INT16),
        (2**32, D.UINT32),
        (-1, D.UINT32),
        (2**31, D.INT32),
        (2**64, D.UINT64),
        (2**63, D.INT64),
    ],
)
def test_encode_out_of_range(value, dtype):
    with pytest.raises(CodecError, match="außerhalb"):
        encode_raw(value, dtype)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize(
    ("dtype", "values"),
    [
        (D.UINT16, [0, 1, 1234, 65535]),
        (D.INT16, [-32768, -1, 0, 1, 32767]),
        (D.UINT32, [0, 70000, 2**32 - 1]),
        (D.INT32, [-(2**31), -70000, 0, 2**31 - 1]),
        (D.UINT64, [0, 2**40 + 3, 2**64 - 1]),
        (D.INT64, [-(2**63), -(2**40), 0, 2**63 - 1]),
    ],
)
def test_integer_roundtrip(order, dtype, values):
    for v in values:
        assert decode_raw(encode_raw(v, dtype, *order), dtype, *order) == v


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("value", [0.0, -0.5, 21.5, 1e-3, -1234.5678, 3.4e38])
def test_float32_roundtrip(order, value):
    regs = encode_raw(value, D.FLOAT32, *order)
    expected = struct.unpack(">f", struct.pack(">f", value))[0]
    assert decode_raw(regs, D.FLOAT32, *order) == expected


def test_float32_nan_decodes_to_none():
    assert decode_raw([0x7FC0, 0x0000], D.FLOAT32) is None


def test_float32_infinity_decodes():
    assert decode_raw([0x7F80, 0x0000], D.FLOAT32) == math.inf


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_float32_encode_rejects_non_finite(value):
    with pytest.raises(CodecError):
        encode_raw(value, D.FLOAT32)


def test_float32_encode_overflow():
    with pytest.raises(CodecError, match="float32"):
        encode_raw(1e39, D.FLOAT32)


def test_encode_integer_rejects_fraction():
    with pytest.raises(CodecError, match="Ganzzahl"):
        encode_raw(1.5, D.UINT16)
    assert encode_raw(2.0, D.UINT16) == [2]


@pytest.mark.parametrize("value", ["12", None, True, [1]])
def test_encode_raw_rejects_non_numbers(value):
    with pytest.raises(CodecError):
        encode_raw(value, D.UINT16)


@pytest.mark.parametrize(
    ("regs", "dtype"),
    [
        ([1, 2], D.UINT16),
        ([1], D.UINT32),
        ([1, 2, 3], D.UINT64),
        ([70000], D.UINT16),
        ([-1], D.INT16),
        ([True], D.UINT16),
        ([], D.STRING),
    ],
)
def test_decode_bad_register_input(regs, dtype):
    with pytest.raises(CodecError):
        decode_raw(regs, dtype)


# --- strings ------------------------------------------------------------------


def test_string_big_endian():
    assert decode_raw([0x4142, 0x4344], D.STRING) == "ABCD"
    assert encode_raw("ABCD", D.STRING, length=2) == [0x4142, 0x4344]


def test_string_little_endian_bytes():
    assert decode_raw([0x4241, 0x4443], D.STRING, "little") == "ABCD"
    assert encode_raw("ABCD", D.STRING, "little", length=2) == [0x4241, 0x4443]


def test_string_word_order_ignored():
    assert decode_raw([0x4142, 0x4344], D.STRING, "big", "little") == "ABCD"


def test_string_padding_and_stripping():
    regs = encode_raw("Hello", D.STRING, length=4)
    assert regs == [0x4865, 0x6C6C, 0x6F00, 0x0000]
    assert decode_raw(regs, D.STRING) == "Hello"
    assert decode_raw([0x4142, 0x2020], D.STRING) == "AB"  # trailing spaces
    assert decode_raw([0x4100, 0x5858], D.STRING) == "A"  # garbage after NUL
    assert decode_raw([0x0000], D.STRING) == ""


def test_string_latin1():
    regs = encode_raw("Wärme", D.STRING, length=3)
    assert decode_raw(regs, D.STRING) == "Wärme"


def test_string_errors():
    with pytest.raises(CodecError, match="zu lang"):
        encode_raw("ABCDE", D.STRING, length=2)
    with pytest.raises(CodecError, match="length"):
        encode_raw("A", D.STRING)
    with pytest.raises(CodecError, match="Text erwartet"):
        encode_raw(5, D.STRING, length=2)
    with pytest.raises(CodecError, match="nicht darstellbar"):
        encode_raw("€", D.STRING, length=2)


# --- scaling ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "scale", "offset", "value"),
    [
        (215, 0.1, 0, 21.5),
        (-55, 0.1, 0, -5.5),
        (3, 0.1, 0, 0.3),  # not 0.30000000000000004
        (12345, 0.01, 0, 123.45),
        (100, 0.5, -40, 10.0),
        (7, 10, 0, 70),
        (50, 1, -40, 10),
        (42, 1, 0, 42),
    ],
)
def test_apply_scale(raw, scale, offset, value):
    result = apply_scale(raw, scale, offset)
    assert result == value
    assert type(result) is type(value)


@pytest.mark.parametrize(
    ("value", "scale", "offset", "raw"),
    [
        (21.5, 0.1, 0, 215),
        (-5.5, 0.1, 0, -55),
        (0.3, 0.1, 0, 3),
        (123.45, 0.01, 0, 12345),
        (10.0, 0.5, -40, 100),
        (70, 10, 0, 7),
    ],
)
def test_remove_scale(value, scale, offset, raw):
    assert remove_scale(value, scale, offset) == raw


def test_remove_scale_rejects_unrepresentable():
    with pytest.raises(CodecError, match=r"Auflösung 0.1"):
        remove_scale(21.55, 0.1)
    with pytest.raises(CodecError, match="Auflösung 10"):
        remove_scale(75, 10)


def test_remove_scale_float_target():
    assert remove_scale(21.55, 0.1, integer=False) == pytest.approx(215.5)


# --- point level: decode ------------------------------------------------------


def test_decode_point_scaled_temperature():
    p = point(type="int16", scale=0.1)
    assert decode_point(p, defaults(), [0xFFC9]) == -5.5  # -55


def test_decode_point_precision():
    p = point(type="uint16", scale=0.01, precision=1)
    assert decode_point(p, defaults(), [2156]) == 21.6
    p0 = point(type="uint16", scale=0.1, precision=0)
    result = decode_point(p0, defaults(), [216])
    assert result == 22 and isinstance(result, int)


def test_decode_point_float32_noise_removed():
    regs = encode_raw(21.3, D.FLOAT32)
    assert decode_point(point(type="float32"), defaults(), regs) == 21.3


def test_decode_point_float32_scaled():
    regs = encode_raw(1500.0, D.FLOAT32)
    assert decode_point(point(type="float32", scale=0.001), defaults(), regs) == 1.5


def test_decode_point_float32_nan():
    assert decode_point(point(type="float32"), defaults(), [0x7FC0, 0]) is None


@pytest.mark.parametrize("order", ORDERS)
def test_decode_point_uses_profile_order(order):
    p = point(type="int32")
    assert decode_point(p, defaults(*order), INT32_VECTORS[order]) == 0x12345678


def test_decode_point_energy_counter_uint64():
    p = point(type="uint64", scale=0.001, unit="kWh")
    regs = encode_raw(123456789, D.UINT64)
    assert decode_point(p, defaults(), regs) == 123456.789


def test_decode_point_coil_and_discrete():
    coil = point(register="coil", type="bool")
    di = point(register="discrete_input", type="bool")
    assert decode_point(coil, defaults(), [True]) is True
    assert decode_point(di, defaults(), [False]) is False
    with pytest.raises(CodecError):
        decode_point(coil, defaults(), [True, False])


def test_decode_point_bool_on_register():
    p = point(type="bool")
    assert decode_point(p, defaults(), [0]) is False
    assert decode_point(p, defaults(), [1]) is True
    assert decode_point(p, defaults(), [0x8000]) is True


def test_decode_point_bitfield():
    p = point(
        register="input",
        type="bitfield",
        bits={
            0: {"id": "hd", "name": "HD"},
            1: {"id": "nd", "name": "ND"},
            15: {"id": "msb", "name": "MSB"},
            3: {"id": "ok", "name": "OK", "invert": True},
        },
    )
    assert decode_point(p, defaults(), [0b1000_0000_0000_0001]) == {
        "hd": True,
        "nd": False,
        "ok": True,  # bit 3 = 0, inverted
        "msb": True,
    }


def test_decode_point_bitfield_respects_byte_order():
    p = point(type="bitfield", bits={0: {"id": "b0", "name": "B0"}})
    assert decode_point(p, defaults("little"), [0x0100]) == {"b0": True}
    assert decode_point(p, defaults("big"), [0x0100]) == {"b0": False}


def test_decode_point_string():
    p = point(type="string", length=2)
    assert decode_point(p, defaults(), [0x4142, 0x4300]) == "ABC"


def test_decode_point_sunspec_without_type_fails():
    p = Point.model_validate(
        {"id": "w", "name": "W", "register": "holding", "sunspec_model": 103, "field": "W"}
    )
    with pytest.raises(CodecError):
        decode_point(p, defaults(), [0])


# --- point level: encode ------------------------------------------------------


def rw(**kw):
    kw.setdefault("access", "rw")
    if kw.get("type", "uint16") not in ("bool", "string"):
        kw.setdefault("write", {"min": -1000, "max": 1000})
    return point(**kw)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize(
    ("kwargs", "value"),
    [
        ({"type": "int16", "scale": 0.1}, -12.5),
        ({"type": "uint16", "scale": 0.5, "offset": -40}, 10.0),
        ({"type": "int32", "scale": 0.01}, -123.45),
        ({"type": "uint32"}, 70000),
        ({"type": "float32"}, 21.5),
        ({"type": "int64"}, -5),
        ({"type": "uint64", "scale": 0.001}, 123.456),
    ],
)
def test_encode_decode_point_roundtrip(order, kwargs, value):
    p = rw(**kwargs)
    d = defaults(*order)
    assert decode_point(p, d, encode_point(p, d, value)) == value


def test_encode_point_scaled_register():
    p = rw(type="int16", scale=0.1)
    assert encode_point(p, defaults(), 21.5) == [215]
    assert encode_point(p, defaults(), -0.1) == [0xFFFF]


def test_encode_point_unrepresentable_value():
    with pytest.raises(CodecError, match="Auflösung"):
        encode_point(rw(type="int16", scale=0.1), defaults(), 21.55)


def test_encode_point_out_of_type_range_after_scaling():
    p = rw(type="uint16", scale=0.1, write={"min": 0, "max": 99999})
    with pytest.raises(CodecError, match="außerhalb"):
        encode_point(p, defaults(), 6553.6)


def test_encode_point_coil():
    p = rw(register="coil", type="bool")
    assert encode_point(p, defaults(), True) == [True]
    assert encode_point(p, defaults(), "OFF") == [False]


def test_encode_point_bool_on_register():
    p = rw(type="bool")
    assert encode_point(p, defaults(), True) == [1]
    assert encode_point(p, defaults("little"), True) == [0x0100]
    assert encode_point(p, defaults(), "aus") == [0]


def test_encode_point_string():
    p = rw(type="string", length=2)
    assert encode_point(p, defaults(), "AB") == [0x4142, 0x0000]


def test_encode_point_enum_label():
    p = rw(options={0: "Aus", 1: "Automatik", 2: "Heizen"}, write={"allowed": [0, 1, 2]})
    assert encode_point(p, defaults(), "Heizen") == [2]
    assert encode_point(p, defaults(), 1) == [1]


def test_encode_point_bitfield_rejected():
    p = point(type="bitfield", bits={0: {"id": "b", "name": "B"}})
    with pytest.raises(CodecError, match="Bitfelder"):
        encode_point(p, defaults(), 1)


# --- input parsing ------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "raw", "expected"),
    [
        ({"type": "int16"}, "21", 21),
        ({"type": "int16", "scale": 0.1}, "21.5", 21.5),
        ({"type": "int16", "scale": 0.1}, "21,5", 21.5),
        ({"type": "float32"}, "3", 3.0),
        ({"type": "uint16"}, 7, 7),
        ({"type": "bool"}, "ON", True),
        ({"type": "bool"}, "false", False),
        ({"type": "bool"}, 1, True),
        ({"type": "bool"}, False, False),
        ({"type": "uint16", "options": {0: "Aus", 1: "An"}}, "An", 1),
        ({"type": "string", "length": 2}, 12, "12"),
    ],
)
def test_parse_input(kwargs, raw, expected):
    result = parse_input(point(**kwargs), raw)
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    ("kwargs", "raw"),
    [
        ({"type": "int16"}, "abc"),
        ({"type": "int16"}, None),
        ({"type": "int16"}, True),
        ({"type": "bool"}, "vielleicht"),
        ({"type": "bool"}, 2),
        ({"type": "uint16", "options": {0: "Aus"}}, "Unbekannt"),
    ],
)
def test_parse_input_invalid(kwargs, raw):
    with pytest.raises(CodecError):
        parse_input(point(**kwargs), raw)


def test_option_label():
    p = point(options={0: "Aus", 1: "Automatik"})
    assert option_label(p, 1) == "Automatik"
    assert option_label(p, 9) is None
    assert option_label(p, None) is None
    assert option_label(point(), 1) is None


def test_int8_reads_the_low_byte_signed():
    from modbridge.modbus.codec import decode_raw, encode_raw

    assert decode_raw([0x00C4], DataType.INT8) == -60  # high byte empty
    assert decode_raw([0xFFC4], DataType.INT8) == -60  # sign-extended by the device
    assert decode_raw([0x007F], DataType.INT8) == 127
    assert encode_raw(-60, DataType.INT8) == [0x00C4]


def test_float64_round_trip_and_nan():
    from modbridge.modbus.codec import decode_raw, encode_raw

    regs = encode_raw(12345.678, DataType.FLOAT64)
    assert len(regs) == 4 and decode_raw(regs, DataType.FLOAT64) == 12345.678
    little = encode_raw(1.5, DataType.FLOAT64, word_order="little")
    assert decode_raw(little, DataType.FLOAT64, word_order="little") == 1.5
    nan = list(struct.unpack(">4H", struct.pack(">d", math.nan)))
    assert decode_raw(nan, DataType.FLOAT64) is None
