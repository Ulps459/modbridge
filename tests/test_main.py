"""Tests for the phase-0 config check in main."""

import shutil
from pathlib import Path

from modbridge import main as main_mod
from modbridge.config import parse_config
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles

REPO = Path(__file__).resolve().parents[1]


def test_check_devices_reports_problems():
    cfg = parse_config(
        {
            "mqtt": {"host": "h"},
            "poll_classes": {"normal": "10s"},  # no "fast"/"slow"
            "devices": [
                {"id": "a", "name": "A", "profile": "demo_heatpump", "host": "sim"},
                {"id": "b", "name": "B", "profile": "fehlt", "host": "sim"},
            ],
        },
        {},
    )
    problems = main_mod.check_devices(cfg, load_profiles([BUNDLED_PROFILE_DIR]))
    assert "fast" in problems["a"] and "slow" in problems["a"]
    assert "nicht gefunden" in problems["b"]


def test_main_with_example_config(tmp_path, monkeypatch):
    shutil.copy(REPO / "config" / "devices.example.yaml", tmp_path / "devices.yaml")
    monkeypatch.setenv("MODBRIDGE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("MQTT_HOST", "localhost")
    assert main_mod.main(["--check"]) == 0


def test_main_without_config(tmp_path, monkeypatch):
    monkeypatch.setenv("MODBRIDGE_CONFIG_DIR", str(tmp_path))
    assert main_mod.main(["--check"]) == 1


def test_env_file_is_loaded(tmp_path, monkeypatch):
    shutil.copy(REPO / "config" / "devices.example.yaml", tmp_path / "devices.yaml")
    (tmp_path / ".env").write_text(
        f"MQTT_HOST=aus-env-datei\nMODBRIDGE_CONFIG_DIR={tmp_path.as_posix()}\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MQTT_HOST", raising=False)
    monkeypatch.delenv("MODBRIDGE_CONFIG_DIR", raising=False)
    assert main_mod.main(["--check"]) == 0
    assert main_mod.os.environ["MQTT_HOST"] == "aus-env-datei"


def test_existing_env_wins_over_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("MQTT_HOST=aus-datei\n", encoding="utf-8")
    monkeypatch.setenv("MQTT_HOST", "aus-umgebung")
    main_mod.load_env_file(env_file)
    assert main_mod.os.environ["MQTT_HOST"] == "aus-umgebung"


def test_missing_env_file_is_ok(tmp_path):
    assert main_mod.load_env_file(tmp_path / ".env") is False
