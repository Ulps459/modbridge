"""Calculated points: formula check, profile validation, polling, discovery, web UI."""

import asyncio

import pytest
import yaml
from pydantic import ValidationError

from modbridge.config import DeviceConfig
from modbridge.modbus.client import Backoff, DeviceClient
from modbridge.modbus.poller import DevicePoller
from modbridge.mqtt.discovery import device_discovery
from modbridge.mqtt.topics import Topics
from modbridge.profiles.formula import FormulaError, evaluate, names, parse
from modbridge.profiles.model import Profile

FAST = {"fast": 0.05, "normal": 0.1, "slow": 0.2}


@pytest.mark.parametrize(
    ("text", "values", "result"),
    [
        ("a + b", {"a": 1, "b": 2.5}, 3.5),
        ("(a - b) * 2 / 4", {"a": 10, "b": 4}, 3.0),
        ("-a", {"a": 3}, -3.0),
        ("max(a, b, 0)", {"a": -1, "b": -2}, 0.0),
        ("min(a, 5)", {"a": 7}, 5.0),
        ("abs(a) * 230 / 1000", {"a": -10}, 2.3),
        ("round(a / 3, 2)", {"a": 1}, 0.33),
        ("a / b", {"a": 1, "b": 0}, None),
        ("a + b", {"a": 1}, None),
    ],
)
def test_formula(text, values, result):
    tree = parse(text)
    got = evaluate(tree, values)
    assert got == (pytest.approx(result) if result is not None else None)


def test_formula_names():
    assert names(parse("abs(a_1) + max(b, c2) * a_1 - 3")) == {"a_1", "b", "c2"}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a +",
        "__import__('os').system('x')",
        "a.b",
        "a ** 2",
        "a if b else 1",
        "'text'",
        "True",
        "open(a)",
        "min",
        "abs(a, b)",
        "a[0]",
        "lambda: 1",
        "a == b",
        "x" * 400,
    ],
)
def test_formula_rejects_everything_else(text):
    with pytest.raises(FormulaError):
        parse(text)


def with_calculated(demo_profile, *entries) -> Profile:
    data = demo_profile.model_dump(mode="json", by_alias=True, exclude_defaults=True)
    data["calculated"] = list(entries)
    return Profile.model_validate(data)


SPREAD = {
    "id": "spreizung",
    "name": "Spreizung",
    "name_en": "Spread",
    "formula": "vorlauf_temp - ruecklauf_temp",
    "unit": "K",
    "state_class": "measurement",
    "precision": 1,
}


def test_profile_checks_calculated_points(demo_profile):
    profile = with_calculated(demo_profile, SPREAD)
    point = profile.all_points[-1]
    assert point.id == "spreizung" and point.effective_ha_component() == "sensor"
    assert not point.is_todo and not point.is_writable and point not in profile.active_points

    for change, message in [
        ({"formula": "vorlauf_temp - gibt_es_nicht"}, "gibt_es_nicht"),
        ({"formula": "seriennummer + 1"}, "seriennummer"),  # text
        ({"formula": "stoerung_bits + 1"}, "stoerung_bits"),  # bitfield
        ({"formula": "1 + 2"}, "nennt keinen Punkt"),
        ({"formula": "vorlauf_temp ** 2"}, "Erlaubt"),
        ({"id": "vorlauf_temp"}, "doppelt"),
    ]:
        with pytest.raises(ValidationError, match=message):
            with_calculated(demo_profile, {**SPREAD, **change})


async def test_poller_publishes_calculated_points(simulator, demo_profile):
    from tests.test_poller import FakeSink

    _, port = simulator
    half = {"id": "halb", "name": "Halb", "formula": "el_leistung / 0"}  # never a value
    profile = with_calculated(demo_profile, SPREAD, half)
    sink = FakeSink()
    client = DeviceClient("127.0.0.1", port, 1, timeout=0.5, request_gap=0)
    poller = DevicePoller("demo", profile, client, FAST, sink, Backoff(0.01, 0.05))
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.sleep(0.5)
    stop.set()
    await asyncio.wait_for(task, 5)

    values = poller.last_values
    expected = values["vorlauf_temp"] - values["ruecklauf_temp"]
    assert values["spreizung"] == pytest.approx(expected, abs=0.5)
    assert "halb" not in values
    assert "spreizung" in sink.values and "halb" not in sink.values


def test_discovery_of_calculated_points(demo_profile):
    profile = with_calculated(demo_profile, SPREAD)
    device = DeviceConfig(id="wp", name="WP", profile=profile.id, host="h")
    topics = Topics("modbridge")
    configs = dict(device_discovery(topics, "homeassistant", device, profile))
    payload = configs["homeassistant/sensor/modbridge_wp/spreizung/config"]
    assert payload["name"] == "Spreizung" and payload["unit_of_measurement"] == "K"
    assert payload["state_topic"] == "modbridge/wp/spreizung"
    assert payload["suggested_display_precision"] == 1 and "command_topic" not in payload
    english = dict(device_discovery(topics, "homeassistant", device, profile, language="en"))
    assert english["homeassistant/sensor/modbridge_wp/spreizung/config"]["name"] == "Spread"


async def test_edit_calculated_points_in_the_web_ui(tmp_path, monkeypatch):
    from tests.test_import_api import DEVICE, with_sync

    c, _ = await with_sync(tmp_path, monkeypatch)
    url = "/api/profiles/demo_heatpump/points"
    own_file = tmp_path / "profiles" / "demo_heatpump.yaml"

    def saved():
        return yaml.safe_load(own_file.read_text(encoding="utf-8"))["profile"]

    async with c:
        await c.post("/api/devices/add", json={**DEVICE, "id": "wp", "profile": "demo_heatpump"})
        r = await c.post(url, json={"point_id": None, "point": SPREAD, "calculated": True})
        assert r.status_code == 200, r.text
        assert saved()["calculated"] == [SPREAD]
        assert all(p["id"] != "spreizung" for p in saved()["points"])

        bad = {
            "point_id": "spreizung",
            "point": {"formula": "vorlauf_temp - x"},
            "calculated": True,
        }
        r = await c.post(url, json=bad)
        assert r.status_code == 422 and "x ist kein lesbarer" in r.json()["detail"]

        change = {"point_id": "spreizung", "point": {"precision": None}, "calculated": True}
        assert (await c.post(url, json=change)).status_code == 200
        assert "precision" not in saved()["calculated"][0]

        gone = {"point_id": "spreizung", "point": None, "calculated": True}
        assert (await c.post(url, json=gone)).status_code == 200
        assert "calculated" not in saved()
