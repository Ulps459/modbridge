"""HA app mode: Supervisor services, options, devices.yaml template - with a fake Supervisor."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from modbridge import addon
from modbridge.config import parse_config

TOKEN = "test-token"
MQTT = {
    "host": "core-mosquitto",
    "port": 1883,
    "ssl": False,
    "protocol": "3.1.1",
    "username": "addons",
    "password": "geheim",
}


@pytest.fixture
def supervisor():
    """Fake Supervisor on localhost: /services/mqtt with bearer token check."""
    state = {"status": 200, "body": {"result": "ok", "data": MQTT}, "auth": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["auth"].append(self.headers.get("Authorization"))
            if (
                self.path != "/services/mqtt"
                or self.headers.get("Authorization") != f"Bearer {TOKEN}"
            ):
                self.send_response(403)
                self.end_headers()
                return
            payload = json.dumps(state["body"]).encode()
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["url"] = f"http://127.0.0.1:{server.server_address[1]}"
    yield state
    server.shutdown()


def test_is_app():
    assert addon.is_app({"SUPERVISOR_TOKEN": "x"})
    assert not addon.is_app({})
    assert not addon.is_app({"SUPERVISOR_TOKEN": ""})


def test_fetch_mqtt(supervisor):
    data = addon.fetch_mqtt(TOKEN, supervisor["url"])
    assert data["host"] == "core-mosquitto" and data["username"] == "addons"
    assert supervisor["auth"] == [f"Bearer {TOKEN}"]


def test_fetch_mqtt_wrong_token(supervisor):
    with pytest.raises(addon.AppError, match="HTTP 403"):
        addon.fetch_mqtt("falsch", supervisor["url"])


def test_fetch_mqtt_no_service(supervisor):
    supervisor["status"] = 400
    with pytest.raises(addon.AppError, match="Mosquitto"):
        addon.fetch_mqtt(TOKEN, supervisor["url"])


def test_fetch_mqtt_unreachable():
    from tests.conftest import free_port

    with pytest.raises(addon.AppError, match="nicht erreichbar"):
        addon.fetch_mqtt(TOKEN, f"http://127.0.0.1:{free_port()}", timeout=1)


def test_read_options(tmp_path):
    f = tmp_path / "options.json"
    assert addon.read_options(f) == {}
    f.write_text('{"log_level": "debug", "dry_run": false}', encoding="utf-8")
    assert addon.read_options(f) == {"log_level": "debug", "dry_run": False}
    f.write_text("{kaputt", encoding="utf-8")
    assert addon.read_options(f) == {}


def test_prepare_environment(supervisor, tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"log_level": "warning", "dry_run": false}', encoding="utf-8")
    env = {"SUPERVISOR_TOKEN": TOKEN}
    (tmp_path / "config").mkdir()
    addon.prepare_environment(env, opts, supervisor["url"], tmp_path / "config")
    assert env["MQTT_HOST"] == "core-mosquitto" and env["MQTT_PORT"] == "1883"
    assert env["MQTT_USER"] == "addons" and env["MQTT_PASSWORD"] == "geheim"
    assert env["DRY_RUN"] == "0" and env["LOG_LEVEL"] == "WARNING"
    assert env["WEB_MODE"] == "ingress" and env["WEB_PORT"] == "8099"
    assert env["MODBRIDGE_CONFIG_DIR"] == str(tmp_path / "config")
    assert (tmp_path / "config" / "devices.yaml").exists()


def test_prepare_environment_defaults_to_dry_run(supervisor, tmp_path):
    env = {"SUPERVISOR_TOKEN": TOKEN}
    addon.prepare_environment(env, tmp_path / "fehlt.json", supervisor["url"], tmp_path)
    assert env["DRY_RUN"] == "1" and env["LOG_LEVEL"] == "INFO"


def test_prepare_environment_without_mqtt_service(supervisor, tmp_path):
    supervisor["status"] = 400
    env = {"SUPERVISOR_TOKEN": TOKEN}
    addon.prepare_environment(env, tmp_path / "x.json", supervisor["url"], tmp_path)
    assert "MQTT_HOST" not in env  # config loading then fails with a clear message


def test_devices_template_is_valid_and_kept(tmp_path):
    assert addon.ensure_devices_file(tmp_path) is True
    text = (tmp_path / "devices.yaml").read_text(encoding="utf-8")
    import yaml

    cfg = parse_config(yaml.safe_load(text), {"MQTT_HOST": "core-mosquitto", "MQTT_PORT": "1883"})
    assert cfg.devices == [] and cfg.mqtt.host == "core-mosquitto"
    (tmp_path / "devices.yaml").write_text("eigene Datei", encoding="utf-8")
    assert addon.ensure_devices_file(tmp_path) is False  # never overwrite the user's file
    assert (tmp_path / "devices.yaml").read_text(encoding="utf-8") == "eigene Datei"


def test_web_settings_in_ingress_mode(monkeypatch):
    from modbridge.main import web_from_env

    monkeypatch.setenv("WEB_MODE", "ingress")
    monkeypatch.setenv("WEB_PORT", "8099")
    monkeypatch.delenv("WEB_PASSWORD", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)
    ws = web_from_env()
    assert (ws.host, ws.port, ws.password, ws.ingress) == ("0.0.0.0", 8099, None, True)


def test_missing_config_dir_is_not_created(tmp_path):
    missing = tmp_path / "gibt_es_nicht"
    assert addon.ensure_devices_file(missing) is False
    assert not missing.exists()


def test_own_mqtt_server_from_options(supervisor, tmp_path, caplog):
    opts = tmp_path / "options.json"
    opts.write_text(
        json.dumps(
            {
                "mqtt_host": " broker.lan ",
                "mqtt_port": 1884,
                "mqtt_user": "modbridge",
                "mqtt_password": "streng-geheim",
            }
        ),
        encoding="utf-8",
    )
    env = {"SUPERVISOR_TOKEN": TOKEN}
    with caplog.at_level("INFO"):
        addon.prepare_environment(env, opts, supervisor["url"], tmp_path)
    assert (env["MQTT_HOST"], env["MQTT_PORT"]) == ("broker.lan", "1884")
    assert (env["MQTT_USER"], env["MQTT_PASSWORD"]) == ("modbridge", "streng-geheim")
    assert supervisor["auth"] == []  # the Supervisor is not asked
    assert "streng-geheim" not in caplog.text
    assert (tmp_path / "devices.yaml").exists()


def test_empty_mqtt_host_uses_the_supervisor(supervisor, tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"mqtt_host": "", "mqtt_port": 1883, "mqtt_user": "x"}', encoding="utf-8")
    env = {"SUPERVISOR_TOKEN": TOKEN}
    addon.prepare_environment(env, opts, supervisor["url"], tmp_path)
    assert env["MQTT_HOST"] == "core-mosquitto" and env["MQTT_USER"] == "addons"


def test_entity_language_option(supervisor, tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"mqtt_host": "broker.lan", "language": "en"}', encoding="utf-8")
    env = {"SUPERVISOR_TOKEN": TOKEN}
    addon.prepare_environment(env, opts, supervisor["url"], tmp_path)
    assert env["MODBRIDGE_LANGUAGE"] == "en"

    opts.write_text('{"mqtt_host": "broker.lan"}', encoding="utf-8")  # option missing: German
    addon.prepare_environment(env, opts, supervisor["url"], tmp_path)
    assert env["MODBRIDGE_LANGUAGE"] == "de"
