"""Command line entry points and rarely hit error paths (all against fakes/simulator)."""

import asyncio
import contextlib
import shutil
import socket
from pathlib import Path

import pytest
from pymodbus.exceptions import ModbusIOException

from modbridge import main as main_mod
from modbridge import simulator
from modbridge.modbus.client import (
    DeviceClient,
    ModbusConnectionError,
    ModbusUnconfirmedWrite,
)
from modbridge.modbus.planner import ReadBlock
from modbridge.profiles.model import RegisterType
from tests.conftest import free_port

REPO = Path(__file__).resolve().parents[1]


# --- simulator ---------------------------------------------------------------------


def test_simulator_cli_profile_and_sunspec(monkeypatch):
    calls = []

    async def fake_serve(profile, host, port, unit_id, seed, fixed, framer="tcp"):
        calls.append((profile.id, host, port, unit_id, seed, fixed))

    monkeypatch.setattr(simulator, "serve", fake_serve)
    simulator.main(
        ["--profile", "demo_heatpump", "--port", "1502", "--unit-id", "7", "--seed", "3"]
    )
    simulator.main(["--sunspec", "1,103", "--host", "127.0.0.1"])

    assert calls[0] == ("demo_heatpump", "0.0.0.0", 1502, 7, 3, None)
    sunspec_id, host, _port, _unit, _seed, fixed = calls[1]
    assert host == "127.0.0.1" and sunspec_id and fixed  # SunSpec device with fixed header


def test_simulator_cli_needs_a_source():
    with pytest.raises(SystemExit):
        simulator.main([])


async def test_simulator_serves_until_cancelled(demo_profile):
    port = free_port()
    task = asyncio.create_task(simulator.serve(demo_profile, "127.0.0.1", port, seed=1))
    for _ in range(100):
        if simulator.port_in_use("127.0.0.1", port):
            break
        await asyncio.sleep(0.05)
    assert simulator.port_in_use("127.0.0.1", port)

    with pytest.raises(SystemExit, match="bereits belegt"):  # second simulator on the port
        await simulator.serve(demo_profile, "127.0.0.1", port)

    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert not simulator.port_in_use("127.0.0.1", port)  # server is shut down


# --- main ------------------------------------------------------------------------


def test_main_runs_the_gateway(tmp_path, monkeypatch):
    shutil.copy(REPO / "config" / "devices.example.yaml", tmp_path / "devices.yaml")
    monkeypatch.setenv("MODBRIDGE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("MQTT_HOST", "localhost")
    monkeypatch.setenv("DRY_RUN", "1")
    seen = {}

    async def fake_main(cfg, devices, state_dir, dry_run, web, library):
        seen.update(devices=[d.id for d, _ in devices], state_dir=state_dir, dry_run=dry_run)

    monkeypatch.setattr(main_mod, "_main_async", fake_main)
    assert main_mod.main([]) == 0
    assert seen["devices"] and seen["state_dir"] == tmp_path and seen["dry_run"] is True


async def test_main_async_stops_with_the_gateway(tmp_path, monkeypatch):
    seen = {}

    async def fake_gateway(cfg, devices, stop, **kwargs):
        seen.update(kwargs, stop=stop)

    monkeypatch.setattr(main_mod, "run_gateway", fake_gateway)
    await main_mod._main_async("cfg", [], tmp_path, True, None, None)
    assert seen["state_dir"] == tmp_path and seen["dry_run"] is True
    assert isinstance(seen["stop"], asyncio.Event)


# --- Modbus client: answers a real device can give, a simulator does not -------------


class _Answer:
    """Modbus answer without exception code: neither data nor a proper error."""

    def __init__(self, error):
        self._error = error
        self.registers = [1]
        self.bits = [True]

    def isError(self):
        return self._error


class _FakeModbus:
    connected = True

    def __init__(self, answer=None, exc=None):
        self.answer, self.exc, self.closed = answer, exc, False

    async def _reply(self, *args, **kwargs):
        if self.exc is not None:
            raise self.exc
        return self.answer

    read_holding_registers = read_input_registers = read_coils = read_discrete_inputs = _reply
    write_register = write_registers = write_coil = _reply

    def close(self):
        self.closed = True


def _client(fake):
    client = DeviceClient("127.0.0.1", 502, 1, timeout=1, request_gap=0)
    client._client = fake
    return client


BLOCK = ReadBlock(RegisterType.HOLDING, 0, 2, "normal", ())


async def test_read_garbage_answer_drops_the_connection():
    fake = _FakeModbus(_Answer(error=True))
    client = _client(fake)
    with pytest.raises(ModbusConnectionError, match="Ungültige Antwort"):
        await client.read(BLOCK)
    assert fake.closed and client._client is None


async def test_read_short_answer_is_an_error():
    client = _client(_FakeModbus(_Answer(error=False)))  # 1 register instead of 2
    with pytest.raises(ModbusConnectionError, match="2 Register erwartet, 1 erhalten"):
        await client.read(BLOCK)


async def test_read_io_error_drops_the_connection():
    fake = _FakeModbus(exc=ModbusIOException("keine Antwort"))
    with pytest.raises(ModbusConnectionError, match="Lesefehler"):
        await _client(fake).read(BLOCK)
    assert fake.closed


async def test_write_without_answer_is_unconfirmed():
    """Nobody knows whether the device took the value: never repeated automatically."""
    fake = _FakeModbus(exc=TimeoutError())
    with pytest.raises(ModbusUnconfirmedWrite):
        await _client(fake).write(RegisterType.HOLDING, 10, [1])
    assert fake.closed


async def test_write_garbage_answer_and_wrong_use():
    client = _client(_FakeModbus(_Answer(error=True)))
    with pytest.raises(ModbusConnectionError, match="Ungültige Antwort"):
        await client.write(RegisterType.HOLDING, 10, [1, 2])
    client = _client(_FakeModbus(_Answer(error=False)))
    with pytest.raises(ValueError, match="genau eine Coil"):
        await client.write(RegisterType.COIL, 1, [1, 0])
    with pytest.raises(ValueError, match="nicht schreibbar"):
        await client.write(RegisterType.INPUT, 1, [1])


async def test_connect_refused_is_a_connection_error():
    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = DeviceClient("127.0.0.1", port, 1, timeout=0.5, request_gap=0)
    with pytest.raises(ModbusConnectionError):
        await client.connect()
    assert client._client is None
