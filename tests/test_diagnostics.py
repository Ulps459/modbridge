"""Diagnostics download: useful for a bug report, nothing sensitive in it."""

import json

from modbridge.diagnostics import REDACTED, build_diagnostics, redact, scrub
from modbridge.profiles.loader import load_profiles

DEVICES_YAML = """
mqtt:
  host: broker.example.lan
  port: 8883
  username: hausmeister
  password: streng-geheim
  tls: true
devices:
  - id: wr
    name: Wechselrichter Familie Muster
    profile: eigenes_geraet
    host: 192.168.7.41
    port: 1502
    unit_id: 71
    write_enabled: true
"""

PROFILE_YAML = """
profile:
  id: eigenes_geraet
  manufacturer: Beispiel
  model: Modell X
  points:
    - {id: leistung, name: Leistung, register: holding, address: 100, type: int16, unit: W}
"""

SECRETS = (
    "192.168.7.41",
    "broker.example.lan",
    "hausmeister",
    "streng-geheim",
    "Familie Muster",
    "AA:BB:CC:DD:EE:FF",
)


def status():
    return {
        "version": "x",
        "mqtt_connected": True,
        "devices": [
            {
                "id": "wr",
                "name": "Wechselrichter Familie Muster",
                "profile": "eigenes_geraet",
                "host": "192.168.7.41",
                "port": 1502,
                "unit_id": 71,
                "online": False,
                "diag": {
                    "errors": 3,
                    "last_error": "Verbindung zu 192.168.7.41:1502 fehlgeschlagen",
                    "hint": "MAC AA:BB:CC:DD:EE:FF",
                    "skipped": ["leistung"],
                },
                "proxy": None,
            }
        ],
        "inactive_devices": [],
    }


def test_scrub_addresses():
    assert scrub("zu 10.0.0.5:502 und fe:80:00:11:22:33") == f"zu {REDACTED}:502 und {REDACTED}"
    assert scrub("Version 0.12.0 und 1.2.3") == "Version 0.12.0 und 1.2.3"  # no IP address
    assert scrub("ping wp.fritz.box!", frozenset({"wp.fritz.box"})) == f"ping {REDACTED}!"


def test_redact_keeps_structure():
    data = {"port": 502, "host": "h", "nested": [{"password": "x", "unit_id": 1, "token": None}]}
    assert redact(data) == {
        "port": 502,
        "host": REDACTED,
        "nested": [{"password": REDACTED, "unit_id": 1, "token": None}],
    }


def test_nothing_sensitive_but_still_useful(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "devices.yaml").write_text(DEVICES_YAML, encoding="utf-8")
    (tmp_path / "profiles" / "eigenes_geraet.yaml").write_text(PROFILE_YAML, encoding="utf-8")
    library = load_profiles([tmp_path / "profiles"])

    data = build_diagnostics(status(), tmp_path, library, ingress=True)
    text = json.dumps(data, ensure_ascii=False)

    for secret in SECRETS:
        assert secret not in text, secret
    # what a bug report needs is still there
    dev = data["status"]["devices"][0]
    assert dev["id"] == "wr" and dev["port"] == 1502 and dev["unit_id"] == 71
    assert dev["diag"]["last_error"] == f"Verbindung zu {REDACTED}:1502 fehlgeschlagen"
    assert dev["diag"]["skipped"] == ["leistung"]
    assert data["devices_yaml"]["mqtt"]["port"] == 8883 and data["devices_yaml"]["mqtt"]["tls"]
    (profile,) = data["profiles"]
    assert profile["own"] is True and profile["points"] == 1
    assert profile["content"]["profile"]["points"][0]["address"] == 100
    assert profile["content"]["profile"]["points"][0]["name"] == "Leistung"
    assert data["modbridge"]["ingress"] is True and "note" in data


def test_broken_devices_yaml_is_reported_not_raised(tmp_path):
    (tmp_path / "devices.yaml").write_text("devices: [\n  host: 192.168.7.41", encoding="utf-8")
    data = build_diagnostics({"devices": []}, tmp_path, None, ingress=False)
    assert "error" in data["devices_yaml"]
    assert "192.168.7.41" not in json.dumps(data)


def test_without_config_dir():
    data = build_diagnostics({"devices": []}, None, None, ingress=False)
    assert data["devices_yaml"] is None and data["profiles"] == []
