"""Write-only registers (access: w): never polled, written without read-back."""

import asyncio
import contextlib

import pytest
from pymodbus.server import ModbusTcpServer

from modbridge.config import DeviceConfig
from modbridge.modbus.client import DeviceClient
from modbridge.modbus.planner import plan_reads
from modbridge.modbus.poller import DevicePoller
from modbridge.mqtt.discovery import point_configs
from modbridge.mqtt.topics import Topics
from modbridge.profiles.model import Point, Profile
from modbridge.safety.watchdog import watchdog_problem
from modbridge.safety.write_guard import AuditLog, DeviceContext, WriteGuard, WriteLock
from modbridge.simulator import SimulatedDevice
from tests.conftest import free_port
from tests.test_write_guard import Sink

INTERVALS = {"fast": 1, "normal": 1, "slow": 1}

POINTS = [
    {"id": "strom", "name": "Strom", "register": "holding", "address": 10, "type": "uint16"},
    {
        "id": "vorgabe",
        "name": "Vorgabe",
        "register": "holding",
        "address": 5004,
        "type": "uint16",
        "scale": 0.001,
        "unit": "A",
        "access": "w",
        "write": {"min": 6, "max": 63},
    },
    {
        "id": "freigabe",
        "name": "Freigabe",
        "register": "holding",
        "address": 5014,
        "type": "uint16",
        "access": "w",
        "options": {0: "Gesperrt", 1: "Freigegeben"},
        "write": {"allowed": [0, 1]},
    },
]


@pytest.fixture
def profile():
    return Profile.model_validate(
        {"id": "wo", "manufacturer": "Test", "model": "Write only", "points": POINTS}
    )


def point(**kw):
    base = {"id": "p", "name": "P", "register": "holding", "address": 1, "type": "uint16"}
    return Point.model_validate({**base, **kw})


def test_write_only_needs_limits_and_a_writable_register():
    with pytest.raises(ValueError, match=r"write\.allowed"):
        point(access="w")
    with pytest.raises(ValueError, match="nicht schreibbar"):
        point(access="w", register="input", write={"min": 0, "max": 1})
    with pytest.raises(ValueError, match="geht nicht bei access 'w'"):
        point(access="w", write={"min": 0, "max": 1}, ha_component="sensor")
    p = point(access="w", write={"min": 0, "max": 1})
    assert p.is_writable and not p.is_readable
    assert p.effective_ha_component() == "number"


def test_write_only_points_are_never_planned_for_reading(profile):
    blocks = [b for bl in plan_reads(profile).values() for b in bl]
    assert [(b.start, [p.id for p in b.points]) for b in blocks] == [(10, ["strom"])]


def test_discovery_has_no_state_topic_for_write_only_points(profile):
    topics = Topics("modbridge")
    device = DeviceConfig(id="wb", name="WB", profile="wo", host="127.0.0.1")
    by_id = {p.id: p for p in profile.points}
    ((component, _, payload),) = point_configs(topics, device, profile, by_id["vorgabe"])
    assert component == "number"
    assert "state_topic" not in payload and payload["command_topic"].endswith("/vorgabe/set")
    assert (payload["min"], payload["max"]) == (6, 63)
    ((component, _, payload),) = point_configs(topics, device, profile, by_id["freigabe"])
    assert component == "select" and "state_topic" not in payload
    ((_, _, payload),) = point_configs(topics, device, profile, by_id["strom"])
    assert "state_topic" in payload


def test_watchdog_accepts_a_write_only_point(profile):
    from modbridge.config import WatchdogConfig

    target = next(p for p in profile.points if p.id == "freigabe")
    assert watchdog_problem(target, WatchdogConfig(point="freigabe", mode="toggle")) is None


@pytest.fixture
async def env(profile, tmp_path):
    sim = SimulatedDevice(profile, seed=1)
    port = free_port()
    server = ModbusTcpServer(sim.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    cfg = DeviceConfig(
        id="wb", name="WB", profile="wo", host="127.0.0.1", port=port, write_enabled=True
    )
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    sink = Sink()
    poller = DevicePoller("wb", profile, client, INTERVALS, sink)
    await client.connect()
    for poll_class in poller.plan:
        await poller.poll(poll_class)
    reads = []
    original = client.read

    async def spy(block):
        reads.append((block.start, block.count))
        return await original(block)

    client.read = spy
    guard = WriteGuard(
        {"wb": DeviceContext(cfg, profile, client, poller)},
        WriteLock(tmp_path / "state.json", configured=False),
        AuditLog(tmp_path / "audit.log"),
        sink,
        dry_run=False,
    )
    try:
        yield sim, guard, sink, reads
    finally:
        await client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()


async def test_write_only_point_is_written_without_readback(env):
    sim, guard, sink, reads = env
    assert "vorgabe" not in sink.values  # never polled
    r = await guard.write("wb", "vorgabe", "16")
    assert r.ok, r.error
    assert r.value == 16 and r.readback is None and r.old_value is None
    assert sim.values["vorgabe"] == 16
    assert reads == []  # no read-back request went to the device
    assert "vorgabe" not in sink.values  # no state is invented


async def test_write_only_point_still_checks_limits_and_options(env):
    sim, guard, _, reads = env
    before = sim.values["vorgabe"]
    r = await guard.write("wb", "vorgabe", "64")
    assert not r.ok and "außerhalb" in r.error
    r = await guard.write("wb", "freigabe", "2")
    assert not r.ok
    assert sim.values["vorgabe"] == before and reads == []
    r = await guard.write("wb", "freigabe", "Freigegeben")
    assert r.ok and sim.values["freigabe"] == 1
