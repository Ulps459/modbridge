"""Write commands end-to-end: MQTT /set -> modbridge -> simulator -> read-back -> /result.

Simulator and broker run on 127.0.0.1; no real devices are involved.
"""

import asyncio
import json

import aiomqtt
import pytest

from modbridge.config import parse_config
from modbridge.main import active_devices, run_gateway
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles
from tests.test_publisher import Collector

BASE = "modbridge/demo_wp"


def make_config(sim_port, mqtt_port, write_enabled=True, write_lock=False, watchdog=None):
    dev = {
        "id": "demo_wp",
        "name": "Demo-WP",
        "profile": "demo_heatpump",
        "host": "127.0.0.1",
        "port": sim_port,
        "write_enabled": write_enabled,
        "timeout": "500ms",
        "request_gap": "5ms",
    }
    if watchdog:
        dev["watchdog"] = watchdog
    return parse_config(
        {
            "mqtt": {"host": "127.0.0.1", "port": mqtt_port},
            "poll_classes": {"fast": "200ms", "normal": "300ms", "slow": "500ms"},
            "write_lock": write_lock,
            "devices": [dev],
        },
        {},
    )


class Gateway:
    def __init__(self, cfg, state_dir, dry_run=False):
        self.cfg, self.state_dir, self.dry_run = cfg, state_dir, dry_run

    async def __aenter__(self):
        devices = active_devices(self.cfg, load_profiles([BUNDLED_PROFILE_DIR]))
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(
            run_gateway(
                self.cfg, devices, self.stop, state_dir=self.state_dir, dry_run=self.dry_run
            )
        )
        return self

    async def __aexit__(self, *exc):
        self.stop.set()
        await asyncio.wait_for(self.task, 15)


async def send(col, point, payload, retain=False):
    """Publish a command and wait for the next .../result."""
    topic = f"{BASE}/{point}/result"
    before = col.count.get(topic, 0)
    await col.client.publish(f"{BASE}/{point}/set", payload, retain=retain)
    for _ in range(250):
        if col.count.get(topic, 0) > before:
            return json.loads(col.last[topic])
        await asyncio.sleep(0.02)
    raise AssertionError(f"kein Ergebnis auf {topic}")


async def ready(col):
    await col.wait_for(f"{BASE}/availability", "online")
    await col.wait_for(f"{BASE}/heiz_sollwert")


@pytest.fixture
def setup(simulator, mqtt_broker, tmp_path):
    sim, sim_port = simulator
    return sim, sim_port, mqtt_broker, tmp_path


async def test_write_via_mqtt(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        result = await send(col, "heiz_sollwert", "45.5")
        assert result["ok"] is True, result
        assert result["value"] == 45.5 and result["error"] is None
        assert sim.values["heiz_sollwert"] == 45.5
        await col.wait_for(f"{BASE}/heiz_sollwert", "45.5")

        assert (await send(col, "betriebsart", "Heizen"))["ok"]
        await col.wait_for(f"{BASE}/betriebsart", "Heizen")
        assert (await send(col, "ww_boost", "ON"))["ok"]
        await col.wait_for(f"{BASE}/ww_boost", "ON")

    audit = [json.loads(x) for x in (tmp_path / "audit.log").read_text("utf-8").splitlines()]
    assert [a["point"] for a in audit] == ["heiz_sollwert", "betriebsart", "ww_boost"]
    assert all(a["ok"] and a["source"] == "mqtt" for a in audit)


async def test_rejections_via_mqtt(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        r = await send(col, "heiz_sollwert", "80")
        assert r["ok"] is False and "außerhalb" in r["error"]
        r = await send(col, "firmware", "1")
        assert r["ok"] is False and "nur lesbar" in r["error"]
        r = await send(col, "evu_sperre", "ON")
        assert r["ok"] is False and "Web-UI" in r["error"]
        assert sim.values["heiz_sollwert"] == 37.5


async def test_device_not_write_enabled(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port, write_enabled=False)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        r = await send(col, "heiz_sollwert", "40")
        assert r["ok"] is False and "nicht freigegeben" in r["error"]
        assert sim.values["heiz_sollwert"] == 37.5


async def test_dry_run_via_mqtt(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path, dry_run=True):
        await ready(col)
        await col.wait_for("modbridge/bridge/dry_run", "ON")
        r = await send(col, "heiz_sollwert", "40")
        assert r["ok"] is True and r["dry_run"] is True
        assert sim.values["heiz_sollwert"] == 37.5


async def test_write_lock_switch(setup):
    _, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        disc = json.loads(
            await col.wait_for("homeassistant/switch/modbridge_bridge/write_lock/config")
        )
        assert disc["command_topic"] == "modbridge/bridge/write_lock/set"

        await col.client.publish("modbridge/bridge/write_lock/set", "ON")
        await col.wait_for("modbridge/bridge/write_lock", "ON")
        r = await send(col, "heiz_sollwert", "40")
        assert r["ok"] is False and "Schreibschutz" in r["error"]

        await col.client.publish("modbridge/bridge/write_lock/set", "OFF")
        await col.wait_for("modbridge/bridge/write_lock", "OFF")
        assert (await send(col, "heiz_sollwert", "40"))["ok"]


async def test_write_lock_survives_restart(setup):
    _, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        await col.client.publish("modbridge/bridge/write_lock/set", "ON")
        await col.wait_for("modbridge/bridge/write_lock", "ON")
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        # retained messages of the first run arrive at once; wait until the NEW gateway
        # has subscribed (it sends discovery after subscribing) before sending commands
        disc = "homeassistant/switch/modbridge_bridge/write_lock/config"
        for _ in range(250):
            if col.count.get(disc, 0) >= 2:
                break
            await asyncio.sleep(0.02)
        assert col.count.get(disc, 0) >= 2
        await ready(col)
        assert await col.wait_for("modbridge/bridge/write_lock") == "ON"
        r = await send(col, "heiz_sollwert", "40")
        assert r["ok"] is False and "Schreibschutz" in r["error"]


async def test_retained_command_is_ignored_and_deleted(setup):
    """A retained /set lying on the broker must never be executed on start."""
    sim, sim_port, mqtt_port, tmp_path = setup
    async with aiomqtt.Client("127.0.0.1", mqtt_port, identifier="ha-fake") as c:
        await c.publish(f"{BASE}/heiz_sollwert/set", "50", retain=True)

    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        await asyncio.sleep(0.5)
        assert sim.values["heiz_sollwert"] == 37.5  # not executed
        assert f"{BASE}/heiz_sollwert/result" not in col.last

    # the broker no longer holds the retained command
    async with Collector(mqtt_port) as late:
        await asyncio.sleep(0.4)
        assert late.last.get(f"{BASE}/heiz_sollwert/set", "") == ""


async def test_live_retained_command_is_deleted_after_execution(setup):
    _, sim_port, mqtt_port, tmp_path = setup
    cfg = make_config(sim_port, mqtt_port)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        r = await send(col, "heiz_sollwert", "41", retain=True)
        assert r["ok"]
    async with Collector(mqtt_port) as late:
        await asyncio.sleep(0.4)
        assert late.last.get(f"{BASE}/heiz_sollwert/set", "") == ""


async def test_watchdog_counts_and_pauses_with_lock(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    wd = {"point": "watchdog_zaehler", "mode": "counter", "interval": "100ms"}
    cfg = make_config(sim_port, mqtt_port, watchdog=wd)
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path):
        await ready(col)
        await asyncio.sleep(0.6)
        first = sim.values["watchdog_zaehler"]
        assert first >= 2
        await col.client.publish("modbridge/bridge/write_lock/set", "ON")
        await col.wait_for("modbridge/bridge/write_lock", "ON")
        await asyncio.sleep(0.15)
        paused_at = sim.values["watchdog_zaehler"]
        await asyncio.sleep(0.5)
        assert sim.values["watchdog_zaehler"] == paused_at  # lock stops the watchdog
        await col.client.publish("modbridge/bridge/write_lock/set", "OFF")
        await asyncio.sleep(0.5)
        assert sim.values["watchdog_zaehler"] > paused_at


async def test_watchdog_paused_in_dry_run(setup):
    sim, sim_port, mqtt_port, tmp_path = setup
    wd = {"point": "watchdog_zaehler", "interval": "100ms"}
    cfg = make_config(sim_port, mqtt_port, watchdog=wd)
    initial = sim.values["watchdog_zaehler"]
    async with Collector(mqtt_port) as col, Gateway(cfg, tmp_path, dry_run=True):
        await ready(col)
        await asyncio.sleep(0.5)
        assert sim.values["watchdog_zaehler"] == initial  # nothing written
