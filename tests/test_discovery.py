"""Tests for HA discovery payloads and payload formatting."""

import pytest

from modbridge.config import DeviceConfig
from modbridge.mqtt.discovery import device_discovery
from modbridge.mqtt.publisher import format_value
from modbridge.mqtt.topics import Topics
from modbridge.profiles.model import Point

DEVICE = DeviceConfig(id="wp", name="Wärmepumpe", profile="demo_heatpump", host="sim")
T = Topics("modbridge")


@pytest.fixture
def configs(demo_profile):
    return dict(device_discovery(T, "homeassistant", DEVICE, demo_profile))


def cfg(configs, component, object_id):
    return configs[f"homeassistant/{component}/modbridge_wp/{object_id}/config"]


def test_topics_and_count(configs, demo_profile):
    bits = 4  # stoerung_bits expands to 4 binary_sensors
    expected = len(demo_profile.active_points) - 1 + bits + 3  # + 3 diagnostics
    assert len(configs) == expected
    assert all(t.startswith("homeassistant/") and t.endswith("/config") for t in configs)


def test_common_fields(configs):
    c = cfg(configs, "sensor", "vorlauf_temp")
    assert c["unique_id"] == "modbridge_wp_vorlauf_temp"
    assert c["state_topic"] == "modbridge/wp/vorlauf_temp"
    assert c["device"] == {
        "identifiers": ["modbridge_wp"],
        "name": "Wärmepumpe",
        "manufacturer": "modbridge (Demo)",
        "model": "Demo-Wärmepumpe (Simulator)",
        "via_device": "modbridge_bridge",
    }
    assert c["availability"] == [
        {"topic": "modbridge/bridge/status"},
        {"topic": "modbridge/wp/availability"},
    ]
    assert c["availability_mode"] == "all"
    assert c["origin"]["name"] == "modbridge"


def test_sensor(configs):
    c = cfg(configs, "sensor", "vorlauf_temp")
    assert c["unit_of_measurement"] == "°C"
    assert c["device_class"] == "temperature"
    assert c["state_class"] == "measurement"
    assert c["suggested_display_precision"] == 1
    assert "command_topic" not in c


def test_enum_sensor(configs):
    c = cfg(configs, "sensor", "betriebszustand")
    assert c["device_class"] == "enum"
    assert c["options"] == ["Standby", "Heizen", "Warmwasser", "Abtauen", "Störung"]
    assert "unit_of_measurement" not in c and "state_class" not in c


def test_select(configs):
    c = cfg(configs, "select", "betriebsart")
    assert c["options"] == ["Aus", "Automatik", "Heizen", "Nur Warmwasser"]
    assert c["command_topic"] == "modbridge/wp/betriebsart/set"


def test_number(configs):
    c = cfg(configs, "number", "heiz_sollwert")
    assert (c["min"], c["max"], c["step"]) == (20, 55, 0.1)
    assert c["mode"] == "box"
    assert c["unit_of_measurement"] == "°C"
    assert c["command_topic"] == "modbridge/wp/heiz_sollwert/set"


def test_switches(configs):
    coil = cfg(configs, "switch", "ww_boost")
    reg = cfg(configs, "switch", "evu_sperre")
    for c in (coil, reg):
        assert c["payload_on"] == "ON" and c["state_off"] == "OFF"
        assert c["command_topic"].endswith("/set")


def test_binary_sensor(configs):
    c = cfg(configs, "binary_sensor", "verdichter_laeuft")
    assert c["device_class"] == "running"
    assert c["payload_on"] == "ON"


def test_bitfield_bits(configs):
    c = cfg(configs, "binary_sensor", "hd_stoerung")
    assert c["state_topic"] == "modbridge/wp/hd_stoerung"
    assert c["device_class"] == "problem"
    assert "homeassistant/sensor/modbridge_wp/stoerung_bits/config" not in configs


def test_string_sensor(configs):
    c = cfg(configs, "sensor", "seriennummer")
    assert "unit_of_measurement" not in c


def test_diagnostics(configs):
    conn = cfg(configs, "binary_sensor", "diag_connected")
    assert conn["entity_category"] == "diagnostic"
    assert conn["device_class"] == "connectivity"
    assert conn["state_topic"] == "modbridge/wp/diag"
    assert conn["availability"] == [{"topic": "modbridge/bridge/status"}]
    assert "value_json.connected" in conn["value_template"]
    lat = cfg(configs, "sensor", "diag_latency")
    assert lat["unit_of_measurement"] == "ms"
    assert cfg(configs, "sensor", "diag_errors")["state_class"] == "total_increasing"


def test_todo_point_not_discovered(configs):
    assert not any("verdichter_drehzahl" in t for t in configs)


def test_unique_ids_unique(configs):
    ids = [c["unique_id"] for c in configs.values()]
    assert len(ids) == len(set(ids))


def p(**kw):
    base = {"id": "x", "name": "X", "register": "holding", "address": 0, "type": "uint16"}
    return Point.model_validate({**base, **kw})


@pytest.mark.parametrize(
    ("point", "value", "payload"),
    [
        (p(), 42, "42"),
        (p(type="bool"), True, "ON"),
        (p(type="bool"), False, "OFF"),
        (p(scale=0.1, precision=1), 21.0, "21.0"),
        (p(scale=0.1), 21.5, "21.5"),
        (p(type="float32", precision=2), 4.3184, "4.32"),
        (p(options={0: "Aus", 1: "An"}), 1, "An"),
        (p(options={0: "Aus"}), 7, "None"),  # no label: unknown, HA rejects other states
        (p(type="string", length=2), "AB", "AB"),
        (p(type="float32"), None, "None"),
    ],
)
def test_format_value(point, value, payload):
    assert format_value(point, value) == payload


def test_device_is_linked_to_the_gateway(configs):
    for payload in configs.values():
        assert payload["device"]["via_device"] == "modbridge_bridge"


def test_entity_category_and_default_off(demo_profile):
    points = [
        p.model_copy(update={"entity_category": "diagnostic", "enabled_by_default": False})
        if p.id in ("vorlauf_temp", "stoerung_bits")
        else p
        for p in demo_profile.points
    ]
    configs = dict(
        device_discovery(
            T, "homeassistant", DEVICE, demo_profile.model_copy(update={"points": points})
        )
    )
    temp = cfg(configs, "sensor", "vorlauf_temp")
    assert temp["entity_category"] == "diagnostic" and temp["enabled_by_default"] is False
    bit = cfg(configs, "binary_sensor", "hd_stoerung")  # bits follow their point
    assert bit["entity_category"] == "diagnostic" and bit["enabled_by_default"] is False
    other = cfg(configs, "sensor", "ruecklauf_temp")
    assert "entity_category" not in other and "enabled_by_default" not in other


def test_bundled_serial_number_is_diagnostic(configs):
    assert cfg(configs, "sensor", "seriennummer")["entity_category"] == "diagnostic"


def test_device_info_in_every_entity(demo_profile):
    info = {"serial_number": "WP-123", "sw_version": "1.2"}
    configs = dict(device_discovery(T, "homeassistant", DEVICE, demo_profile, info))
    for payload in configs.values():
        assert payload["device"]["serial_number"] == "WP-123"
        assert payload["device"]["sw_version"] == "1.2"


def test_english_entity_names(demo_profile):
    from modbridge.mqtt.discovery import bridge_discovery

    points = [
        p.model_copy(update={"name_en": "Flow temperature"}) if p.id == "vorlauf_temp" else p
        for p in demo_profile.points
    ]
    profile = demo_profile.model_copy(update={"points": points})
    german = dict(device_discovery(T, "homeassistant", DEVICE, profile))
    english = dict(device_discovery(T, "homeassistant", DEVICE, profile, None, "en"))

    assert cfg(german, "sensor", "vorlauf_temp")["name"] == "Vorlauftemperatur"
    assert cfg(english, "sensor", "vorlauf_temp")["name"] == "Flow temperature"
    assert cfg(english, "binary_sensor", "diag_connected")["name"] == "Connection"
    assert cfg(english, "sensor", "diag_errors")["name"] == "Error count"
    # only names change: same topics, same unique ids -> entities are kept in Home Assistant
    assert set(german) == set(english)
    assert all(german[t]["unique_id"] == english[t]["unique_id"] for t in german)

    names = {p["unique_id"]: p["name"] for _, p in bridge_discovery(T, "homeassistant", "en")}
    assert names["modbridge_bridge_write_lock"] == "Write lock"


def test_english_falls_back_to_german_without_translation(demo_profile):
    points = [p.model_copy(update={"name_en": None}) for p in demo_profile.points]
    profile = demo_profile.model_copy(update={"points": points})
    english = dict(device_discovery(T, "homeassistant", DEVICE, profile, None, "en"))
    assert cfg(english, "sensor", "ruecklauf_temp")["name"] == "Rücklauftemperatur"


def _single(point):
    """Discovery payload of one point in an otherwise empty profile."""
    from modbridge.profiles.model import Profile

    profile = Profile.model_validate(
        {"id": "t", "manufacturer": "T", "model": "T", "points": [point.model_dump(mode="json")]}
    )
    found = [
        (topic.split("/")[1], payload)
        for topic, payload in device_discovery(T, "homeassistant", DEVICE, profile)
        if f"/{point.id}/config" in topic
    ]
    assert len(found) == 1
    return found[0]


def test_unusable_device_class_is_left_out():
    """Home Assistant rejects the whole entity if the device class does not fit."""
    from modbridge.mqtt.discovery import device_class_problem

    coil = {"register": "coil", "type": "bool", "access": "rw"}
    component, payload = _single(p(**coil, device_class="bool"))
    assert component == "switch" and "device_class" not in payload
    assert "Datentyp" in device_class_problem(p(**coil, device_class="bool"))

    _, payload = _single(p(**coil, device_class="temperature"))
    assert "device_class" not in payload
    assert "outlet" in device_class_problem(p(**coil, device_class="temperature"))

    _, payload = _single(p(**coil, device_class="outlet"))
    assert payload["device_class"] == "outlet"

    component, payload = _single(p(device_class="temperature", unit="°C"))
    assert component == "sensor" and payload["device_class"] == "temperature"
    assert device_class_problem(p(device_class="temperature")) is None
    assert device_class_problem(p()) is None

    _, payload = _single(p(device_class="uint16"))  # data type typed into the wrong field
    assert "device_class" not in payload

    select = p(
        access="rw", options={0: "Aus", 1: "An"}, write={"allowed": [0, 1]}, device_class="enum"
    )
    component, payload = _single(select)
    assert component == "select" and "device_class" not in payload
    assert "Auswahl" in device_class_problem(select)


def test_point_warnings():
    """What Home Assistant would reject shows up as a hint in the web UI."""
    from modbridge.mqtt.discovery import point_warnings

    assert point_warnings(p(device_class="temperature", unit="°C"), 21) == []
    assert point_warnings(p()) == []
    assert "braucht eine Einheit" in point_warnings(p(device_class="temperature"))[0]
    assert "kennt Home Assistant" in point_warnings(p(device_class="temprature", unit="°C"))[0]
    assert point_warnings(p(device_class="power_factor")) == []  # needs no unit
    coil = {"register": "coil", "type": "bool"}
    assert "wird nicht gesendet" in point_warnings(p(**coil, access="rw", device_class="bool"))[0]
    assert "Meldern" in point_warnings(p(**coil, device_class="temperature"))[0]
    assert point_warnings(p(**coil, device_class="problem")) == []

    enum = p(options={1: "Leer", 2: "Voll"})
    assert point_warnings(enum, 1) == []
    assert "Wert 0 fehlt" in point_warnings(enum, 0)[0]
    assert point_warnings(enum, None) == []

    bits = p(type="bitfield", bits={0: {"id": "b0", "name": "Störung", "device_class": "alarm"}})
    assert "Bit „Störung“" in point_warnings(bits)[0]
    text = p(type="string", length=2, state_class="measurement")
    assert "Zustandsklasse" in point_warnings(text)[0]
    assert point_warnings(p(address="TODO", device_class="bool")) == []
