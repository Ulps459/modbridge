"""Scanner tests - only localhost (simulators), never the real network."""

import asyncio
import contextlib

import pytest
from pymodbus.server import ModbusTcpServer

from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles
from modbridge.scanner import ScanError, parse_network, scan
from modbridge.simulator import SimulatedDevice, sunspec_profile
from tests.conftest import free_port


@pytest.mark.parametrize("net", ["192.168.1.0/24", "10.0.0.0/28", "172.16.5.7", "127.0.0.1/32"])
def test_parse_network_ok(net):
    assert parse_network(net).num_addresses <= 256


@pytest.mark.parametrize(
    ("net", "msg"),
    [
        ("8.8.8.0/24", "kein privates Netz"),
        ("192.168.0.0/23", "zu groß"),
        ("10.0.0.0/8", "zu groß"),
        ("fd00::/120", "IPv4"),
        ("169.254.1.0/24", "kein privates Netz"),
        ("hallo", "Ungültiges Netz"),
    ],
)
def test_parse_network_rejected(net, msg):
    with pytest.raises(ScanError, match=msg):
        parse_network(net)


async def test_scan_rejects_public_network():
    with pytest.raises(ScanError):
        await scan("1.1.1.1/32")


async def test_scan_finds_simulator(simulator):
    _, port = simulator
    results = await scan("127.0.0.1/32", ports=[port, free_port()], unit_ids=[1, 2], timeout=0.3)
    assert len(results) == 1
    r = results[0]
    assert (r.host, r.port) == ("127.0.0.1", port)
    assert r.units == [1]  # unit 2 -> exception 4 -> not present
    assert r.sunspec is None and r.suggestions == []


async def test_scan_nothing_open():
    assert await scan("127.0.0.1/32", ports=[free_port()], timeout=0.2) == []


@contextlib.asynccontextmanager
async def kostal_like_sim():
    profile, fixed = sunspec_profile((1, 103), manufacturer="KOSTAL", model_name="PLENTICORE plus")
    device = SimulatedDevice(profile, fixed=fixed)
    port = free_port()
    server = ModbusTcpServer(
        device.build_simdevice(71), address=("127.0.0.1", port), ignore_missing_devices=True
    )
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    try:
        yield port
    finally:
        with contextlib.suppress(Exception):
            await server.shutdown()


async def test_scan_sunspec_and_suggestion():
    lib = load_profiles([BUNDLED_PROFILE_DIR])
    async with kostal_like_sim() as port:
        results = await scan(
            "127.0.0.1/32", ports=[port], unit_ids=[1, 71], library=lib, timeout=0.3
        )
    [r] = results
    assert r.units == [71]  # unit 1 does not answer at all
    assert r.sunspec_unit == 71
    assert r.sunspec["manufacturer"] == "KOSTAL" and r.sunspec["models"] == [1, 103]
    assert r.sunspec["base"] == 40000
    assert r.suggestions == ["kostal_plenticore"]
    assert r.as_dict()["sunspec"]["model"] == "PLENTICORE plus"


async def test_scan_only_reads(simulator):
    """The scanner must never change anything on a device."""
    sim, port = simulator
    before = dict(sim.values)
    sim.tick = lambda: None
    await scan("127.0.0.1/32", ports=[port], unit_ids=[1, 0, 3], timeout=0.3)
    assert sim.values == before


async def test_scan_invalid_ports_units():
    with pytest.raises(ScanError, match="Port"):
        await scan("127.0.0.1/32", ports=[0], unit_ids=[1])
    with pytest.raises(ScanError, match="Unit"):
        await scan("127.0.0.1/32", ports=[502], unit_ids=[300])


async def test_scan_finds_a_device_behind_a_transparent_converter(demo_profile):
    """RTU over TCP: nobody answers Modbus TCP frames, the unit answers RTU frames."""
    from pymodbus import FramerType

    port = free_port()
    server = ModbusTcpServer(
        SimulatedDevice(demo_profile, seed=1).build_simdevice(),
        address=("127.0.0.1", port),
        framer=FramerType.RTU,
    )
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    try:
        [r] = await scan("127.0.0.1/32", ports=[port], unit_ids=[0, 1], timeout=0.2)
        assert (r.units, r.framer) == ([1], "rtu")
        assert r.as_dict()["framer"] == "rtu"
        # switched off: the port is open, but nobody answers
        [r] = await scan("127.0.0.1/32", ports=[port], unit_ids=[1], timeout=0.2, rtu=False)
        assert (r.units, r.framer) == ([], "tcp")
    finally:
        with contextlib.suppress(Exception):
            await server.shutdown()
