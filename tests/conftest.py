"""Shared fixtures: running simulator, in-process MQTT broker, Windows event loop."""

import asyncio
import contextlib
import logging
import socket
import sys
import time

import pytest
from pymodbus.server import ModbusTcpServer

from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.simulator import SimulatedDevice

logging.getLogger("pymodbus").setLevel(logging.ERROR)
logging.getLogger("amqtt").setLevel(logging.ERROR)
logging.getLogger("transitions").setLevel(logging.ERROR)

DEMO = BUNDLED_PROFILE_DIR / "demo_heatpump.yaml"


def pytest_asyncio_loop_factories(config, item):
    # aiomqtt (paho) needs add_reader(), which the Windows Proactor loop lacks
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def demo_profile():
    return load_profile_file(DEMO)


@pytest.fixture
async def simulator(demo_profile):
    """Running demo simulator on localhost: yields (SimulatedDevice, port)."""
    device = SimulatedDevice(demo_profile, seed=42)
    port = free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    try:
        yield device, port
    finally:
        with contextlib.suppress(Exception):
            await server.shutdown()


@pytest.fixture
async def mqtt_broker():
    """In-process MQTT broker (amqtt) on localhost: yields the port."""
    from amqtt.broker import Broker

    port = free_port()
    broker = Broker(
        {
            "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True},
            },
        }
    )
    await broker.start()
    try:
        yield port
    finally:
        # amqtt sometimes never finishes closing its sessions; the test is over by then
        with contextlib.suppress(Exception):
            await asyncio.wait_for(broker.shutdown(), 10)


@pytest.fixture
async def slow_start_device():
    """Modbus TCP server that drops every request of the first 0.4 s of a connection."""
    quiet = 0.4

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connected = time.monotonic()
        try:
            while True:
                head = await reader.readexactly(7)
                body = await reader.readexactly(int.from_bytes(head[4:6], "big") - 1)
                if time.monotonic() - connected < quiet:
                    continue  # like the dongle: taken at TCP level, never answered
                count = int.from_bytes(body[3:5], "big")
                pdu = bytes([body[0], 2 * count]) + b"\x00\x07" * count
                writer.write(head[:4] + (len(pdu) + 1).to_bytes(2, "big") + head[6:7] + pdu)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    port = free_port()
    server = await asyncio.start_server(handle, "127.0.0.1", port)
    try:
        yield port
    finally:
        server.close()
        await server.wait_closed()
