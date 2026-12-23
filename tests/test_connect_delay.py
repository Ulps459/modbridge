"""Devices that ignore a request right after the TCP handshake (Huawei SDongle)."""

import time

import pytest

from modbridge.config import DeviceConfig
from modbridge.modbus.client import DeviceClient, ModbusConnectionError
from modbridge.modbus.planner import ReadBlock
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.profiles.model import RegisterType
from modbridge.web import explorer
from modbridge.web.explorer import ExplorerRequest, read_registers
from tests.conftest import free_port

BLOCK = ReadBlock(RegisterType.HOLDING, 0, 2, "test", ())


async def test_request_right_after_connect_stays_unanswered(slow_start_device):
    client = DeviceClient("127.0.0.1", slow_start_device, 1, timeout=0.6)
    await client.connect()
    with pytest.raises(ModbusConnectionError):
        await client.read(BLOCK)


async def test_connect_delay_holds_the_first_request_back(slow_start_device):
    client = DeviceClient("127.0.0.1", slow_start_device, 1, timeout=0.6, connect_delay=0.5)
    try:
        await client.connect()
        start = time.monotonic()
        assert await client.read(BLOCK) == [7, 7]
        assert time.monotonic() - start >= 0.45
        start = time.monotonic()
        assert await client.read(BLOCK) == [7, 7]  # only the first request waits
        assert time.monotonic() - start < 0.3
    finally:
        await client.close()


async def test_connection_test_tries_again_with_a_delay(slow_start_device, monkeypatch):
    monkeypatch.setattr(explorer, "TIMEOUT", 0.6)
    monkeypatch.setattr(explorer, "SLOW_START_DELAY", 0.5)
    req = ExplorerRequest(host="127.0.0.1", port=slow_start_device, start=0, count=2)
    info: dict = {}
    assert await read_registers(req, None, info) == [7, 7]
    assert info == {"slow_start": 0.5}


async def test_nothing_listening_is_not_tried_twice(monkeypatch):
    monkeypatch.setattr(explorer, "TIMEOUT", 0.5)
    monkeypatch.setattr(explorer, "SLOW_START_DELAY", 5.0)
    req = ExplorerRequest(host="127.0.0.1", port=free_port(), start=0, count=2)
    start = time.monotonic()
    with pytest.raises(ModbusConnectionError, match="fehlgeschlagen"):
        await read_registers(req)
    assert time.monotonic() - start < 4


def test_device_setting_wins_over_the_profile():
    profile = load_profile_file(BUNDLED_PROFILE_DIR / "huawei_sun2000.yaml")
    assert profile.defaults.connect_delay == 2.0
    base = {"id": "pv", "name": "PV", "profile": "huawei_sun2000", "host": "h"}
    assert DeviceConfig(**base).connect_delay_for(profile.defaults.connect_delay) == 2.0
    own = DeviceConfig(**base, connect_delay="500ms")
    assert own.connect_delay_for(profile.defaults.connect_delay) == 0.5
    assert DeviceConfig(**base, connect_delay=0).connect_delay_for(2.0) == 0.0


def test_other_profiles_do_not_wait():
    for path in sorted(BUNDLED_PROFILE_DIR.glob("*.yaml")):
        if not path.name.startswith("_") and path.stem != "huawei_sun2000":
            assert load_profile_file(path).defaults.connect_delay == 0.0, path.name
