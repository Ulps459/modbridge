"""Build Home Assistant MQTT discovery payloads.

Topic: <discovery_prefix>/<component>/modbridge_<device>/<point>/config
Every device becomes one HA device (manufacturer/model from the profile).
Bits of a bitfield become separate binary_sensors. Per device there are also
diagnostic entities (connection, error counter, latency) fed from the diag topic.
Writable points get a command_topic (writes are handled by the write guard).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from modbridge import __version__
from modbridge.config import DeviceConfig
from modbridge.modbus.sunspec import field_unit
from modbridge.mqtt.topics import Topics
from modbridge.profiles.model import DataType, Point, Profile

ON, OFF = "ON", "OFF"
ORIGIN = {"name": "modbridge", "sw": __version__}
BRIDGE_IDENTIFIER = "modbridge_bridge"
DeviceInfo = Mapping[str, str]  # sw_version / hw_version / serial_number read from the device

# names of the entities modbridge adds itself, per language
TEXTS = {
    "de": {
        "connected": "Verbindung",
        "errors": "Fehlerzähler",
        "latency": "Latenz",
        "write_lock": "Schreibschutz",
        "dry_run": "Dry-Run (Testmodus)",
    },
    "en": {
        "connected": "Connection",
        "errors": "Error count",
        "latency": "Latency",
        "write_lock": "Write lock",
        "dry_run": "Dry run (test mode)",
    },
}


def discovery_topic(prefix: str, component: str, device_id: str, object_id: str) -> str:
    return f"{prefix}/{component}/modbridge_{device_id}/{object_id}/config"


def _device_block(
    device: DeviceConfig, profile: Profile, info: DeviceInfo | None = None
) -> dict[str, Any]:
    return {
        "identifiers": [f"modbridge_{device.id}"],
        "name": device.name,
        "manufacturer": profile.manufacturer,
        "model": profile.model,
        "via_device": BRIDGE_IDENTIFIER,  # Home Assistant: "verbunden über modbridge"
        **(info or {}),
    }


def _availability(topics: Topics, device_id: str | None) -> dict[str, Any]:
    entries = [{"topic": topics.bridge_status}]
    if device_id is not None:
        entries.append({"topic": topics.availability(device_id)})
    return {"availability": entries, "availability_mode": "all"}


def _step(point: Point) -> float:
    if point.type is not None and point.type.is_float:
        return float(10 ** -(point.precision if point.precision is not None else 2))
    return point.scale


def _option_labels(point: Point) -> list[str]:
    assert point.options is not None
    keys = list(point.options)
    if point.write is not None and point.write.allowed is not None:
        keys = [k for k in keys if k in point.write.allowed]
    return [point.options[k] for k in keys]


def point_configs(
    topics: Topics,
    device: DeviceConfig,
    profile: Profile,
    point: Point,
    info: DeviceInfo | None = None,
    language: str = "de",
) -> list[tuple[str, str, dict[str, Any]]]:
    """(component, object_id, payload) for one point; several for bitfields."""
    dev = device.id
    common: dict[str, Any] = {
        "device": _device_block(device, profile, info),
        "origin": ORIGIN,
        **_availability(topics, dev),
    }
    if point.entity_category:
        common["entity_category"] = point.entity_category
    if not point.enabled_by_default:
        common["enabled_by_default"] = False
    component = point.effective_ha_component()

    if component is None:  # bitfield: one binary_sensor per bit
        assert point.bits is not None
        result = []
        for bit in point.bits.values():
            bit_payload = {
                "name": bit.label(language),
                "unique_id": f"modbridge_{dev}_{bit.id}",
                "state_topic": topics.state(dev, bit.id),
                "payload_on": ON,
                "payload_off": OFF,
                **common,
            }
            if bit.device_class:
                bit_payload["device_class"] = bit.device_class
            result.append(("binary_sensor", bit.id, bit_payload))
        return result

    payload: dict[str, Any] = {
        "name": point.label(language),
        "unique_id": f"modbridge_{dev}_{point.id}",
        "state_topic": topics.state(dev, point.id),
        **common,
    }
    device_class = usable_device_class(point, component)
    if device_class and not (component == "sensor" and point.options):
        payload["device_class"] = device_class
    if component in ("number", "select", "switch", "text"):
        payload["command_topic"] = topics.command(dev, point.id)
    if not point.is_readable:
        # write-only register: no state exists, Home Assistant shows the value it last sent
        del payload["state_topic"]

    if component == "sensor":
        if point.options:
            payload["device_class"] = "enum"
            payload["options"] = _option_labels(point)
        else:
            unit = field_unit(point)  # SunSpec: unit from the model definition
            if unit:
                payload["unit_of_measurement"] = unit
            if point.state_class:
                payload["state_class"] = point.state_class
            if point.precision is not None:
                payload["suggested_display_precision"] = point.precision
    elif component == "binary_sensor":
        payload.update(payload_on=ON, payload_off=OFF)
    elif component == "switch":
        payload.update(payload_on=ON, payload_off=OFF)
        if point.is_readable:
            payload.update(state_on=ON, state_off=OFF)
    elif component == "select":
        payload["options"] = _option_labels(point)
    elif component == "number":
        w = point.write
        if w is not None and w.allowed is not None:
            payload.update(min=min(w.allowed), max=max(w.allowed))
        elif w is not None and w.min is not None:
            payload.update(min=w.min, max=w.max)
        payload.update(step=_step(point), mode="box")
        if point.unit:
            payload["unit_of_measurement"] = point.unit
    elif component == "text":
        assert point.length is not None
        payload.update(min=0, max=point.length * 2)
    return [(component, point.id, payload)]


# Home Assistant rejects the whole discovery message (the entity never appears) if the
# device class does not fit the component. Switches know only these two; selects and
# texts have none.
SWITCH_DEVICE_CLASSES = ("outlet", "switch")
_DATA_TYPE_NAMES = frozenset(t.value for t in DataType)


def device_class_problem(point: Point, component: str | None = None) -> str | None:
    """Why Home Assistant would reject this point's device class (German), else None."""
    value = point.device_class
    if not value:
        return None
    component = component or point.effective_ha_component()
    if value in _DATA_TYPE_NAMES:
        return f"„{value}“ ist ein Datentyp, keine Geräteklasse – Feld leer lassen"
    if component == "switch" and value not in SWITCH_DEVICE_CLASSES:
        allowed = ", ".join(SWITCH_DEVICE_CLASSES)
        return f"Schalter kennen nur die Geräteklassen {allowed} – oder das Feld leer lassen"
    if component in ("select", "text"):
        return "Auswahl- und Textfelder haben keine Geräteklasse – Feld leer lassen"
    return None


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Device classes Home Assistant knows (2026). A class missing here only leads to a hint
# in the web UI - newer Home Assistant versions may know more.
SENSOR_DEVICE_CLASSES = _names(
    "absolute_humidity apparent_power aqi area atmospheric_pressure battery "
    "blood_glucose_concentration carbon_dioxide carbon_monoxide conductivity current "
    "data_rate data_size date distance duration energy energy_distance energy_storage enum "
    "frequency gas humidity illuminance irradiance moisture monetary nitrogen_dioxide "
    "nitrogen_monoxide nitrous_oxide ozone ph pm1 pm10 pm25 pm4 power power_factor "
    "precipitation precipitation_intensity pressure reactive_energy reactive_power "
    "signal_strength sound_pressure speed sulphur_dioxide temperature temperature_delta "
    "timestamp volatile_organic_compounds volatile_organic_compounds_parts voltage volume "
    "volume_flow_rate volume_storage water weight wind_direction wind_speed"
)
BINARY_SENSOR_DEVICE_CLASSES = _names(
    "battery battery_charging carbon_monoxide cold connectivity door garage_door gas heat "
    "light lock moisture motion moving occupancy opening plug power presence problem running "
    "safety smoke sound tamper update vibration window"
)
# sensor classes that need no unit
_UNITLESS = frozenset({"aqi", "date", "enum", "ph", "power_factor", "timestamp", "monetary"})


def _class_hint(value: str | None, component: str | None) -> str | None:
    if not value:
        return None
    if component == "binary_sensor" and value not in BINARY_SENSOR_DEVICE_CLASSES:
        return f"Geräteklasse „{value}“ kennt Home Assistant bei Meldern (Ein/Aus) nicht"
    if component in ("sensor", "number") and value not in SENSOR_DEVICE_CLASSES:
        return f"Geräteklasse „{value}“ kennt Home Assistant bei Zahlenwerten nicht"
    return None


def point_warnings(point: Point, value: Any = None) -> list[str]:
    """Reasons (German) why Home Assistant may reject this point or its current value.

    modbridge never sees such a rejection - it only shows up in the Home Assistant log.
    """
    if point.is_todo:
        return []
    component = point.effective_ha_component()
    found: list[str] = []
    if problem := device_class_problem(point, component):
        found.append(f"{problem} (wird nicht gesendet)")
    elif component is None:  # bitfield
        for bit in (point.bits or {}).values():
            if hint := _class_hint(bit.device_class, "binary_sensor"):
                found.append(f"Bit „{bit.name}“: {hint}")
    elif not point.options:
        if hint := _class_hint(point.device_class, component):
            found.append(hint)
        elif (
            component == "sensor"
            and point.device_class
            and point.device_class not in _UNITLESS
            and not field_unit(point)
        ):
            found.append(f"Geräteklasse „{point.device_class}“ braucht eine Einheit")
    if point.state_class and point.type is not None and not point.type.is_numeric:
        found.append("Zustandsklasse gibt es nur bei Zahlenwerten")
    if (
        point.options
        and isinstance(value, int)
        and not isinstance(value, bool)
        and value not in point.options
    ):
        found.append(f"Wert {value} fehlt in den Auswahltexten und wird verworfen")
    return found


def usable_device_class(point: Point, component: str | None = None) -> str | None:
    """The point's device class, or None if Home Assistant would reject it."""
    return None if device_class_problem(point, component) else point.device_class


def diagnostic_configs(
    topics: Topics,
    device: DeviceConfig,
    profile: Profile,
    info: DeviceInfo | None = None,
    language: str = "de",
) -> list[tuple[str, str, dict[str, Any]]]:
    dev = device.id
    text = TEXTS[language]
    common = {
        "device": _device_block(device, profile, info),
        "origin": ORIGIN,
        "entity_category": "diagnostic",
        "state_topic": topics.diag(dev),
        # only bridge availability: "disconnected" must stay visible while the device is offline
        **_availability(topics, None),
    }
    return [
        (
            "binary_sensor",
            "diag_connected",
            {
                "name": text["connected"],
                "unique_id": f"modbridge_{dev}_diag_connected",
                "device_class": "connectivity",
                "value_template": "{{ 'ON' if value_json.connected else 'OFF' }}",
                "payload_on": ON,
                "payload_off": OFF,
                **common,
            },
        ),
        (
            "sensor",
            "diag_errors",
            {
                "name": text["errors"],
                "unique_id": f"modbridge_{dev}_diag_errors",
                "value_template": "{{ value_json.errors }}",
                "state_class": "total_increasing",
                "icon": "mdi:alert-circle-outline",
                **common,
            },
        ),
        (
            "sensor",
            "diag_latency",
            {
                "name": text["latency"],
                "unique_id": f"modbridge_{dev}_diag_latency",
                "value_template": "{{ value_json.latency_ms }}",
                "unit_of_measurement": "ms",
                "device_class": "duration",
                "state_class": "measurement",
                **common,
            },
        ),
    ]


def device_discovery(
    topics: Topics,
    prefix: str,
    device: DeviceConfig,
    profile: Profile,
    info: DeviceInfo | None = None,
    language: str = "de",
    skip: Collection[str] = (),
) -> list[tuple[str, dict[str, Any]]]:
    """All discovery messages (topic, payload) for one device.

    `info`: firmware / serial number read from the device (points with `device_info`).
    `language`: "de" or "en" for the entity names; ids and topics never depend on it.
    `skip`: ids of points that are left out (SunSpec points the device does not have).
    """
    configs = []
    for point in profile.all_points:
        if point.is_todo or point.id in skip:
            continue
        configs.extend(point_configs(topics, device, profile, point, info, language))
    configs.extend(diagnostic_configs(topics, device, profile, info, language))
    return [(discovery_topic(prefix, c, device.id, oid), payload) for c, oid, payload in configs]


def bridge_discovery(
    topics: Topics, prefix: str, language: str = "de"
) -> list[tuple[str, dict[str, Any]]]:
    """The gateway itself as HA device: write lock switch and dry-run indicator."""
    text = TEXTS[language]
    device = {
        "identifiers": [BRIDGE_IDENTIFIER],
        "name": "modbridge",
        "manufacturer": "modbridge",
        "model": "Modbus-MQTT-Gateway",
        "sw_version": __version__,
    }
    common = {"device": device, "origin": ORIGIN, **_availability(topics, None)}
    return [
        (
            f"{prefix}/switch/modbridge_bridge/write_lock/config",
            {
                "name": text["write_lock"],
                "unique_id": "modbridge_bridge_write_lock",
                "state_topic": topics.write_lock,
                "command_topic": topics.write_lock_command,
                "payload_on": ON,
                "payload_off": OFF,
                "state_on": ON,
                "state_off": OFF,
                "icon": "mdi:lock",
                "entity_category": "config",
                **common,
            },
        ),
        (
            f"{prefix}/binary_sensor/modbridge_bridge/dry_run/config",
            {
                "name": text["dry_run"],
                "unique_id": "modbridge_bridge_dry_run",
                "state_topic": topics.dry_run,
                "payload_on": ON,
                "payload_off": OFF,
                "icon": "mdi:test-tube",
                "entity_category": "diagnostic",
                **common,
            },
        ),
    ]
