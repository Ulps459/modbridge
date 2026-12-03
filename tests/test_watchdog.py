"""Unit tests for watchdog target validation and value sequences."""

import pytest

from modbridge.config import WatchdogConfig, parse_config
from modbridge.main import check_devices
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles
from modbridge.profiles.model import Point
from modbridge.safety.watchdog import Watchdog, watchdog_problem


def p(**kw):
    base = {
        "id": "hb",
        "name": "HB",
        "register": "holding",
        "address": 0,
        "type": "uint16",
        "access": "rw",
        "write": {"min": 0, "max": 3},
    }
    base.update(kw)
    return Point.model_validate(base)


def wd(mode="counter"):
    return WatchdogConfig(point="hb", mode=mode, interval="1s")


class DummyGuard:
    def __init__(self, ok=True):
        self.ok = ok
        self.written = []

    async def write_raw(self, device_id, point, value):
        if self.ok:
            self.written.append(value)
        return self.ok


async def test_counter_wraps():
    guard = DummyGuard()
    dog = Watchdog("d", p(), wd(), guard)
    for _ in range(6):
        await dog.tick()
    assert guard.written == [0, 1, 2, 3, 0, 1]


async def test_counter_does_not_advance_while_paused():
    guard = DummyGuard(ok=False)
    dog = Watchdog("d", p(), wd(), guard)
    await dog.tick()
    await dog.tick()
    assert dog.next_value() == 0 and dog.writes == 0


async def test_toggle_bool_coil():
    guard = DummyGuard()
    coil = p(register="coil", type="bool", write=None)
    dog = Watchdog("d", coil, wd("toggle"), guard)
    for _ in range(4):
        await dog.tick()
    assert guard.written == [False, True, False, True]


async def test_toggle_integer():
    guard = DummyGuard()
    dog = Watchdog("d", p(write={"allowed": [0, 1]}), wd("toggle"), guard)
    for _ in range(3):
        await dog.tick()
    assert guard.written == [0, 1, 0]


@pytest.mark.parametrize(
    ("point", "mode", "msg"),
    [
        (None, "counter", "nicht im Profil"),
        (p(access="r", write=None), "counter", "schreibbar"),
        (p(address="TODO"), "counter", "schreibbar"),
        (p(register="coil", type="bool", write=None), "counter", "ganzzahlig"),
        (p(type="float32"), "counter", "ganzzahlig"),
        (p(write={"min": 5, "max": 5}), "counter", "zu klein"),
        (p(write={"min": 2, "max": 9}), "toggle", "0 und 1"),
        (p(type="bool", write={"confirm": True}), "toggle", "confirm"),
    ],
)
def test_watchdog_problems(point, mode, msg):
    problem = watchdog_problem(point, wd(mode))
    assert problem is not None and msg in problem


def test_check_devices_reports_bad_watchdog():
    cfg = parse_config(
        {
            "mqtt": {"host": "h"},
            "devices": [
                {
                    "id": "a",
                    "name": "A",
                    "profile": "demo_heatpump",
                    "host": "h",
                    "watchdog": {"point": "firmware"},
                },
                {
                    "id": "b",
                    "name": "B",
                    "profile": "demo_heatpump",
                    "host": "h",
                    "watchdog": {"point": "watchdog_zaehler"},
                },
            ],
        },
        {},
    )
    problems = check_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))
    assert "schreibbar" in problems["a"]
    assert "b" not in problems
