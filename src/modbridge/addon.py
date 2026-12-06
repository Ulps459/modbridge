"""Running as Home Assistant app (formerly "add-on").

Detected by the SUPERVISOR_TOKEN environment variable. Before the normal start:
- options from /data/options.json (log level, dry-run) -> environment
- MQTT connection details: from the app option `mqtt_host` (own broker) or, if that is
  empty, from the Supervisor (GET http://supervisor/services/mqtt)
- web UI in ingress mode on port 8099 (only the Supervisor may connect)
- /config (app_config folder) gets a devices.yaml template on first start

Uses only the standard library (no extra dependency for one HTTP request).
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Fixed by the Supervisor; the MODBRIDGE_APP_* overrides exist only for local tests.
SUPERVISOR_URL = os.environ.get("MODBRIDGE_APP_SUPERVISOR_URL", "http://supervisor")
OPTIONS_FILE = Path(os.environ.get("MODBRIDGE_APP_OPTIONS", "/data/options.json"))
CONFIG_DIR = Path(os.environ.get("MODBRIDGE_APP_CONFIG_DIR", "/config"))
INGRESS_PORT = 8099
PROXY_PORTS = range(5030, 5040)  # opened in config.yaml (off until set under „Netzwerk“)

DEVICES_TEMPLATE = """\
# modbridge – Gerätekonfiguration (Home-Assistant-App)
#
# Diese Datei liegt im Konfigurationsordner der App (Samba-Freigabe
# „addon_configs“, Ordner …_modbridge). Nach Änderungen die App neu starten.
# Den MQTT-Zugang liefert der Mosquitto-Broker automatisch. Ein anderer Broker wird in
# der App unter „Konfiguration“ eingetragen (MQTT-Server) – hier nichts ändern.

mqtt:
  host: ${MQTT_HOST}
  port: ${MQTT_PORT:-1883}
  username: ${MQTT_USER:-}
  password: ${MQTT_PASSWORD:-}
  base_topic: modbridge
  discovery_prefix: homeassistant

poll_classes:
  fast: 2s
  normal: 10s
  slow: 60s

write_lock: false

# Geräte: im Web-UI unter „Scanner“ suchen und den Eintrag hier einfügen.
devices: []
# Beispiel:
# devices:
#   - id: wr
#     name: Wechselrichter
#     profile: kostal_plenticore
#     host: 192.168.x.x
#     port: 1502
#     unit_id: 71
#     write_enabled: false     # Standard IMMER false
#     proxy_port: 5030         # optional: andere Programme lesen hier mit (nur lesend)
"""


class AppError(Exception):
    """Problem talking to the Supervisor; message is meant for the user (German)."""


def is_app(env: MutableMapping[str, str] | None = None) -> bool:
    return bool((os.environ if env is None else env).get("SUPERVISOR_TOKEN"))


def read_options(path: Path = OPTIONS_FILE) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        log.warning("App-Optionen %s nicht lesbar (%s) – verwende Standardwerte", path, err)
        return {}
    return data if isinstance(data, dict) else {}


def fetch_mqtt(token: str, base_url: str = SUPERVISOR_URL, timeout: float = 10.0) -> dict[str, Any]:
    """MQTT details from the Supervisor: host, port, username, password, ssl, protocol."""
    req = urllib.request.Request(
        f"{base_url}/services/mqtt", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise AppError(
            f"Supervisor liefert keinen MQTT-Dienst (HTTP {err.code}) – "
            "ist der Mosquitto-Broker installiert und gestartet?"
        ) from err
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        raise AppError(f"Supervisor nicht erreichbar: {err}") from err
    data = body.get("data", body) if isinstance(body, dict) else {}
    if not isinstance(data, dict) or not data.get("host"):
        raise AppError("Supervisor-Antwort enthält keinen MQTT-Host")
    return data


def ensure_devices_file(config_dir: Path = CONFIG_DIR) -> bool:
    """Create devices.yaml from the template if it does not exist. True if created."""
    target = config_dir / "devices.yaml"
    if target.exists():
        return False
    if not config_dir.is_dir():
        # provided by the Supervisor (map: app_config) - never create it somewhere else
        log.error("Konfigurationsordner %s fehlt – ist 'map: app_config' gesetzt?", config_dir)
        return False
    target.write_text(DEVICES_TEMPLATE, encoding="utf-8")
    log.info("Vorlage %s angelegt – Geräte dort eintragen", target)
    return True


def prepare_environment(
    env: MutableMapping[str, str] | None = None,
    options_path: Path = OPTIONS_FILE,
    base_url: str = SUPERVISOR_URL,
    config_dir: Path = CONFIG_DIR,
) -> None:
    """Translate app options and Supervisor services into modbridge's environment."""
    env = os.environ if env is None else env
    options = read_options(options_path)
    env["MODBRIDGE_CONFIG_DIR"] = str(config_dir)
    env["LOG_LEVEL"] = str(options.get("log_level", "info")).upper()
    env["DRY_RUN"] = "1" if options.get("dry_run", True) else "0"
    env["MODBRIDGE_LANGUAGE"] = str(options.get("language") or "de")
    env["WEB_MODE"] = "ingress"
    env["WEB_HOST"] = "0.0.0.0"
    env["WEB_PORT"] = str(INGRESS_PORT)

    own_host = str(options.get("mqtt_host") or "").strip()
    if own_host:
        # own broker from the app options; the password never goes to the log
        env["MQTT_HOST"] = own_host
        env["MQTT_PORT"] = str(options.get("mqtt_port") or 1883)
        env["MQTT_USER"] = str(options.get("mqtt_user") or "")
        env["MQTT_PASSWORD"] = str(options.get("mqtt_password") or "")
        env["MQTT_TLS"] = "1" if options.get("mqtt_tls") else "0"
        env["MQTT_TLS_INSECURE"] = "1" if options.get("mqtt_tls_insecure") else "0"
        log.info(
            "MQTT aus den App-Optionen: %s:%s (Benutzer: %s, TLS: %s)",
            env["MQTT_HOST"],
            env["MQTT_PORT"],
            env["MQTT_USER"] or "keiner",
            "an" if env["MQTT_TLS"] == "1" else "aus",
        )
        if env["MQTT_TLS_INSECURE"] == "1" and env["MQTT_TLS"] == "1":
            log.warning("MQTT-TLS ohne Zertifikatsprüfung – nur im eigenen Netz verwenden")
        ensure_devices_file(config_dir)
        log.info(
            "Als Home-Assistant-App gestartet (Dry-Run: %s)",
            "an" if env["DRY_RUN"] == "1" else "AUS",
        )
        return

    try:
        mqtt = fetch_mqtt(env["SUPERVISOR_TOKEN"], base_url)
    except AppError as err:
        log.error("%s", err)
        log.error("Alternativ in der App unter „Konfiguration“ einen eigenen MQTT-Server eintragen")
    else:
        env["MQTT_HOST"] = str(mqtt["host"])
        env["MQTT_PORT"] = str(mqtt.get("port", 1883))
        env["MQTT_USER"] = str(mqtt.get("username") or "")
        env["MQTT_PASSWORD"] = str(mqtt.get("password") or "")
        if mqtt.get("ssl"):
            env["MQTT_TLS"] = "1"
        log.info("MQTT vom Supervisor: %s:%s", env["MQTT_HOST"], env["MQTT_PORT"])

    ensure_devices_file(config_dir)
    log.info(
        "Als Home-Assistant-App gestartet (Dry-Run: %s)", "an" if env["DRY_RUN"] == "1" else "AUS"
    )
