"""Tests for devices.yaml models and environment substitution."""

from pathlib import Path

import pytest

from modbridge.common import parse_duration
from modbridge.config import ConfigError, load_config, parse_config, substitute_env

REPO = Path(__file__).resolve().parents[1]

MINIMAL = {
    "mqtt": {"host": "${MQTT_HOST}"},
    "devices": [{"id": "wp", "name": "WP", "profile": "demo_heatpump", "host": "sim"}],
}


@pytest.mark.parametrize(
    ("raw", "seconds"),
    [
        ("2s", 2.0),
        ("500ms", 0.5),
        ("1m", 60.0),
        ("1h", 3600.0),
        ("1.5s", 1.5),
        (3, 3.0),
        ("10", 10.0),
        (" 20ms ", 0.02),
    ],
)
def test_parse_duration(raw, seconds):
    assert parse_duration(raw) == pytest.approx(seconds)


@pytest.mark.parametrize("raw", ["abc", "2d", "-1s", True, None, [1]])
def test_parse_duration_invalid(raw):
    with pytest.raises(ValueError):
        parse_duration(raw)


def test_env_substitution_basic():
    data = {"a": "${X}", "b": ["pre-${X}-post", 5], "c": {"d": "${Y:-fallback}"}}
    out = substitute_env(data, {"X": "1"})
    assert out == {"a": "1", "b": ["pre-1-post", 5], "c": {"d": "fallback"}}


def test_env_substitution_default_used_for_empty_value():
    assert substitute_env("${X:-d}", {"X": ""}) == "d"
    assert substitute_env("${X:-}", {}) == ""


def test_env_substitution_set_but_empty_without_default_is_ok():
    assert substitute_env("${X}", {"X": ""}) == ""


def test_env_substitution_missing_lists_all():
    with pytest.raises(ConfigError, match="A, B"):
        substitute_env({"x": "${B}", "y": "${A}", "z": "${A}"}, {})


def test_env_value_is_not_reparsed_as_yaml():
    out = substitute_env("${X}", {"X": "{evil: [1, 2]}"})
    assert out == "{evil: [1, 2]}"


def test_minimal_config_defaults():
    cfg = parse_config(MINIMAL, {"MQTT_HOST": "broker"})
    assert cfg.mqtt.host == "broker"
    assert cfg.mqtt.port == 1883
    assert cfg.mqtt.base_topic == "modbridge"
    assert cfg.poll_classes == {"fast": 2.0, "normal": 10.0, "slow": 60.0}
    assert cfg.write_lock is False
    dev = cfg.devices[0]
    assert dev.write_enabled is False  # safety default
    assert dev.enabled is True
    assert dev.port is None and dev.unit_id is None
    assert dev.timeout == 3.0
    assert dev.request_gap == pytest.approx(0.02)


def test_env_numbers_are_coerced():
    data = {"mqtt": {"host": "h", "port": "${P}"}}
    assert parse_config(data, {"P": "8883"}).mqtt.port == 8883


def test_missing_env_var_fails():
    with pytest.raises(ConfigError, match="MQTT_HOST"):
        parse_config(MINIMAL, {})


def test_empty_credentials_become_none():
    data = {"mqtt": {"host": "h", "username": "", "password": ""}}
    cfg = parse_config(data, {})
    assert cfg.mqtt.username is None and cfg.mqtt.password is None


def test_password_is_secret():
    cfg = parse_config({"mqtt": {"host": "h", "password": "geheim"}}, {})
    assert "geheim" not in repr(cfg)
    assert cfg.mqtt.password.get_secret_value() == "geheim"


@pytest.mark.parametrize(
    "patch",
    [
        {"mqtt": {"host": "h", "port": 70000}},
        {"mqtt": {"host": "h", "base_topic": "a/#"}},
        {"mqtt": {"host": "h", "base_topic": "/a"}},
        {"mqtt": {"host": "h", "unknown": 1}},
        {"poll_classes": {"fast": "0s"}},
        {"poll_classes": {"fast": "fast"}},
        {"devices": [{"id": "WP", "name": "x", "profile": "p", "host": "h"}]},
        {"devices": [{"id": "wp", "name": "x", "profile": "p", "host": "h", "unit_id": 300}]},
        {"devices": [{"id": "wp", "name": "x", "profile": "p", "host": "h", "timeout": "0s"}]},
        {"devices": [{"id": "wp", "name": "x", "profile": "p", "host": "h", "typo": True}]},
        {"devices": [{"id": "wp", "name": "x", "profile": "p", "host": "h"}] * 2},
    ],
)
def test_invalid_config(patch):
    data = {"mqtt": {"host": "h"}, **patch}
    with pytest.raises(ConfigError):
        parse_config(data, {})


def test_poll_interval_device_override():
    data = {
        "mqtt": {"host": "h"},
        "devices": [
            {"id": "a", "name": "A", "profile": "p", "host": "h", "poll_classes": {"fast": "1s"}}
        ],
    }
    cfg = parse_config(data, {})
    dev = cfg.devices[0]
    assert cfg.poll_interval(dev, "fast") == 1.0
    assert cfg.poll_interval(dev, "slow") == 60.0
    assert cfg.poll_interval(dev, "unknown") is None


def test_load_example_config():
    cfg = load_config(REPO / "config" / "devices.example.yaml", {"MQTT_HOST": "localhost"})
    assert cfg.devices[0].profile == "demo_heatpump"
    assert cfg.devices[0].host == "127.0.0.1"
    assert cfg.mqtt.username is None


def test_load_config_yaml_error(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text("mqtt: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        load_config(f, {})


def test_load_config_not_a_mapping(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(f, {})


def test_load_config_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="nicht lesbar"):
        load_config(tmp_path / "nope.yaml", {})


def test_mqtt_host_with_port_rejected():
    with pytest.raises(ConfigError, match="enthält einen Port"):
        parse_config({"mqtt": {"host": "192.168.20.5:1883"}}, {})


def test_mqtt_ipv6_host_allowed():
    assert parse_config({"mqtt": {"host": "fe80::1"}}, {}).mqtt.host == "fe80::1"


def test_device_id_bridge_reserved():
    data = {
        "mqtt": {"host": "h"},
        "devices": [{"id": "bridge", "name": "x", "profile": "p", "host": "h"}],
    }
    with pytest.raises(ConfigError, match="reserviert"):
        parse_config(data, {})


def test_watchdog_config():
    data = {
        "mqtt": {"host": "h"},
        "devices": [
            {
                "id": "a",
                "name": "A",
                "profile": "p",
                "host": "h",
                "watchdog": {"point": "hb", "mode": "toggle", "interval": "5s"},
            }
        ],
    }
    wd = parse_config(data, {}).devices[0].watchdog
    assert (wd.point, wd.mode, wd.interval) == ("hb", "toggle", 5.0)
    data["devices"][0]["watchdog"]["mode"] = "blink"
    with pytest.raises(ConfigError):
        parse_config(data, {})


@pytest.mark.parametrize(
    ("value", "dry"),
    [(None, True), ("1", True), ("0", False), ("false", False), ("aus", False), ("ja", True)],
)
def test_dry_run_from_env(monkeypatch, value, dry):
    from modbridge.main import dry_run_from_env

    if value is None:
        monkeypatch.delenv("DRY_RUN", raising=False)
    else:
        monkeypatch.setenv("DRY_RUN", value)
    assert dry_run_from_env() is dry


# --- append_device ------------------------------------------------------------------------

from modbridge.config import append_device  # noqa: E402

ENV = {"MQTT_HOST": "broker"}
NEW = {
    "id": "wr",
    "name": "Wechselrichter",
    "profile": "kostal_plenticore",
    "host": "192.168.20.5",
    "port": 1502,
    "unit_id": 71,
}


def _load(path):
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_append_to_app_template(tmp_path):
    from modbridge.addon import DEVICES_TEMPLATE

    f = tmp_path / "devices.yaml"
    f.write_text(DEVICES_TEMPLATE, encoding="utf-8")
    append_device(f, NEW, ENV)
    data = _load(f)
    [dev] = data["devices"]
    assert dev["host"] == "192.168.20.5" and dev["write_enabled"] is False
    text = f.read_text(encoding="utf-8")
    assert "# Geräte: im Web-UI unter „Scanner“" in text  # comments kept
    assert "# Beispiel:" in text
    assert (tmp_path / "devices.yaml.bak").read_text(encoding="utf-8") == DEVICES_TEMPLATE


def test_append_to_existing_list_keeps_comments(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text(
        "mqtt:\n  host: ${MQTT_HOST}\n\n"
        "devices:\n"
        "    # meine Wärmepumpe\n"
        "    - id: wp\n      name: WP\n      profile: demo_heatpump\n      host: 10.0.0.2\n"
        "      poll_classes:\n        fast: 1s\n"
        "\n# Ende\n",
        encoding="utf-8",
    )
    append_device(f, NEW, ENV)
    data = _load(f)
    assert [d["id"] for d in data["devices"]] == ["wp", "wr"]
    text = f.read_text(encoding="utf-8")
    assert "# meine Wärmepumpe" in text and "# Ende" in text
    assert "    - id: wr" in text  # same indentation as the existing items


def test_append_when_devices_is_not_last(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text(
        "mqtt:\n  host: h\ndevices:\n  - id: wp\n    name: WP\n    profile: p\n    host: 10.0.0.2\n"
        "write_lock: false\npoll_classes:\n  normal: 10s\n",
        encoding="utf-8",
    )
    append_device(f, NEW, ENV)
    data = _load(f)
    assert [d["id"] for d in data["devices"]] == ["wp", "wr"]
    assert data["write_lock"] is False and data["poll_classes"] == {"normal": "10s"}


def test_append_without_devices_key(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text("mqtt:\n  host: h\n", encoding="utf-8")
    append_device(f, NEW, ENV)
    assert _load(f)["devices"][0]["id"] == "wr"


def test_append_forces_write_disabled(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text("mqtt:\n  host: h\ndevices: []\n", encoding="utf-8")
    append_device(f, {**NEW, "write_enabled": True}, ENV)
    assert _load(f)["devices"][0]["write_enabled"] is False


@pytest.mark.parametrize(
    ("entry", "msg"),
    [
        ({**NEW, "id": "wp"}, "doppelt"),
        ({**NEW, "host": "10.0.0.1; rm -rf"}, "Ungültige Adresse"),
        ({**NEW, "host": "a\n  injected: 1"}, "Ungültige Adresse"),
        ({**NEW, "id": "Groß Buchstaben"}, "ungültig"),
        ({**NEW, "unit_id": 300}, "ungültig"),
    ],
)
def test_append_rejected_leaves_file_unchanged(tmp_path, entry, msg):
    f = tmp_path / "devices.yaml"
    original = (
        "mqtt:\n  host: h\ndevices:\n  - id: wp\n    name: WP\n    profile: p\n    host: 10.0.0.2\n"
    )
    f.write_text(original, encoding="utf-8")
    with pytest.raises(ConfigError, match=msg):
        append_device(f, entry, ENV)
    assert f.read_text(encoding="utf-8") == original
    assert not (tmp_path / "devices.yaml.bak").exists()


# --- remove_device ------------------------------------------------------------------------

from modbridge.config import remove_device  # noqa: E402

THREE = (
    "mqtt:\n  host: h\n\n"
    "devices:\n"
    "  # Wärmepumpe im Keller\n"
    "  - id: wp\n    name: WP\n    profile: p\n    host: 10.0.0.2\n"
    "    poll_classes:\n      fast: 1s\n"
    "\n"
    "  # Wechselrichter\n"
    "  - id: wr\n    name: WR\n    profile: p\n    host: 10.0.0.3\n"
    "  - id: zaehler\n    name: Z\n    profile: p\n    host: 10.0.0.4\n"
    "\nwrite_lock: false\n# Ende\n"
)


@pytest.mark.parametrize(
    ("device_id", "left"),
    [("wp", ["wr", "zaehler"]), ("wr", ["wp", "zaehler"]), ("zaehler", ["wp", "wr"])],
)
def test_remove_keeps_other_devices_and_comments(tmp_path, device_id, left):
    f = tmp_path / "devices.yaml"
    f.write_text(THREE, encoding="utf-8")
    remove_device(f, device_id, ENV)
    data = _load(f)
    assert [d["id"] for d in data["devices"]] == left
    assert data["write_lock"] is False
    text = f.read_text(encoding="utf-8")
    assert "# Ende" in text and f"id: {device_id}\n" not in text
    if device_id != "wr":
        assert "# Wechselrichter\n  - id: wr" in text  # comment stays with its device
    assert (tmp_path / "devices.yaml.bak").read_text(encoding="utf-8") == THREE


def test_remove_last_device_leaves_empty_list(tmp_path):
    from modbridge.addon import DEVICES_TEMPLATE

    f = tmp_path / "devices.yaml"
    f.write_text(DEVICES_TEMPLATE, encoding="utf-8")
    append_device(f, NEW, ENV)
    remove_device(f, "wr", ENV)
    assert _load(f)["devices"] == []
    assert "# Beispiel:" in f.read_text(encoding="utf-8")
    append_device(f, NEW, ENV)  # the file is still usable
    assert [d["id"] for d in _load(f)["devices"]] == ["wr"]


def test_remove_unindented_list(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text(
        "mqtt:\n  host: h\ndevices:\n- id: a\n  name: A\n  profile: p\n  host: h1\n"
        "- id: b\n  name: B\n  profile: p\n  host: h2\n",
        encoding="utf-8",
    )
    remove_device(f, "a", ENV)
    assert [d["id"] for d in _load(f)["devices"]] == ["b"]


@pytest.mark.parametrize("text", [THREE, "mqtt:\n  host: h\n", "mqtt:\n  host: h\ndevices: []\n"])
def test_remove_unknown_device_leaves_file_unchanged(tmp_path, text):
    f = tmp_path / "devices.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="steht nicht in devices"):
        remove_device(f, "gibts_nicht", ENV)
    assert f.read_text(encoding="utf-8") == text
    assert not (tmp_path / "devices.yaml.bak").exists()


# --- update_device ------------------------------------------------------------------------

from modbridge.config import update_device  # noqa: E402


def test_update_changes_only_that_device(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text(THREE, encoding="utf-8")
    update_device(f, "wr", {"name": "Wechselrichter Dach", "host": "10.0.0.33", "port": 1502}, ENV)
    devs = {d["id"]: d for d in _load(f)["devices"]}
    assert list(devs) == ["wp", "wr", "zaehler"]
    assert devs["wr"] == {
        "id": "wr",
        "name": "Wechselrichter Dach",
        "profile": "p",
        "host": "10.0.0.33",
        "port": 1502,
    }
    assert devs["wp"]["poll_classes"] == {"fast": "1s"}  # untouched
    text = f.read_text(encoding="utf-8")
    assert "# Wärmepumpe im Keller" in text and "# Wechselrichter\n  - id: wr" in text
    assert "# Ende" in text
    assert (tmp_path / "devices.yaml.bak").read_text(encoding="utf-8") == THREE


def test_update_keeps_other_keys_of_the_device(tmp_path):
    f = tmp_path / "devices.yaml"
    f.write_text(THREE, encoding="utf-8")
    update_device(f, "wp", {"enabled": False}, ENV)
    wp = _load(f)["devices"][0]
    assert wp["enabled"] is False and wp["poll_classes"] == {"fast": "1s"}
    assert wp["host"] == "10.0.0.2"


@pytest.mark.parametrize(
    ("device_id", "changes", "msg"),
    [
        ("wr", {"write_enabled": True}, "Nicht änderbar: write_enabled"),
        ("wr", {"id": "neu"}, "Nicht änderbar: id"),
        ("wr", {"host": "a b"}, "Ungültige Adresse"),
        ("wr", {"port": 70000}, "ungültig"),
        ("wr", {"name": ""}, "ungültig"),
        ("gibts_nicht", {"name": "X"}, "steht nicht in devices"),
    ],
)
def test_update_rejected_leaves_file_unchanged(tmp_path, device_id, changes, msg):
    f = tmp_path / "devices.yaml"
    f.write_text(THREE, encoding="utf-8")
    with pytest.raises(ConfigError, match=msg):
        update_device(f, device_id, changes, ENV)
    assert f.read_text(encoding="utf-8") == THREE
    assert not (tmp_path / "devices.yaml.bak").exists()


def test_proxy_port_is_off_by_default_and_must_be_unique():
    def cfg(*ports):
        devices = [
            {"id": f"d{i}", "name": "x", "profile": "p", "host": "h", "proxy_port": port}
            for i, port in enumerate(ports)
        ]
        return parse_config({"mqtt": {"host": "m"}, "devices": devices}, {})

    assert cfg(None).devices[0].proxy_port is None
    assert [d.proxy_port for d in cfg(5030, 5031, None).devices] == [5030, 5031, None]
    with pytest.raises(ConfigError, match="proxy_port 5030 ist doppelt"):
        cfg(5030, 5030)
    with pytest.raises(ConfigError):
        cfg(502)  # privileged port


def test_mqtt_tls_from_file_or_environment():
    base = {"mqtt": {"host": "broker"}, "devices": []}
    assert parse_config(base, {}).mqtt.tls is False
    assert parse_config(base, {"MQTT_TLS": "1"}).mqtt.tls is True
    assert parse_config(base, {"MQTT_TLS": "1", "MQTT_TLS_INSECURE": "true"}).mqtt.tls_insecure
    explicit = {"mqtt": {"host": "broker", "tls": False}, "devices": []}
    assert parse_config(explicit, {"MQTT_TLS": "1"}).mqtt.tls is False  # the file decides


def test_entity_language_from_file_or_environment():
    base = {"mqtt": {"host": "broker"}, "devices": []}
    assert parse_config(base, {}).mqtt.language == "de"
    assert parse_config(base, {"MODBRIDGE_LANGUAGE": "EN"}).mqtt.language == "en"
    assert parse_config(base, {"MODBRIDGE_LANGUAGE": "fr"}).mqtt.language == "de"  # unknown
    explicit = {"mqtt": {"host": "broker", "language": "de"}, "devices": []}
    assert parse_config(explicit, {"MODBRIDGE_LANGUAGE": "en"}).mqtt.language == "de"
    with pytest.raises(ConfigError, match="language"):
        parse_config({"mqtt": {"host": "broker", "language": "fr"}, "devices": []}, {})
