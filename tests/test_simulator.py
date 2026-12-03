"""Simulator tests: start the Modbus TCP server on localhost and talk to it with pymodbus."""

import asyncio
import contextlib
import logging
import socket

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.server import ModbusTcpServer

from modbridge.modbus.codec import decode_point, encode_point
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.profiles.model import Profile, RegisterType
from modbridge.simulator import SimulatedDevice, quantize, resolve_profile

logging.getLogger("pymodbus").setLevel(logging.ERROR)

DEMO = BUNDLED_PROFILE_DIR / "demo_heatpump.yaml"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def profile() -> Profile:
    return load_profile_file(DEMO)


@pytest.fixture
async def sim(profile):
    """Running simulator + connected client."""
    device = SimulatedDevice(profile, seed=42)
    port = free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    client = AsyncModbusTcpClient("127.0.0.1", port=port, timeout=2, retries=0)
    for _ in range(50):
        if await client.connect():
            break
        await asyncio.sleep(0.05)
    assert client.connected
    try:
        yield device, client
    finally:
        client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()


async def read_point(client, device, point_id):
    profile = device.profile
    p = next(p for p in profile.points if p.id == point_id)
    addr = p.protocol_address(profile.defaults.address_base)
    unit = profile.defaults.unit_id
    if p.register_type is RegisterType.COIL:
        rr = await client.read_coils(addr, count=1, device_id=unit)
        data = rr.bits[:1]
    elif p.register_type is RegisterType.DISCRETE_INPUT:
        rr = await client.read_discrete_inputs(addr, count=1, device_id=unit)
        data = rr.bits[:1]
    elif p.register_type is RegisterType.INPUT:
        rr = await client.read_input_registers(addr, count=p.register_count, device_id=unit)
        data = rr.registers
    else:
        rr = await client.read_holding_registers(addr, count=p.register_count, device_id=unit)
        data = rr.registers
    assert not rr.isError(), rr
    return decode_point(p, profile.defaults, data)


def point(profile, pid):
    return next(p for p in profile.points if p.id == pid)


# --- offline (no server) --------------------------------------------------------


def test_todo_points_are_skipped(profile):
    device = SimulatedDevice(profile, seed=1)
    assert [p.id for p in device.skipped] == ["verdichter_drehzahl"]
    assert "verdichter_drehzahl" not in device.values


def test_initial_values_plausible(profile):
    v = SimulatedDevice(profile, seed=1).values
    assert -5 <= v["aussen_temp"] <= 15
    assert 25 <= v["vorlauf_temp"] <= 45
    assert 42 <= v["warmwasser_temp"] <= 52
    assert v["betriebsart"] == 0
    assert v["heiz_sollwert"] == 37.5  # midpoint of 20..55
    assert v["stoerung_bits"] == {
        "hd_stoerung": False,
        "nd_stoerung": False,
        "fuehler_stoerung": False,
        "durchfluss_ok": True,
    }
    assert v["seriennummer"].startswith("SIM-")
    assert v["ww_boost"] is False


def test_tick_keeps_values_in_range_and_rw_untouched(profile):
    device = SimulatedDevice(profile, seed=7)
    start_counter = device.values["energie_el"]
    for _ in range(2000):
        device.tick()
    v = device.values
    assert -5 <= v["aussen_temp"] <= 15
    assert 1.5 <= v["hochdruck"] <= 2.5
    assert v["energie_el"] > start_counter  # counters only increase
    assert v["heiz_sollwert"] == 37.5  # writable points are not simulated
    assert v["betriebszustand"] in point(profile, "betriebszustand").options


def test_values_are_encodable_after_ticks(profile):
    device = SimulatedDevice(profile, seed=3)
    for _ in range(500):
        device.tick()
        for slots in device.slots.values():
            for s in slots:
                device.encode(s.point)  # must not raise


def test_quantize(profile):
    p = point(profile, "vorlauf_temp")
    assert quantize(p, 21.549) == 21.5
    assert quantize(p, 99999) == 3276.7  # clamped to int16 range


def test_overlapping_points_rejected(profile):
    data = profile.model_dump(by_alias=True)
    data["points"][1]["address"] = 0  # vorlauf_temp onto aussen_temp
    with pytest.raises(ValueError, match="überlappen"):
        SimulatedDevice(Profile.model_validate(data))


def test_resolve_profile_by_id_and_path():
    assert resolve_profile("demo_heatpump", [BUNDLED_PROFILE_DIR]).id == "demo_heatpump"
    assert resolve_profile(str(DEMO), []).id == "demo_heatpump"
    with pytest.raises(SystemExit, match="nicht gefunden"):
        resolve_profile("gibt_es_nicht", [BUNDLED_PROFILE_DIR])


# --- over Modbus TCP ------------------------------------------------------------


async def test_read_all_points(sim):
    device, client = sim
    for slots in device.slots.values():
        for s in slots:
            value = await read_point(client, device, s.point.id)
            # what a client sees: simulated value after encode + decode (incl. precision)
            expected = decode_point(s.point, device.profile.defaults, device.encode(s.point))
            assert value == expected, s.point.id


async def test_word_order_cdab_on_the_wire(sim):
    """Demo profile uses word_order little: low word first."""
    device, client = sim
    device.values["betriebsstunden"] = 0x00010002
    rr = await client.read_input_registers(14, count=2, device_id=1)
    assert rr.registers == [0x0002, 0x0001]


async def test_block_read_across_points(sim):
    _, client = sim
    rr = await client.read_input_registers(0, count=20, device_id=1)  # incl. gaps
    assert not rr.isError()
    assert len(rr.registers) == 20


async def test_write_holding_and_read_back(sim):
    device, client = sim
    p = point(device.profile, "heiz_sollwert")
    regs = encode_point(p, device.profile.defaults, 42.5)
    rr = await client.write_registers(101, regs, device_id=1)
    assert not rr.isError()
    assert device.values["heiz_sollwert"] == 42.5
    assert await read_point(client, device, "heiz_sollwert") == 42.5


async def test_write_single_register_fc06(sim):
    device, client = sim
    rr = await client.write_register(100, 2, device_id=1)
    assert not rr.isError()
    assert device.values["betriebsart"] == 2


async def test_write_out_of_range_rejected(sim):
    device, client = sim
    rr = await client.write_register(101, 600, device_id=1)  # 60.0 °C > max 55
    assert rr.isError()
    assert rr.exception_code == 3  # ILLEGAL_VALUE
    assert device.values["heiz_sollwert"] == 37.5


async def test_write_not_allowed_enum_rejected(sim):
    _, client = sim
    rr = await client.write_register(100, 9, device_id=1)
    assert rr.isError() and rr.exception_code == 3


async def test_write_read_only_holding_rejected(sim):
    device, client = sim
    before = device.values["firmware"]
    rr = await client.write_registers(120, [0, 1], device_id=1)
    assert rr.isError() and rr.exception_code == 2  # ILLEGAL_ADDRESS
    assert device.values["firmware"] == before


async def test_write_gap_rejected(sim):
    _, client = sim
    rr = await client.write_register(105, 1, device_id=1)  # between points
    assert rr.isError() and rr.exception_code == 2


async def test_write_partial_multi_register_rejected(sim):
    _, client = sim
    rr = await client.write_register(121, 1, device_id=1)  # 2nd word of uint32 firmware
    assert rr.isError()


async def test_write_coil(sim):
    device, client = sim
    rr = await client.write_coil(0, True, device_id=1)
    assert not rr.isError()
    assert device.values["ww_boost"] is True
    assert await read_point(client, device, "ww_boost") is True
    rr = await client.write_coil(0, False, device_id=1)
    assert not rr.isError()
    assert await read_point(client, device, "ww_boost") is False


async def test_write_bool_register(sim):
    device, client = sim
    rr = await client.write_register(110, 1, device_id=1)
    assert not rr.isError()
    assert device.values["evu_sperre"] is True


async def test_input_registers_not_writable_by_protocol(sim):
    _, client = sim
    rr = await client.read_input_registers(500, count=1, device_id=1)  # outside span
    assert rr.isError()


async def test_values_change_over_time(sim):
    device, client = sim
    before = await read_point(client, device, "energie_el")
    for _ in range(200):
        device.tick()
    after = await read_point(client, device, "energie_el")
    assert after > before


async def test_port_in_use_detected(simulator, demo_profile):
    from modbridge.simulator import port_in_use, serve

    _, port = simulator
    assert port_in_use("127.0.0.1", port)
    assert port_in_use("0.0.0.0", port)
    with pytest.raises(SystemExit, match="belegt"):
        await serve(demo_profile, "127.0.0.1", port)


def test_port_free():
    from modbridge.simulator import port_in_use

    assert not port_in_use("127.0.0.1", free_port())
