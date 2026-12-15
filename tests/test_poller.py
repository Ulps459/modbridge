"""Poller + client tests against the running simulator (localhost only)."""

import asyncio

import pytest

from modbridge.modbus.client import Backoff, DeviceClient, ModbusConnectionError
from modbridge.modbus.poller import DevicePoller
from modbridge.profiles.model import Profile
from tests.conftest import free_port

FAST = {"fast": 0.05, "normal": 0.1, "slow": 0.2}


class FakeSink:
    def __init__(self):
        self.values = {}
        self.availability = []
        self.diags = []

    def publish_point(self, device_id, point, value):
        self.values[point.id] = value

    def publish_availability(self, device_id, online):
        self.availability.append(online)

    def publish_diag(self, device_id, diag):
        self.diags.append(diag)

    def publish_sunspec(self, *a):
        pass


def make_poller(profile, port, sink, **kw):
    client = DeviceClient("127.0.0.1", port, profile.defaults.unit_id, timeout=0.5, request_gap=0)
    return DevicePoller(
        "demo", profile, client, kw.pop("intervals", FAST), sink, Backoff(0.01, 0.05)
    )


async def run_for(poller, seconds):
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.sleep(seconds)
    stop.set()
    await asyncio.wait_for(task, 5)


async def test_poll_once_reads_all_points(simulator, demo_profile):
    device, port = simulator
    sink = FakeSink()
    poller = make_poller(demo_profile, port, sink)
    await poller.client.connect()
    for poll_class in poller.plan:
        await poller.poll(poll_class)
    await poller.client.close()
    expected = {p.id for p in demo_profile.active_points}
    assert set(sink.values) == expected
    assert sink.values["heiz_sollwert"] == 37.5
    assert sink.values["betriebsstunden"] == device.values["betriebsstunden"]  # CDAB decoded
    assert sink.values["stoerung_bits"]["durchfluss_ok"] is True
    assert sink.availability == [True]


async def test_online_only_after_every_poll_class_was_read(simulator, demo_profile):
    """Points of a class not read yet still have the values of the previous run on the
    broker: the device must not look available before."""
    _, port = simulator
    sink = FakeSink()
    poller = make_poller(demo_profile, port, sink)
    assert len(poller.plan) > 1
    await poller.client.connect()
    classes = list(poller.plan)
    for poll_class in classes[:-1]:
        await poller.poll(poll_class)
    assert sink.availability == []
    await poller.poll(classes[-1])
    await poller.client.close()
    assert sink.availability == [True]


async def test_run_loop_polls_repeatedly(simulator, demo_profile):
    _, port = simulator
    sink = FakeSink()
    poller = make_poller(demo_profile, port, sink)
    await run_for(poller, 0.6)
    assert poller.diag.polls >= 6
    assert poller.diag.errors == 0
    assert sink.availability == [True]
    assert sink.diags[-1]["connected"] is True
    assert not poller.client.connected  # closed on stop


async def test_unreachable_device_goes_offline_after_three_failures(demo_profile):
    sink = FakeSink()
    poller = make_poller(demo_profile, free_port(), sink)  # nothing listens there
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    for _ in range(200):
        if sink.availability:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 10)
    assert sink.availability == [False]
    assert poller._failures >= 3
    assert sink.diags[-1]["connected"] is False


async def test_rejected_block_is_split(simulator, demo_profile):
    """A point beyond what the device serves must not hide its block neighbours."""
    _, port = simulator
    data = demo_profile.model_dump(by_alias=True)
    data["points"].append(
        {
            "id": "gibts_nicht",
            "name": "X",
            "register": "input",
            "address": 47,
            "type": "uint16",
            "poll": "slow",
        }
    )
    profile = Profile.model_validate(data)
    sink = FakeSink()
    poller = make_poller(profile, port, sink)
    slow_before = len(poller.plan["slow"])
    await poller.client.connect()
    await poller.poll("slow")
    await poller.client.close()
    assert "seriennummer" in sink.values  # neighbour still read
    assert "gibts_nicht" not in sink.values
    assert len(poller.plan["slow"]) > slow_before  # split permanently
    assert poller.diag.errors == 1
    assert "gibts_nicht" in poller.diag.last_error
    # the web UI shows which point it is and what the device said
    assert list(poller.diag.as_dict()["unreadable"]) == ["gibts_nicht"]
    assert "Exception" in poller.diag.unreadable["gibts_nicht"]


async def test_reconnect_after_server_restart(demo_profile):
    from pymodbus.server import ModbusTcpServer

    from modbridge.simulator import SimulatedDevice

    port = free_port()
    sim = SimulatedDevice(demo_profile, seed=1)

    async def start():
        srv = ModbusTcpServer(sim.build_simdevice(), address=("127.0.0.1", port))
        await srv.serve_forever(background=True)
        await asyncio.sleep(0.05)
        return srv

    server = await start()
    sink = FakeSink()
    poller = make_poller(demo_profile, port, sink)
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.sleep(0.3)
    await server.shutdown()
    for _ in range(200):
        if sink.availability[-1] is False:
            break
        await asyncio.sleep(0.05)
    assert sink.availability[-1] is False
    polls_offline = poller.diag.polls
    server = await start()
    for _ in range(200):
        if sink.availability[-1] is True and poller.diag.polls > polls_offline:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 5)
    await server.shutdown()
    assert sink.availability == [True, False, True]


async def test_unknown_poll_class_rejected(demo_profile):
    with pytest.raises(ValueError, match="Poll-Klasse"):
        make_poller(demo_profile, 1, FakeSink(), intervals={"normal": 1})


async def test_read_without_connection_raises(demo_profile):
    from modbridge.modbus.planner import plan_reads

    client = DeviceClient("127.0.0.1", 1, 1)
    block = plan_reads(demo_profile)["normal"][0]
    with pytest.raises(ModbusConnectionError):
        await client.read(block)


async def test_request_gap_is_respected(simulator, demo_profile):
    import time

    from modbridge.modbus.planner import plan_reads

    _, port = simulator
    client = DeviceClient("127.0.0.1", port, 1, request_gap=0.1)
    await client.connect()
    block = plan_reads(demo_profile)["normal"][0]
    t0 = time.monotonic()
    for _ in range(4):
        await client.read(block)
    elapsed = time.monotonic() - t0
    await client.close()
    assert elapsed >= 0.3


def test_backoff_sequence():
    b = Backoff(1, 60)
    assert [b.next() for _ in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    b.reset()
    assert b.next() == 1


# --- devices that stay silent instead of answering with a Modbus exception -------------


class SilentClient:
    """Answers single registers 100 and 102 only; everything else gets no answer."""

    host, port = "sim", 502

    def __init__(self):
        self.connected = False
        self.requests = []

    async def connect(self):
        self.connected = True

    async def close(self):
        self.connected = False

    async def read(self, block):
        if not self.connected:
            raise ModbusConnectionError("Nicht verbunden")
        self.requests.append((block.start, block.count))
        if block.count == 1 and block.start in (100, 102):
            return [block.start]
        self.connected = False
        raise ModbusConnectionError("Lesefehler: No response received")


def silent_profile():
    def point(pid, address):
        return {
            "id": pid,
            "name": pid,
            "register": "holding",
            "address": address,
            "type": "uint16",
            "poll": "fast",
        }

    return Profile.model_validate(
        {
            "id": "silent",
            "manufacturer": "Test",
            "model": "Silent",
            "points": [point("a", 100), point("b", 101), point("c", 102)],
        }
    )


async def test_silent_block_is_split_and_silent_point_skipped():
    sink = FakeSink()
    client = SilentClient()
    poller = DevicePoller(
        "silent", silent_profile(), client, {"fast": 0.02}, sink, Backoff(0.01, 0.02)
    )
    assert [(b.start, b.count) for b in poller.plan["fast"]] == [(100, 3)]
    await run_for(poller, 1.0)
    assert [(b.start, b.count) for b in poller.plan["fast"]] == [(100, 1), (102, 1)]
    assert poller.skipped_points == ["b"]
    assert sink.values == {"a": 100, "c": 102}
    assert sink.availability[-1] is True
    assert poller.diag.polls >= 3


async def test_silent_first_point_does_not_block_the_device():
    """The very first register gets no answer: the others are still found and read."""
    profile = silent_profile()
    for p, address in zip(profile.points, (99, 100, 102), strict=True):
        p.address = address
    sink = FakeSink()
    poller = DevicePoller(
        "silent", profile, SilentClient(), {"fast": 0.02}, sink, Backoff(0.01, 0.02)
    )
    await run_for(poller, 1.5)
    assert poller.skipped_points == ["a"]
    assert sink.values == {"b": 100, "c": 102}
    assert sink.availability[-1] is True


async def test_silent_device_keeps_all_points():
    """Nothing answers at all (device off behind a gateway): no point is given up."""

    class Dead(SilentClient):
        async def read(self, block):
            self.connected = False
            raise ModbusConnectionError("Lesefehler: No response received")

    sink = FakeSink()
    poller = DevicePoller(
        "silent", silent_profile(), Dead(), {"fast": 0.02}, sink, Backoff(0.01, 0.02)
    )
    await run_for(poller, 0.6)
    assert poller.skipped_points == []
    assert sum(len(b.points) for b in poller.plan["fast"]) == 3
    assert sink.availability == [False]


async def test_single_register_written_with_fc16(simulator, demo_profile, monkeypatch):
    """`multiple=True`: one register goes out as FC16, never as FC06."""
    from modbridge.modbus.planner import ReadBlock
    from modbridge.profiles.model import RegisterType

    _, port = simulator
    client = DeviceClient("127.0.0.1", port, 1, timeout=0.5, request_gap=0)
    await client.connect()

    async def no_fc06(*a, **kw):
        raise AssertionError("FC06 used")

    monkeypatch.setattr(client._client, "write_register", no_fc06)
    await client.write(RegisterType.HOLDING, 101, [400], multiple=True)
    block = ReadBlock(RegisterType.HOLDING, 101, 1, "fast", ())
    assert await client.read(block) == [400]
    await client.close()


async def test_skipped_point_is_reported_and_old_error_fades():
    sink = FakeSink()
    poller = DevicePoller(
        "silent", silent_profile(), SilentClient(), {"fast": 0.02}, sink, Backoff(0.01, 0.02)
    )
    await run_for(poller, 1.5)
    diag = poller.diag.as_dict()
    assert diag["skipped"] == ["b"]
    assert diag["last_error"] is None  # only clean polls since the point was given up
    assert diag["unreadable"] == {}  # "skipped" says it already
    assert diag["hint"] is None


class DroppingClient:
    """Answers, but the connection is gone again before the next poll (second client)."""

    host, port = "sim", 502

    def __init__(self):
        self.connected = False

    async def connect(self):
        self.connected = True

    async def close(self):
        self.connected = False

    async def read(self, block):
        if not self.connected:
            raise ModbusConnectionError("Nicht verbunden")
        self.connected = False  # cut right after the answer
        return [1] * block.count


async def test_hint_when_a_working_connection_is_cut_again_and_again():
    profile = silent_profile()
    profile.points[:] = profile.points[:1]
    poller = DevicePoller(
        "logo", profile, DroppingClient(), {"fast": 0.02}, FakeSink(), Backoff(0.01, 0.02)
    )
    await run_for(poller, 1.0)
    assert poller.diag.hint and "anderes Programm" in poller.diag.hint
    assert poller.diag.polls >= 5


async def test_rtu_over_tcp(demo_profile):
    """A serial converter that only passes RTU frames through: `framer: rtu`."""
    from pymodbus import FramerType
    from pymodbus.server import ModbusTcpServer

    from modbridge.simulator import SimulatedDevice
    from tests.conftest import free_port

    port = free_port()
    server = ModbusTcpServer(
        SimulatedDevice(demo_profile, seed=1).build_simdevice(),
        address=("127.0.0.1", port),
        framer=FramerType.RTU,
    )
    await server.serve_forever(background=True)
    try:
        sink = FakeSink()
        client = DeviceClient("127.0.0.1", port, 1, timeout=0.5, request_gap=0, framer="rtu")
        poller = DevicePoller("demo", demo_profile, client, FAST, sink, Backoff(0.01, 0.05))
        await run_for(poller, 0.5)
        assert poller.online is True and poller.diag.errors == 0
        assert isinstance(poller.last_values["vorlauf_temp"], float)

        # the same device asked with plain Modbus TCP frames gives no usable answer
        wrong = DeviceClient("127.0.0.1", port, 1, timeout=0.3, request_gap=0)
        other = DevicePoller("demo2", demo_profile, wrong, FAST, FakeSink(), Backoff(0.01, 0.05))
        await run_for(other, 0.6)
        assert not other.last_values
    finally:
        await server.shutdown()
