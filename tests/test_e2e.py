"""End-to-end: simulator -> modbridge (pollers + publisher) -> MQTT broker.

Everything runs on 127.0.0.1; no real devices are involved.
"""

import asyncio
import json

from modbridge.config import parse_config
from modbridge.main import active_devices, run_gateway
from modbridge.modbus.codec import decode_point
from modbridge.mqtt.publisher import format_value
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles
from modbridge.profiles.model import DataType
from tests.test_publisher import Collector


def make_config(sim_port, mqtt_port):
    return parse_config(
        {
            "mqtt": {"host": "127.0.0.1", "port": mqtt_port},
            "poll_classes": {"fast": "100ms", "normal": "200ms", "slow": "300ms"},
            "devices": [
                {
                    "id": "demo_wp",
                    "name": "Demo-WP",
                    "profile": "demo_heatpump",
                    "host": "127.0.0.1",
                    "port": sim_port,
                    "timeout": "500ms",
                    "request_gap": "5ms",
                }
            ],
        },
        {},
    )


async def test_simulator_to_mqtt(simulator, mqtt_broker):
    sim, sim_port = simulator
    cfg = make_config(sim_port, mqtt_broker)
    devices = active_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))
    profile = devices[0][1]

    async with Collector(mqtt_broker) as col:
        stop = asyncio.Event()
        gateway = asyncio.create_task(run_gateway(cfg, devices, stop))

        await col.wait_for("modbridge/bridge/status", "online")
        await col.wait_for("modbridge/demo_wp/availability", "online")

        # Discovery for every active point (bits expanded) + 3 diagnostics
        n_points = len(profile.active_points) - 1 + 4
        for _ in range(250):
            disc = [t for t in col.last if t.startswith("homeassistant/") and "demo_wp" in t]
            if len(disc) == n_points + 3:
                break
            await asyncio.sleep(0.02)
        assert len(disc) == n_points + 3
        number = json.loads(col.last["homeassistant/number/modbridge_demo_wp/heiz_sollwert/config"])
        assert number["command_topic"] == "modbridge/demo_wp/heiz_sollwert/set"

        # Freeze the simulation, then every state must match what the simulator holds
        sim.tick = lambda: None
        await asyncio.sleep(0.5)
        for p in profile.active_points:
            expected = decode_point(p, profile.defaults, sim.encode(p))
            if p.type is DataType.BITFIELD:
                for bit in p.bits.values():
                    want = "ON" if expected[bit.id] else "OFF"
                    await col.wait_for(f"modbridge/demo_wp/{bit.id}", want)
            else:
                await col.wait_for(f"modbridge/demo_wp/{p.id}", format_value(p, expected))
        assert col.last["modbridge/demo_wp/betriebsart"] == "Aus"
        assert col.last["modbridge/demo_wp/heiz_sollwert"] == "37.5"

        # A value change in the device shows up on MQTT
        sim.values["aussen_temp"] = -7.3
        await col.wait_for("modbridge/demo_wp/aussen_temp", "-7.3")

        diag = json.loads(await col.wait_for("modbridge/demo_wp/diag"))
        assert diag["connected"] is True and diag["polls"] > 0

        # Not a single /set message was sent by modbridge
        assert not any(t.endswith("/set") for t in col.last)

        stop.set()
        await asyncio.wait_for(gateway, 15)
        await col.wait_for("modbridge/bridge/status", "offline")


async def test_device_offline_is_reported(mqtt_broker, demo_profile):
    from pymodbus.server import ModbusTcpServer

    from modbridge.simulator import SimulatedDevice
    from tests.conftest import free_port

    sim_port = free_port()
    server = ModbusTcpServer(
        SimulatedDevice(demo_profile, seed=1).build_simdevice(), address=("127.0.0.1", sim_port)
    )
    await server.serve_forever(background=True)
    cfg = make_config(sim_port, mqtt_broker)
    devices = active_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))

    async with Collector(mqtt_broker) as col:
        stop = asyncio.Event()
        gateway = asyncio.create_task(run_gateway(cfg, devices, stop))
        await col.wait_for("modbridge/demo_wp/availability", "online")
        await server.shutdown()
        await col.wait_for("modbridge/demo_wp/availability", "offline", timeout=20)
        # the diag message follows the availability message: wait for the new one,
        # the last one seen may still be from before the device went away
        diag: dict = {}
        for _ in range(250):
            diag = json.loads(await col.wait_for("modbridge/demo_wp/diag"))
            if diag["connected"] is False:
                break
            await asyncio.sleep(0.02)
        assert diag["connected"] is False and diag["errors"] >= 3
        stop.set()
        await asyncio.wait_for(gateway, 15)


async def test_remove_device_at_runtime(simulator, mqtt_broker, tmp_path):
    """Deleting a device in the web UI stops polling and removes its MQTT entries."""
    import aiomqtt
    import httpx
    import yaml

    from modbridge.main import WebSettings
    from tests.conftest import free_port

    _, sim_port = simulator
    cfg = make_config(sim_port, mqtt_broker)
    raw = {
        "mqtt": {"host": "127.0.0.1", "port": mqtt_broker},
        "devices": [
            {
                "id": "demo_wp",
                "name": "Demo-WP",
                "profile": "demo_heatpump",
                "host": "127.0.0.1",
                "port": sim_port,
            }
        ],
    }
    (tmp_path / "devices.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    devices = active_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))
    web_port = free_port()
    base = f"http://127.0.0.1:{web_port}"
    disc = "homeassistant/sensor/modbridge_demo_wp/aussen_temp/config"

    async with Collector(mqtt_broker) as col, httpx.AsyncClient(base_url=base) as web:
        stop = asyncio.Event()
        gateway = asyncio.create_task(
            run_gateway(
                cfg,
                devices,
                stop,
                state_dir=tmp_path,
                web=WebSettings("127.0.0.1", web_port, None),
            )
        )
        await col.wait_for("modbridge/demo_wp/availability", "online")
        await col.wait_for("modbridge/demo_wp/aussen_temp")
        assert json.loads(await col.wait_for(disc))["name"]

        r = await web.post("/api/devices/remove", json={"id": "demo_wp"})
        assert r.json() == {"ok": True, "was_active": True}

        # empty retained payloads delete the entities in HA and the states on the broker
        await col.wait_for(disc, "")
        await col.wait_for("modbridge/demo_wp/availability", "")
        await col.wait_for("modbridge/demo_wp/aussen_temp", "")
        status = (await web.get("/api/status")).json()
        assert status["devices"] == [] and status["inactive_devices"] == []
        assert (
            yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))["devices"] == []
        )

        # polling has stopped: nothing new arrives for the device
        await asyncio.sleep(0.3)
        seen = dict(col.count)
        await asyncio.sleep(0.6)
        assert {t: n for t, n in col.count.items() if "demo_wp" in t} == {
            t: n for t, n in seen.items() if "demo_wp" in t
        }

        # a client connecting later (e.g. HA after a restart) gets nothing retained
        async with aiomqtt.Client("127.0.0.1", mqtt_broker, identifier="fresh") as fc:
            await fc.subscribe("#")
            got = []

            async def collect():
                async for m in fc.messages:
                    got.append(str(m.topic))

            task = asyncio.create_task(collect())
            await asyncio.sleep(0.5)
            task.cancel()
        assert "modbridge/bridge/status" in got
        assert not [t for t in got if "demo_wp" in t]

        stop.set()
        await asyncio.wait_for(gateway, 15)


async def test_add_edit_and_reload_at_runtime(simulator, mqtt_broker, tmp_path):
    """Web UI: a new device is polled at once; changes update HA entities in place."""
    import httpx
    import yaml

    from modbridge.main import WebSettings
    from tests.conftest import free_port

    _, sim_port = simulator
    raw = {
        "mqtt": {"host": "127.0.0.1", "port": mqtt_broker},
        "poll_classes": {"fast": "100ms", "normal": "200ms", "slow": "300ms"},
        "devices": [],
    }
    (tmp_path / "devices.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    cfg = parse_config(raw, {})
    web_port = free_port()
    base = f"http://127.0.0.1:{web_port}"
    disc = "homeassistant/sensor/modbridge_wp/aussen_temp/config"

    async with Collector(mqtt_broker) as col, httpx.AsyncClient(base_url=base) as web:
        stop = asyncio.Event()
        gateway = asyncio.create_task(
            run_gateway(
                cfg, [], stop, state_dir=tmp_path, web=WebSettings("127.0.0.1", web_port, None)
            )
        )
        await col.wait_for("modbridge/bridge/status", "online")

        # add: polled without a restart, never write-enabled
        device = {
            "id": "wp",
            "name": "Demo-WP",
            "profile": "demo_heatpump",
            "host": "127.0.0.1",
            "port": sim_port,
        }
        r = await web.post("/api/devices/add", json=device)
        assert r.json() == {"ok": True, "restart_needed": False, "problem": None}
        await col.wait_for("modbridge/wp/availability", "online")
        await col.wait_for("modbridge/wp/aussen_temp")
        assert json.loads(await col.wait_for(disc))["device"]["name"] == "Demo-WP"
        [dev] = (await web.get("/api/status")).json()["devices"]
        assert dev["online"] is True and dev["write_enabled"] is False

        # rename the device: same entity, new device name; polling goes on
        r = await web.post("/api/devices/update", json={"id": "wp", "name": "Wärmepumpe"})
        assert r.json()["problem"] is None
        for _ in range(250):
            if json.loads(col.last[disc])["device"]["name"] == "Wärmepumpe":
                break
            await asyncio.sleep(0.02)
        assert json.loads(col.last[disc])["device"]["name"] == "Wärmepumpe"
        assert col.last["modbridge/wp/availability"] == "online"  # never went away

        # change a point: the entity is updated; delete a point: the entity disappears
        url = "/api/profiles/demo_heatpump/points"
        r = await web.post(url, json={"point_id": "aussen_temp", "point": {"name": "Draußen"}})
        assert r.json()["problems"] == {} and r.json()["copied_from_bundled"] is True
        for _ in range(250):
            if json.loads(col.last[disc] or "{}").get("name") == "Draußen":
                break
            await asyncio.sleep(0.02)
        assert json.loads(col.last[disc])["name"] == "Draußen"
        r = await web.post(url, json={"point_id": "aussen_temp", "point": None})
        assert r.status_code == 200
        await col.wait_for(disc, "")
        await col.wait_for("modbridge/wp/aussen_temp", "")
        ids = [p["id"] for p in (await web.get("/api/devices/wp")).json()["points"]]
        assert "aussen_temp" not in ids and "vorlauf_temp" in ids

        # switched off: the device is stopped and reported offline, entities stay
        seen = col.count.get("modbridge/wp/vorlauf_temp", 0)
        r = await web.post("/api/devices/update", json={"id": "wp", "enabled": False})
        assert r.json()["problem"] is None
        await col.wait_for("modbridge/wp/availability", "offline")
        status = (await web.get("/api/status")).json()
        assert status["devices"] == [] and status["inactive_devices"][0]["enabled"] is False
        assert col.last["homeassistant/sensor/modbridge_wp/vorlauf_temp/config"]
        assert col.count.get("modbridge/wp/vorlauf_temp", 0) >= seen

        # switch it on again
        await web.post("/api/devices/update", json={"id": "wp", "enabled": True})
        await col.wait_for("modbridge/wp/availability", "online")

        stop.set()
        await asyncio.wait_for(gateway, 15)


async def test_modbus_proxy_serves_polled_registers_read_only(simulator, mqtt_broker):
    """Another Modbus client reads through modbridge; the device is never written."""
    from pymodbus.client import AsyncModbusTcpClient

    from tests.conftest import free_port

    sim, sim_port = simulator
    proxy_port = free_port()
    raw = make_config(sim_port, mqtt_broker).model_dump()
    raw["devices"][0]["proxy_port"] = proxy_port
    cfg = parse_config(raw, {})
    devices = active_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))
    profile = devices[0][1]
    base = profile.defaults.address_base
    unit = profile.defaults.unit_id
    setpoint = next(p for p in profile.points if p.id == "heiz_sollwert")
    address = setpoint.protocol_address(base)

    async with Collector(mqtt_broker) as col:
        stop = asyncio.Event()
        gateway = asyncio.create_task(run_gateway(cfg, devices, stop))
        await col.wait_for("modbridge/demo_wp/availability", "online")
        sim.tick = lambda: None
        await asyncio.sleep(0.6)  # every poll class has run since the freeze

        client = AsyncModbusTcpClient("127.0.0.1", port=proxy_port, timeout=2)
        assert await client.connect()
        try:
            # every polled holding/input point reads the same as in the device
            for p in profile.active_points:
                if p.register_type.is_bit:
                    continue
                read = (
                    client.read_holding_registers
                    if p.register_type.value == "holding"
                    else client.read_input_registers
                )
                rr = await read(p.protocol_address(base), count=p.register_count, device_id=unit)
                assert not rr.isError(), p.id
                assert rr.registers == sim.encode(p), p.id

            # writing through the proxy is refused, the device keeps its value
            before = sim.encode(setpoint)
            rr = await client.write_register(address, 999, device_id=unit)
            assert rr.isError() and rr.exception_code == 1
            rr = await client.write_registers(address, [999], device_id=unit)
            assert rr.isError() and rr.exception_code == 1
            assert sim.encode(setpoint) == before

            # a register modbridge does not poll is not passed through
            rr = await client.read_holding_registers(60000, count=1, device_id=unit)
            assert rr.isError() and rr.exception_code == 2
        finally:
            client.close()

        stop.set()
        await asyncio.wait_for(gateway, 15)
