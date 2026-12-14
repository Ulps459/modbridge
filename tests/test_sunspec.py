"""SunSpec: model definitions, detection, resolving, scale factors - against the simulator."""

import asyncio
import contextlib
import json

import pytest
from pymodbus.server import ModbusTcpServer

from modbridge.config import DeviceConfig, MqttConfig
from modbridge.modbus.client import DeviceClient
from modbridge.modbus.poller import DevicePoller
from modbridge.modbus.sunspec import (
    FoundModel,
    SunSpecError,
    SunSpecMap,
    check_profile,
    detect,
    field_def,
    field_unit,
    load_model,
    read_common,
    resolve_profile,
)
from modbridge.mqtt.discovery import device_discovery
from modbridge.mqtt.publisher import MqttPublisher, format_value
from modbridge.mqtt.topics import Topics
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.profiles.model import Point, Profile
from modbridge.simulator import SimulatedDevice, sunspec_profile
from tests.conftest import free_port

INTERVALS = {"fast": 1, "normal": 1, "slow": 1}


class Sink:
    def __init__(self):
        self.values = {}

    def publish_point(self, device_id, point, value):
        self.values[point.id] = value

    def publish_availability(self, *a):
        pass

    def publish_diag(self, *a):
        pass

    def publish_sunspec(self, device_id, absent):
        self.absent = list(absent)


@pytest.fixture
def kostal():
    return load_profile_file(BUNDLED_PROFILE_DIR / "kostal_plenticore.yaml")


@contextlib.asynccontextmanager
async def sunspec_sim(models=(1, 103, 203, 802), base_shift=None):
    profile, fixed = sunspec_profile(models, manufacturer="KOSTAL", model_name="PLENTICORE plus")
    device = SimulatedDevice(profile, seed=3, fixed=fixed)
    port = free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    await client.connect()
    try:
        yield device, client
    finally:
        await client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()


# --- model definitions ------------------------------------------------------------------


def test_load_model_103():
    m = load_model(103)
    assert m.id == 103 and m.length == 50
    assert m.fields["W"].offset == 14 and m.fields["W"].sf == "W_SF"
    assert m.fields["A"].offset == 2  # after ID and L


def test_load_model_1_strings():
    m = load_model(1)
    assert m.length == 66
    assert (m.fields["Mn"].offset, m.fields["Mn"].size) == (2, 16)


def test_unknown_model_and_field():
    assert load_model(9999) is None
    with pytest.raises(SunSpecError, match="nicht bekannt"):
        field_def(9999, "W")
    with pytest.raises(SunSpecError, match="gibt es"):
        field_def(103, "Quatsch")
    with pytest.raises(SunSpecError, match="kein Messwert"):
        field_def(103, "ID")


def test_all_vendored_models_load():
    from modbridge.modbus.sunspec import MODELS_DIR

    files = sorted(MODELS_DIR.glob("model_*.json"))
    assert len(files) >= 18
    for f in files:
        assert load_model(int(f.stem.split("_")[1])) is not None, f.name


def ss_point(**kw):
    base = {"id": "w", "name": "W", "register": "holding", "sunspec_model": 103, "field": "W"}
    return Point.model_validate({**base, **kw})


def test_check_profile(kostal):
    assert check_profile(kostal) == []
    bad = Profile.model_validate(
        {
            "id": "x",
            "manufacturer": "x",
            "model": "x",
            "defaults": {"word_order": "little"},
            "points": [
                {
                    "id": "a",
                    "name": "A",
                    "register": "holding",
                    "sunspec_model": 103,
                    "field": "Nope",
                },
                {
                    "id": "b",
                    "name": "B",
                    "register": "holding",
                    "sunspec_model": 103,
                    "field": "W",
                    "scale": 0.1,
                },
            ],
        }
    )
    problems = " | ".join(check_profile(bad))
    assert "word_order" in problems and "Nope" in problems and "scale" in problems


def test_sunspec_rw_rejected():
    prof = Profile.model_validate(
        {
            "id": "x",
            "manufacturer": "x",
            "model": "x",
            "points": [
                {
                    "id": "a",
                    "name": "A",
                    "register": "holding",
                    "sunspec_model": 103,
                    "field": "W",
                    "access": "rw",
                    "write": {"min": 0, "max": 1},
                }
            ],
        }
    )
    assert "nur lesbar" in check_profile(prof)[0]


def test_field_unit():
    assert field_unit(ss_point()) == "W"
    assert field_unit(ss_point(unit="kW")) == "kW"
    assert field_unit(ss_point(field="TmpCab")) == "°C"  # SunSpec "C"
    assert field_unit(ss_point(field="PF")) == "%"  # SunSpec "Pct"
    assert field_unit(ss_point(sunspec_model=802, field="SoC")) == "%"  # "%WHRtg"


# --- resolving ---------------------------------------------------------------------------


def test_resolve_profile(kostal):
    smap = SunSpecMap(40000, [FoundModel(1, 40002, 66), FoundModel(103, 40070, 50)])
    resolved, _, problems = resolve_profile(kostal, smap)
    points = {p.id: p for p in resolved.points}
    assert (
        points["ac_leistung"].address == 40070 + 14 and points["ac_leistung"].type.value == "int16"
    )
    assert points["hersteller"].type.value == "string" and points["hersteller"].length == 16
    assert points["energie_gesamt"].type.value == "uint32"  # acc32
    sf = points["_sf_103_w_sf_fast"]
    assert sf.address == 40070 + 15 and sf.poll == "fast"
    # models 203 and 802 are not on this device
    assert any("netz_leistung" in p and "203" in p for p in problems)
    assert any("batterie_soc" in p and "802" in p for p in problems)
    assert "netz_leistung" not in points
    assert resolved.defaults.address_base == 0


def test_resolution_scale_factors():
    smap = SunSpecMap(40000, [FoundModel(103, 40070, 50)])
    prof = Profile.model_validate(
        {
            "id": "x",
            "manufacturer": "x",
            "model": "x",
            "points": [
                ss_point(id="a", field="A", precision=2).model_dump(
                    by_alias=True, exclude_none=True
                )
            ],
        }
    )
    resolved, res, _ = resolve_profile(prof, smap)
    a = next(p for p in resolved.points if p.id == "a")
    sf_id = next(p.id for p in resolved.points if res.is_hidden(p.id))
    res.store_sf(sf_id, -2)
    assert res.apply(a, 1234) == 12.34
    res.store_sf(sf_id, 1)
    assert res.apply(a, 12) == 120
    assert res.apply(a, 0xFFFF) is None  # uint16 not implemented
    res.store_sf(sf_id, -0x8000)  # SF not implemented -> value unusable
    assert res.apply(a, 1234) is None


# --- against the SunSpec simulator --------------------------------------------------------


async def test_detect_and_common():
    async with sunspec_sim() as (_, client):
        smap = await detect(client)
        assert smap is not None and smap.base == 40000
        assert [m.id for m in smap.models] == [1, 103, 203, 802]
        assert smap.models[0].start == 40002 and smap.models[0].length == 66
        common = await read_common(client, smap)
        assert common["Mn"] == "KOSTAL" and common["Md"] == "PLENTICORE plus"
        assert common["SN"] == "SIM0001"


async def test_detect_non_sunspec_device(simulator):
    _, port = simulator  # demo heat pump: no SunSpec marker
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    await client.connect()
    try:
        assert await detect(client) is None
    finally:
        await client.close()


async def test_poller_reads_kostal_profile(kostal):
    async with sunspec_sim() as (sim, client):
        sink = Sink()
        poller = DevicePoller("wr", kostal, client, INTERVALS, sink)
        assert await poller.prepare_sunspec()
        for c in poller.plan:
            await poller.poll(c)
        v = sink.values
        assert v["hersteller"] == "KOSTAL" and v["seriennummer"] == "SIM0001"
        assert v["ac_leistung"] == sim.values["m103_w"]
        assert v["ac_strom"] == pytest.approx(sim.values["m103_a"])
        assert v["spannung_l1"] == pytest.approx(sim.values["m103_phvpha"])
        assert v["frequenz"] == pytest.approx(sim.values["m103_hz"])
        assert v["betriebszustand"] == 4  # MPPT
        assert v["netz_leistung"] == sim.values["m203_w"]
        assert v["batterie_soc"] == pytest.approx(sim.values["m802_soc"], abs=0.5)
        assert not any(k.startswith("_sf_") for k in v)  # hidden points are not published
        assert poller.diag.sunspec == "1, 103, 203, 802"
        # values from not implemented registers become None, never garbage
        assert all(x is None or isinstance(x, int | float | str) for x in v.values())


async def test_poller_reports_the_points_the_device_does_not_have(kostal):
    """No meter model (203) on the device: its three points are reported as absent."""
    async with sunspec_sim(models=(1, 103, 802)) as (_, client):
        sink = Sink()
        poller = DevicePoller("wr", kostal, client, INTERVALS, sink)
        assert await poller.prepare_sunspec()
        assert sink.absent == ["netz_leistung", "netz_bezug_gesamt", "netz_einspeisung_gesamt"]


async def test_poller_reports_nothing_absent_when_the_device_has_all_models(kostal):
    async with sunspec_sim() as (_, client):
        sink = Sink()
        poller = DevicePoller("wr", kostal, client, INTERVALS, sink)
        assert await poller.prepare_sunspec()
        assert sink.absent == []


def test_sunspec_points_get_their_entity_once_the_models_are_known(kostal):
    """No entity for a point the device does not have - and none of an older version stays."""
    dev = DeviceConfig(id="wr", name="Wechselrichter", profile="kostal_plenticore", host="x")
    pub = MqttPublisher(MqttConfig(host="unused"), [(dev, kostal)])

    def config_topics():
        return {t for t in pub._pending if t.endswith("/config")}

    pub._announce("wr")  # before the device was read: only the diagnostic entities
    assert config_topics() and not any("/ac_leistung/" in t for t in config_topics())

    pub._pending.clear()
    pub.publish_sunspec("wr", ["netz_leistung", "netz_bezug_gesamt"])
    sent = {t: m.payload for t, m in pub._pending.items() if t.endswith("/config")}
    assert sent["homeassistant/sensor/modbridge_wr/netz_leistung/config"] == ""  # removed
    assert sent["homeassistant/sensor/modbridge_wr/netz_bezug_gesamt/config"] == ""
    assert json.loads(sent["homeassistant/sensor/modbridge_wr/ac_leistung/config"])
    assert json.loads(sent["homeassistant/sensor/modbridge_wr/netz_einspeisung_gesamt/config"])

    pub.set_device(dev, kostal)  # settings saved: wait for the device again, delete nothing
    assert pub._unannounced["wr"] == {p.id for p in kostal.points}
    pub.remove_device("wr")
    assert "wr" not in pub._unannounced


def test_value_outside_the_options_is_unknown(kostal):
    """Battery status 0 is not in the SunSpec list: unknown instead of a rejected state."""
    status = next(p for p in kostal.points if p.id == "batterie_status")
    assert format_value(status, 4) == "Lädt"
    assert format_value(status, 0) == "None"


async def test_poller_run_loop_with_sunspec(kostal):
    async with sunspec_sim(models=(1, 103)) as (_, client):
        sink = Sink()
        poller = DevicePoller(
            "wr", kostal, client, {"fast": 0.05, "normal": 0.1, "slow": 0.2}, sink
        )
        stop = asyncio.Event()
        task = asyncio.create_task(poller.run(stop))
        for _ in range(100):
            if "ac_leistung" in sink.values and poller.online:
                break
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 5)
        assert poller.online and "ac_leistung" in sink.values
        assert "batterie_soc" not in sink.values  # model 802 missing -> skipped


async def test_poller_sunspec_missing_retries(simulator, kostal, monkeypatch):
    import modbridge.modbus.poller as poller_mod

    monkeypatch.setattr(poller_mod, "SUNSPEC_RETRY", 0.05)
    _, port = simulator  # not a SunSpec device
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    poller = DevicePoller("wr", kostal, client, INTERVALS, Sink())
    calls = 0
    original = poller.prepare_sunspec

    async def counting():
        nonlocal calls
        calls += 1
        return await original()

    poller.prepare_sunspec = counting
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.sleep(0.4)
    stop.set()
    await asyncio.wait_for(task, 5)
    assert calls >= 2  # retried
    assert poller.online is None and poller.diag.last_error == "kein SunSpec gefunden"


# --- discovery -------------------------------------------------------------------------


def test_discovery_includes_sunspec_points(kostal):
    dev = DeviceConfig(id="wr", name="Wechselrichter", profile="kostal_plenticore", host="x")
    configs = dict(device_discovery(Topics(), "homeassistant", dev, kostal))
    w = configs["homeassistant/sensor/modbridge_wr/ac_leistung/config"]
    assert w["unit_of_measurement"] == "W" and w["device_class"] == "power"
    soc = configs["homeassistant/sensor/modbridge_wr/batterie_soc/config"]
    assert soc["unit_of_measurement"] == "%"
    st = configs["homeassistant/sensor/modbridge_wr/betriebszustand/config"]
    assert st["device_class"] == "enum" and "Einspeisung (MPPT)" in st["options"]
    assert not any("_sf_" in t for t in configs)


# --- repeating groups (model 160: MPPT modules) -------------------------------------------


def test_model_160_has_a_repeating_group():
    m = load_model(160)
    assert m.length == 8 and m.group is not None
    assert (m.group.name, m.group.length) == ("module", 20)
    assert (m.group.fields["DCW"].offset, m.group.fields["DCW"].sf) == (11, "DCW_SF")
    assert m.blocks_in(88) == 4 and m.blocks_in(48) == 2 and m.blocks_in(8) == 0
    assert load_model(103).group is None


def mppt_profile(*points):
    return Profile.model_validate(
        {
            "id": "x",
            "manufacturer": "x",
            "model": "x",
            "points": [
                {"id": pid, "name": pid, "register": "holding", "sunspec_model": 160, **kw}
                for pid, kw in points
            ],
        }
    )


def test_check_profile_with_block_index():
    ok = mppt_profile(("p1", {"field": "DCW", "sunspec_index": 1}), ("n", {"field": "N"}))
    assert check_profile(ok) == []
    missing_index = " | ".join(check_profile(mppt_profile(("p", {"field": "DCW"}))))
    assert "sunspec_index" in missing_index
    wrong_field = " | ".join(check_profile(mppt_profile(("p", {"field": "N", "sunspec_index": 1}))))
    assert "Wiederholblock" in wrong_field
    no_group = Profile.model_validate(
        {
            "id": "x",
            "manufacturer": "x",
            "model": "x",
            "points": [
                {
                    "id": "w",
                    "name": "w",
                    "register": "holding",
                    "sunspec_model": 103,
                    "field": "W",
                    "sunspec_index": 1,
                }
            ],
        }
    )
    assert "keine Wiederholblöcke" in check_profile(no_group)[0]
    with pytest.raises(ValueError, match="sunspec_index"):
        Point.model_validate(
            {
                "id": "a",
                "name": "a",
                "register": "holding",
                "address": 1,
                "type": "uint16",
                "sunspec_index": 1,
            }
        )


def test_resolve_block_addresses():
    prof = mppt_profile(
        ("p1", {"field": "DCW", "sunspec_index": 1}),
        ("p2", {"field": "DCW", "sunspec_index": 2}),
        ("e2", {"field": "DCWH", "sunspec_index": 2}),
        ("p3", {"field": "DCW", "sunspec_index": 3}),
    )
    smap = SunSpecMap(40000, [FoundModel(160, 40262, 48)])  # two blocks on the device
    resolved, res, problems = resolve_profile(prof, smap)
    pts = {p.id: p for p in resolved.points}
    assert pts["p1"].address == 40262 + 10 + 11
    assert pts["p2"].address == 40262 + 10 + 20 + 11
    assert (pts["e2"].address, pts["e2"].type.value) == (40262 + 10 + 20 + 12, "uint32")
    assert "p3" not in pts and len(problems) == 1
    assert "Block 3" in problems[0] and "vorhanden: 2" in problems[0]
    sf = next(p for p in resolved.points if res.is_hidden(p.id) and "dcw_sf" in p.id)
    assert sf.address == 40262 + 4  # scale factors live in the fixed part


async def test_poller_reads_mppt_blocks():
    prof = mppt_profile(
        ("p1", {"field": "DCW", "sunspec_index": 1, "precision": 0}),
        ("u2", {"field": "DCV", "sunspec_index": 2, "precision": 1}),
        ("p4", {"field": "DCW", "sunspec_index": 4}),
        ("anzahl", {"field": "N"}),
    )
    profile, fixed = sunspec_profile((1, 103, 160), blocks=4)
    device = SimulatedDevice(profile, seed=3, fixed=fixed)
    port = free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    await client.connect()
    try:
        sink = Sink()
        poller = DevicePoller("wr", prof, client, INTERVALS, sink)
        assert await poller.prepare_sunspec()
        for c in poller.plan:
            await poller.poll(c)
        v = sink.values
        assert v["anzahl"] == 4
        assert v["p1"] == pytest.approx(device.values["m160_1_dcw"], abs=0.5)
        assert v["u2"] == pytest.approx(device.values["m160_2_dcv"], abs=0.05)
        assert v["p4"] == pytest.approx(device.values["m160_4_dcw"], abs=0.5)
    finally:
        await client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()
