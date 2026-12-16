"""Publisher tests against an in-process MQTT broker (amqtt)."""

import asyncio
import contextlib
import json

import aiomqtt

from modbridge.config import DeviceConfig, MqttConfig
from modbridge.mqtt.publisher import MqttPublisher

DEVICE = DeviceConfig(id="wp", name="WP", profile="demo_heatpump", host="sim")


class Collector:
    """Subscribes to everything and keeps the last payload per topic."""

    def __init__(self, port):
        self.port = port
        self.last: dict[str, str] = {}
        self.count: dict[str, int] = {}
        self.retained: dict[str, bool] = {}

    async def __aenter__(self):
        self.client = aiomqtt.Client("127.0.0.1", self.port, identifier="collector")
        await self.client.__aenter__()
        await self.client.subscribe("#")
        self.task = asyncio.create_task(self._loop())
        return self

    async def _loop(self):
        async for m in self.client.messages:
            t = str(m.topic)
            self.last[t] = m.payload.decode()
            self.count[t] = self.count.get(t, 0) + 1
            self.retained[t] = m.retain

    async def wait_for(self, topic, payload=None, timeout=5.0):
        for _ in range(int(timeout / 0.02)):
            if topic in self.last and (payload is None or self.last[topic] == payload):
                return self.last[topic]
            await asyncio.sleep(0.02)
        raise AssertionError(
            f"{topic}={payload!r} nicht empfangen, zuletzt {self.last.get(topic)!r}"
        )

    async def __aexit__(self, *exc):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, aiomqtt.MqttError):
            await self.task
        await self.client.__aexit__(None, None, None)


async def start(publisher):
    stop = asyncio.Event()
    task = asyncio.create_task(publisher.run(stop))
    for _ in range(250):
        if publisher.connected:
            break
        await asyncio.sleep(0.02)
    assert publisher.connected
    return stop, task


def point(profile, pid):
    return next(p for p in profile.points if p.id == pid)


async def test_bridge_status_discovery_and_states(mqtt_broker, demo_profile):
    pub = MqttPublisher(MqttConfig(host="127.0.0.1", port=mqtt_broker), [(DEVICE, demo_profile)])
    async with Collector(mqtt_broker) as col:
        stop, task = await start(pub)
        await col.wait_for("modbridge/bridge/status", "online")
        await col.wait_for("modbridge/bridge/write_lock", "OFF")
        disc = await col.wait_for("homeassistant/select/modbridge_wp/betriebsart/config")
        assert json.loads(disc)["options"][1] == "Automatik"

        pub.publish_point("wp", point(demo_profile, "vorlauf_temp"), 35.2)
        pub.publish_point("wp", point(demo_profile, "betriebsart"), 2)
        pub.publish_point(
            "wp",
            point(demo_profile, "stoerung_bits"),
            {
                "hd_stoerung": True,
                "nd_stoerung": False,
                "fuehler_stoerung": False,
                "durchfluss_ok": True,
            },
        )
        pub.publish_availability("wp", True)
        pub.publish_diag("wp", {"connected": True, "errors": 0, "latency_ms": 3.1})
        await col.wait_for("modbridge/wp/vorlauf_temp", "35.2")
        await col.wait_for("modbridge/wp/betriebsart", "Heizen")
        await col.wait_for("modbridge/wp/hd_stoerung", "ON")
        await col.wait_for("modbridge/wp/durchfluss_ok", "ON")
        await col.wait_for("modbridge/wp/availability", "online")
        diag = json.loads(await col.wait_for("modbridge/wp/diag"))
        assert diag["latency_ms"] == 3.1
        assert col.retained["modbridge/wp/vorlauf_temp"] is False  # live delivery

        stop.set()
        await asyncio.wait_for(task, 5)
        await col.wait_for("modbridge/bridge/status", "offline")


async def test_only_changes_are_published(mqtt_broker, demo_profile):
    pub = MqttPublisher(MqttConfig(host="127.0.0.1", port=mqtt_broker), [(DEVICE, demo_profile)])
    async with Collector(mqtt_broker) as col:
        stop, task = await start(pub)
        p = point(demo_profile, "aussen_temp")
        for _ in range(5):
            pub.publish_point("wp", p, 3.5)
            await asyncio.sleep(0.02)
        pub.publish_point("wp", p, 3.6)
        await col.wait_for("modbridge/wp/aussen_temp", "3.6")
        assert col.count["modbridge/wp/aussen_temp"] == 2
        stop.set()
        await asyncio.wait_for(task, 5)


async def test_periodic_refresh(mqtt_broker, demo_profile):
    pub = MqttPublisher(
        MqttConfig(host="127.0.0.1", port=mqtt_broker),
        [(DEVICE, demo_profile)],
        refresh_interval=0.2,
    )
    async with Collector(mqtt_broker) as col:
        stop, task = await start(pub)
        pub.publish_point("wp", point(demo_profile, "aussen_temp"), 3.5)
        await col.wait_for("modbridge/wp/aussen_temp", "3.5")
        await asyncio.sleep(0.7)
        assert col.count["modbridge/wp/aussen_temp"] >= 3
        stop.set()
        await asyncio.wait_for(task, 5)


async def test_values_are_retained_for_late_subscribers(mqtt_broker, demo_profile):
    pub = MqttPublisher(MqttConfig(host="127.0.0.1", port=mqtt_broker), [(DEVICE, demo_profile)])
    stop, task = await start(pub)
    pub.publish_point("wp", point(demo_profile, "aussen_temp"), 4.0)
    pub.publish_availability("wp", False)
    await asyncio.sleep(0.3)
    async with Collector(mqtt_broker) as col:
        assert await col.wait_for("modbridge/wp/aussen_temp") == "4.0"
        assert await col.wait_for("modbridge/wp/availability") == "offline"
        assert col.retained["modbridge/wp/aussen_temp"] is True
    stop.set()
    await asyncio.wait_for(task, 5)


async def test_ha_restart_resends_discovery(mqtt_broker, demo_profile):
    pub = MqttPublisher(MqttConfig(host="127.0.0.1", port=mqtt_broker), [(DEVICE, demo_profile)])
    async with Collector(mqtt_broker) as col:
        stop, task = await start(pub)
        topic = "homeassistant/sensor/modbridge_wp/vorlauf_temp/config"
        await col.wait_for(topic)
        before = col.count[topic]
        await col.client.publish("homeassistant/status", "online")
        for _ in range(100):
            if col.count[topic] > before:
                break
            await asyncio.sleep(0.02)
        assert col.count[topic] > before
        stop.set()
        await asyncio.wait_for(task, 5)


async def test_values_queued_while_broker_down(demo_profile):
    """Broker not reachable at start: values are kept and sent once it is up."""
    from tests.conftest import free_port

    port = free_port()
    pub = MqttPublisher(MqttConfig(host="127.0.0.1", port=port), [(DEVICE, demo_profile)])
    stop = asyncio.Event()
    task = asyncio.create_task(pub.run(stop))
    pub.publish_point("wp", point(demo_profile, "aussen_temp"), 5.5)
    await asyncio.sleep(0.3)
    assert not pub.connected

    from amqtt.broker import Broker

    broker = Broker(
        {
            "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}
            },
        }
    )
    await broker.start()
    try:
        async with Collector(port) as col:
            assert await col.wait_for("modbridge/wp/aussen_temp", timeout=8) == "5.5"
        stop.set()
        await asyncio.wait_for(task, 5)
    finally:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(broker.shutdown(), 10)


def test_remove_device_clears_discovery_and_states(demo_profile):
    """Deleting a device: empty retained payloads remove its HA entities and states."""
    other = DeviceConfig(id="wr", name="WR", profile="demo_heatpump", host="sim2")
    pub = MqttPublisher(MqttConfig(host="unused"), [(DEVICE, demo_profile), (other, demo_profile)])
    point = next(p for p in demo_profile.points if not p.is_todo and p.bits is None)
    pub.publish_point("wp", point, 1)
    pub.publish_point("wr", point, 1)
    pub.publish_availability("wp", True)
    pub.publish_diag("wp", {"polls": 1})
    pub._pending.clear()

    pub.remove_device("wp")

    assert [d.id for d, _ in pub.devices] == ["wr"]
    cleared = {t for t, m in pub._pending.items() if m.payload == "" and m.retain}
    assert cleared == set(pub._pending)  # nothing but deletions is queued
    assert f"modbridge/wp/{point.id}" in cleared and "modbridge/wp/availability" in cleared
    assert any(t.startswith("homeassistant/") and "/modbridge_wp/" in t for t in cleared)
    assert not any("modbridge_wr" in t or t.startswith("modbridge/wr/") for t in cleared)
    assert not any(t.startswith("modbridge/wp/") for t in pub._retained)
    assert f"modbridge/wr/{point.id}" in pub._retained

    pub._pending.clear()
    pub.remove_device("wp")  # unknown now: nothing happens
    assert not pub._pending


def test_set_device_updates_in_place_and_clears_what_is_gone(demo_profile):
    """Changed device/profile: entities stay, only removed points are deleted."""
    pub = MqttPublisher(MqttConfig(host="unused"), [])
    pub.set_device(DEVICE, demo_profile, announce=False)
    assert not [t for t in pub._pending if t.startswith("homeassistant/")]  # sent on connect
    for p in demo_profile.points:
        if not p.is_todo and p.bits is None:
            pub.publish_point("wp", p, 1)
    pub.publish_availability("wp", True)
    pub._pending.clear()

    gone = next(p for p in demo_profile.points if p.id == "aussen_temp")
    smaller = demo_profile.model_copy(
        update={"points": [p for p in demo_profile.points if p.id != "aussen_temp"]}
    )
    renamed = DEVICE.model_copy(update={"name": "Neue WP"})
    pub.set_device(renamed, smaller)

    assert pub.devices == [(renamed, smaller)]
    cleared = {t for t, m in pub._pending.items() if m.payload == ""}
    assert cleared == {
        "homeassistant/sensor/modbridge_wp/aussen_temp/config",
        f"modbridge/wp/{gone.id}",
    }
    announced = {t: m for t, m in pub._pending.items() if m.payload}
    assert all(t.startswith("homeassistant/") and m.retain for t, m in announced.items())
    some = json.loads(next(iter(announced.values())).payload)
    assert some["device"]["name"] == "Neue WP"
    assert "modbridge/wp/availability" in pub._retained  # state of the device is kept


def test_tls_context_only_when_configured():
    import ssl

    seen = []

    def factory(*args, **kwargs):
        seen.append(kwargs)

    for cfg in (
        MqttConfig(host="b"),
        MqttConfig(host="b", tls=True),
        MqttConfig(host="b", tls=True, tls_insecure=True),
    ):
        MqttPublisher(cfg, [], client_factory=factory)._make_client()
    assert "tls_context" not in seen[0]
    assert seen[1]["tls_context"].verify_mode == ssl.CERT_REQUIRED
    assert seen[2]["tls_context"].verify_mode == ssl.CERT_NONE


def test_serial_number_from_the_device_reaches_the_device_info(demo_profile):
    """A point with `device_info` puts its value into the device block of all entities."""
    pub = MqttPublisher(MqttConfig(host="unused"), [(DEVICE, demo_profile)])
    serial = point(demo_profile, "seriennummer")
    assert serial.device_info == "serial_number"
    pub._pending.clear()

    pub.publish_point("wp", serial, "  WP-4711 ")
    discovery = {t: json.loads(m.payload) for t, m in pub._pending.items() if "/config" in t}
    assert len(discovery) > 5
    assert all(p["device"]["serial_number"] == "WP-4711" for p in discovery.values())

    pub._pending.clear()
    pub.publish_point("wp", serial, "WP-4711")  # unchanged: discovery is not sent again
    assert not any("/config" in t for t in pub._pending)
    pub.publish_point("wp", serial, "")  # empty answer does not wipe the known value
    assert pub._device_info["wp"] == {"serial_number": "WP-4711"}

    pub.set_device(DEVICE, demo_profile)  # profile saved again: value is kept
    queued = [json.loads(m.payload) for t, m in pub._pending.items() if "/config" in t]
    assert queued and all(p["device"]["serial_number"] == "WP-4711" for p in queued)
    pub.remove_device("wp")
    assert "wp" not in pub._device_info


async def test_stale_online_of_the_previous_run_is_replaced(mqtt_broker, demo_profile):
    """After a restart the broker still holds "online" of the last run: the device must
    be offline before the bridge reports online, until its poller has read it."""
    async with aiomqtt.Client("127.0.0.1", mqtt_broker, identifier="old-run") as old:
        await old.publish("modbridge/wp/availability", "online", qos=1, retain=True)
    async with Collector(mqtt_broker) as col:
        await col.wait_for("modbridge/wp/availability", "online")
        pub = MqttPublisher(
            MqttConfig(host="127.0.0.1", port=mqtt_broker), [(DEVICE, demo_profile)]
        )
        stop, task = await start(pub)
        await col.wait_for("modbridge/bridge/status", "online")
        assert col.last["modbridge/wp/availability"] == "offline"
        pub.publish_availability("wp", True)
        await col.wait_for("modbridge/wp/availability", "online")
        stop.set()
        await asyncio.wait_for(task, 5)


def test_new_device_starts_offline_and_a_changed_one_keeps_its_state(demo_profile):
    pub = MqttPublisher(MqttConfig(host="127.0.0.1"), [])
    pub.set_device(DEVICE, demo_profile)
    assert pub._retained["modbridge/wp/availability"] == "offline"
    pub.publish_availability("wp", True)
    pub.set_device(DEVICE, demo_profile)
    assert pub._retained["modbridge/wp/availability"] == "online"
