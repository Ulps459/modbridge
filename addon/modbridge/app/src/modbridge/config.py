"""Runtime configuration (devices.yaml) with environment variable substitution.

`${VAR}` is replaced by the environment variable VAR, `${VAR:-default}` falls back
to `default` if VAR is unset or empty. Substitution happens on the parsed YAML
string values (not the raw text), so values cannot inject YAML structure.
If a referenced variable is missing, loading fails with a clear error.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from modbridge.common import Duration, format_validation_error

SLUG_PATTERN = r"^[a-z0-9_]+$"
_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


class ConfigError(Exception):
    """Configuration could not be loaded; message is meant for the user (German)."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MqttConfig(_Strict):
    host: str = Field(min_length=1)
    port: int = Field(default=1883, ge=1, le=65535)
    username: str | None = None
    password: SecretStr | None = None
    tls: bool = False  # encrypted connection, certificate checked against the system CAs
    tls_insecure: bool = False  # with tls: do not check the certificate (self-signed)
    base_topic: str = Field(default="modbridge", min_length=1)
    discovery_prefix: str = Field(default="homeassistant", min_length=1)
    # language of the entity names sent to Home Assistant (points need `name_en` for "en")
    language: Literal["de", "en"] = "de"

    @field_validator("username", "password", mode="before")
    @classmethod
    def _empty_to_none(cls, v: Any) -> Any:
        return None if v == "" else v

    @field_validator("host")
    @classmethod
    def _host_without_port(cls, v: str) -> str:
        host, sep, port = v.rpartition(":")
        if sep and port.isdigit() and host and ":" not in host:
            raise ValueError(
                f"Host {v!r} enthält einen Port – bitte nur {host!r} eintragen "
                f"und den Port unter mqtt.port setzen"
            )
        return v

    @field_validator("base_topic", "discovery_prefix")
    @classmethod
    def _no_wildcards(cls, v: str) -> str:
        if any(c in v for c in "#+") or v.startswith("/") or v.endswith("/"):
            raise ValueError("Topic darf weder '#'/'+' enthalten noch mit '/' beginnen/enden")
        return v


DEFAULT_POLL_CLASSES: dict[str, float] = {"fast": 2.0, "normal": 10.0, "slow": 60.0}


def _check_poll_classes(v: dict[str, float]) -> dict[str, float]:
    for name, seconds in v.items():
        if seconds <= 0:
            raise ValueError(f"Poll-Klasse {name!r}: Intervall muss > 0 sein")
    return v


class WatchdogConfig(_Strict):
    """Heartbeat written cyclically to a rw point; the device logic can fall back to a
    safe state when it stops (write lock, dry-run, modbridge down)."""

    point: str = Field(pattern=SLUG_PATTERN)
    mode: Literal["counter", "toggle"] = "counter"
    interval: Duration = 10.0

    @field_validator("interval")
    @classmethod
    def _interval_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("watchdog.interval muss > 0 sein")
        return v


class DeviceConfig(_Strict):
    id: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1)
    profile: str = Field(min_length=1)
    host: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)  # None = profile default
    unit_id: int | None = Field(default=None, ge=0, le=255)  # None = profile default
    # tcp = Modbus TCP; rtu = Modbus RTU frames over TCP (serial converter without gateway)
    framer: Literal["tcp", "rtu"] = "tcp"
    enabled: bool = True
    write_enabled: bool = False
    timeout: Duration = 3.0
    request_gap: Duration = 0.02
    # wait after connecting before the first request; None = profile default
    connect_delay: Duration | None = Field(default=None, ge=0, le=30)
    poll_classes: dict[str, Duration] = Field(default_factory=dict)  # per-device overrides
    watchdog: WatchdogConfig | None = None
    # read-only Modbus TCP proxy for other programs on this port; None = off
    proxy_port: int | None = Field(default=None, ge=1024, le=65535)

    @field_validator("poll_classes")
    @classmethod
    def _check_polls(cls, v: dict[str, float]) -> dict[str, float]:
        return _check_poll_classes(v)

    def connect_delay_for(self, profile_default: float) -> float:
        return profile_default if self.connect_delay is None else self.connect_delay

    @field_validator("id")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v == "bridge":
            raise ValueError("Geräte-ID 'bridge' ist reserviert (modbridge/bridge/...)")
        return v

    @field_validator("timeout")
    @classmethod
    def _timeout_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("timeout muss > 0 sein")
        return v


class AppConfig(_Strict):
    mqtt: MqttConfig
    poll_classes: dict[str, Duration] = Field(default_factory=lambda: dict(DEFAULT_POLL_CLASSES))
    write_lock: bool = False
    devices: list[DeviceConfig] = Field(default_factory=list)

    @field_validator("poll_classes")
    @classmethod
    def _check_polls(cls, v: dict[str, float]) -> dict[str, float]:
        return _check_poll_classes(v)

    @model_validator(mode="after")
    def _check_devices(self) -> AppConfig:
        seen: set[str] = set()
        for dev in self.devices:
            if dev.id in seen:
                raise ValueError(f"Geräte-ID {dev.id!r} ist doppelt vergeben")
            seen.add(dev.id)
        ports: dict[int, str] = {}
        for dev in self.devices:
            if dev.proxy_port is None:
                continue
            if dev.proxy_port in ports:
                raise ValueError(
                    f"proxy_port {dev.proxy_port} ist doppelt vergeben "
                    f"({ports[dev.proxy_port]!r} und {dev.id!r})"
                )
            ports[dev.proxy_port] = dev.id
        return self

    def poll_interval(self, device: DeviceConfig, poll_class: str) -> float | None:
        """Effective interval for a poll class on a device (device override wins)."""
        if poll_class in device.poll_classes:
            return device.poll_classes[poll_class]
        return self.poll_classes.get(poll_class)


def substitute_env(data: Any, env: Mapping[str, str]) -> Any:
    """Recursively replace ${VAR} / ${VAR:-default} in all string values.

    Raises ConfigError listing every missing variable.
    """
    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        value = env.get(name)
        if value in (None, "") and default is not None:
            return default
        if value is None:
            missing.append(name)
            return ""
        return value

    def walk(node: Any) -> Any:
        if isinstance(node, str):
            return _ENV_RE.sub(repl, node)
        if isinstance(node, list):
            return [walk(n) for n in node]
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        return node

    result = walk(data)
    if missing:
        names = ", ".join(sorted(set(missing)))
        raise ConfigError(f"Fehlende Umgebungsvariable(n): {names} (in .env oder Umgebung setzen)")
    return result


def parse_config(data: Any, env: Mapping[str, str] | None = None) -> AppConfig:
    """Validate an already parsed YAML structure."""
    if not isinstance(data, dict):
        raise ConfigError("devices.yaml: Inhalt muss ein YAML-Objekt sein")
    env = os.environ if env is None else env
    data = substitute_env(data, env)
    # MQTT_TLS / MQTT_TLS_INSECURE apply to files that do not name `tls` themselves
    mqtt = data.get("mqtt")
    if isinstance(mqtt, dict):
        for key, var in (("tls", "MQTT_TLS"), ("tls_insecure", "MQTT_TLS_INSECURE")):
            if key not in mqtt and env.get(var, "").strip().lower() in ("1", "true", "yes", "on"):
                data = {**data, "mqtt": {**data["mqtt"], key: True}}
        language = env.get("MODBRIDGE_LANGUAGE", "").strip().lower()
        if "language" not in mqtt and language in ("de", "en"):
            data = {**data, "mqtt": {**data["mqtt"], "language": language}}
    try:
        return AppConfig.model_validate(data)
    except ValidationError as err:
        raise ConfigError("devices.yaml ist ungültig:\n" + format_validation_error(err)) from err


def load_config(path: Path, env: Mapping[str, str] | None = None) -> AppConfig:
    """Load and validate devices.yaml."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as err:
        raise ConfigError(f"Konfiguration {path} nicht lesbar: {err}") from err
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ConfigError(f"{path}: YAML-Fehler: {err}") from err
    return parse_config(data, env)


# --- adding devices from the web UI --------------------------------------------------------

HOST_PATTERN = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")
_DEVICES_LINE = re.compile(r"^devices:\s*(\[\s*\])?\s*(#.*)?$")


def _render_entry(entry: dict[str, Any], indent: str) -> list[str]:
    text = yaml.safe_dump([entry], allow_unicode=True, sort_keys=False, width=200)
    return [indent + line for line in text.splitlines()]


def append_device(path: Path, entry: dict[str, Any], env: Mapping[str, str] | None = None) -> None:
    """Add one device to devices.yaml, keeping all comments and formatting.

    The entry is inserted as text at the end of the `devices:` list. The whole file is
    validated before writing; on any problem nothing is changed. The previous version is
    kept as devices.yaml.bak. New devices are never write-enabled.
    """
    entry = {**entry, "enabled": True, "write_enabled": False}
    if not HOST_PATTERN.match(str(entry.get("host", ""))):
        raise ConfigError(f"Ungültige Adresse {entry.get('host')!r} (IP oder Hostname)")
    old = Path(path).read_text(encoding="utf-8")
    lines = old.splitlines()

    idx = next((i for i, line in enumerate(lines) if _DEVICES_LINE.match(line)), None)
    if idx is None:
        new_lines = [*lines, "", "devices:", *_render_entry(entry, "  ")]
    else:
        found = _DEVICES_LINE.match(lines[idx])
        if found is not None and found.group(1):  # "devices: []"
            lines[idx] = "devices:"
        # end of the devices block: first top-level key after it
        end, last_content, indent = len(lines), idx, None
        for i in range(idx + 1, len(lines)):
            line = lines[i]
            stripped = line.lstrip()
            if line and not line[0].isspace() and not stripped.startswith(("#", "-")):
                end = i
                break
            if stripped and not stripped.startswith("#"):
                last_content = i
                if indent is None and stripped.startswith("- "):
                    indent = line[: len(line) - len(stripped)]
        insert_at = last_content + 1 if last_content < end else end
        new_lines = lines[:insert_at] + _render_entry(entry, indent or "  ") + lines[insert_at:]

    new_text = "\n".join(new_lines) + "\n"
    try:
        data = yaml.safe_load(new_text)
    except yaml.YAMLError as err:
        raise ConfigError(f"devices.yaml wäre ungültig: {err}") from err
    parse_config(data, env)  # raises ConfigError (e.g. duplicate id) -> nothing written
    if not any(d.get("id") == entry["id"] for d in data.get("devices") or []):
        raise ConfigError(
            "Eintrag konnte nicht eingefügt werden – devices.yaml bitte von Hand ergänzen"
        )

    _replace_with_backup(Path(path), old, new_text)


def _replace_with_backup(path: Path, old: str, new_text: str) -> None:
    """Keep the previous version as devices.yaml.bak, then replace the file atomically."""
    path.with_name(path.name + ".bak").write_text(old, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new_text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _find_device(
    lines: list[str], device_id: str
) -> tuple[int | None, int, tuple[int, int] | None, str]:
    """Locate one item of the `devices:` list in the text.

    Returns (line of `devices:`, number of items, (first line, line after) of the item or
    None, indentation of the list items).
    """
    idx = next((i for i, line in enumerate(lines) if _DEVICES_LINE.match(line)), None)
    if idx is None:
        return None, 0, None, "  "
    end, indent, starts = len(lines), None, []
    for i in range(idx + 1, len(lines)):
        line = lines[i]
        stripped = line.lstrip()
        if line and not line[0].isspace() and not stripped.startswith(("#", "-")):
            end = i
            break
        if not stripped or stripped.startswith("#"):
            continue
        current = line[: len(line) - len(stripped)]
        if stripped.startswith("- ") and indent in (None, current):
            indent = current
            starts.append(i)
    for n, start in enumerate(starts):
        stop = starts[n + 1] if n + 1 < len(starts) else end
        # blank lines and comments after the item belong to what follows
        while stop > start + 1 and (
            not lines[stop - 1].strip() or lines[stop - 1].lstrip().startswith("#")
        ):
            stop -= 1
        try:
            item = yaml.safe_load("\n".join(lines[start:stop]))
        except yaml.YAMLError:
            continue
        if (
            isinstance(item, list)
            and len(item) == 1
            and isinstance(item[0], dict)
            and str(item[0].get("id")) == device_id
        ):
            return idx, len(starts), (start, stop), indent or "  "
    return idx, len(starts), None, indent or "  "


def _device_ids(data: Any) -> list[Any]:
    return [d.get("id") for d in (data.get("devices") or [])] if isinstance(data, dict) else []


EDITABLE_DEVICE_KEYS = ("name", "profile", "host", "port", "unit_id", "framer", "enabled")


def update_device(
    path: Path, device_id: str, changes: Mapping[str, Any], env: Mapping[str, str] | None = None
) -> None:
    """Change settings of one device in devices.yaml (web UI).

    Only EDITABLE_DEVICE_KEYS may be changed - never `id` (MQTT topics and HA entities
    hang on it) and never `write_enabled` (that has its own, confirmed way:
    set_write_enabled). The lines of that device are rewritten (comments inside the
    entry are lost), the rest of the file stays as it is. Validated before writing;
    previous version in devices.yaml.bak.
    """
    unknown = sorted(set(changes) - set(EDITABLE_DEVICE_KEYS))
    if unknown:
        raise ConfigError(f"Nicht änderbar: {', '.join(unknown)}")
    _rewrite_device(path, device_id, changes, env)


def set_write_enabled(
    path: Path, device_id: str, enabled: bool, env: Mapping[str, str] | None = None
) -> None:
    """Allow or forbid writing to one device in devices.yaml (web UI, after a warning)."""
    _rewrite_device(path, device_id, {"write_enabled": bool(enabled)}, env)


def _rewrite_device(
    path: Path, device_id: str, changes: Mapping[str, Any], env: Mapping[str, str] | None
) -> None:
    if "host" in changes and not HOST_PATTERN.match(str(changes["host"])):
        raise ConfigError(f"Ungültige Adresse {changes['host']!r} (IP oder Hostname)")
    old = Path(path).read_text(encoding="utf-8")
    lines = old.splitlines()
    _, _, span, indent = _find_device(lines, device_id)
    if span is None:
        raise ConfigError(f"Gerät {device_id!r} steht nicht in devices.yaml")
    entry = {**yaml.safe_load("\n".join(lines[span[0] : span[1]]))[0], **changes}
    new_lines = lines[: span[0]] + _render_entry(entry, indent) + lines[span[1] :]
    new_text = "\n".join(new_lines) + "\n"
    try:
        data = yaml.safe_load(new_text)
        before = yaml.safe_load(old)
    except yaml.YAMLError as err:
        raise ConfigError(f"devices.yaml wäre ungültig: {err}") from err
    parse_config(data, env)  # raises ConfigError -> nothing written
    if _device_ids(data) != _device_ids(before):
        raise ConfigError(
            "Eintrag konnte nicht sicher geändert werden – devices.yaml bitte von Hand ändern"
        )
    _replace_with_backup(Path(path), old, new_text)


def remove_device(path: Path, device_id: str, env: Mapping[str, str] | None = None) -> None:
    """Remove one device from devices.yaml, keeping all other text and comments.

    Only the lines of that list item are cut out. The result is validated before
    writing; on any problem nothing is changed. The previous version is kept as
    devices.yaml.bak.
    """
    old = Path(path).read_text(encoding="utf-8")
    lines = old.splitlines()
    idx, count, span, _ = _find_device(lines, device_id)
    if span is None or idx is None:
        raise ConfigError(f"Gerät {device_id!r} steht nicht in devices.yaml")

    if count == 1:  # last device: keep a valid, empty list
        lines[idx] = lines[idx].replace("devices:", "devices: []", 1)
    new_lines = lines[: span[0]] + lines[span[1] :]
    new_text = "\n".join(new_lines) + "\n"
    try:
        data = yaml.safe_load(new_text)
        before = yaml.safe_load(old)
    except yaml.YAMLError as err:
        raise ConfigError(f"devices.yaml wäre ungültig: {err}") from err
    parse_config(data, env)  # raises ConfigError -> nothing written
    left = [d.get("id") for d in data.get("devices") or []]
    expected = [d.get("id") for d in before.get("devices") or [] if d.get("id") != device_id]
    if left != expected:
        raise ConfigError(
            "Eintrag konnte nicht sicher entfernt werden – devices.yaml bitte von Hand ändern"
        )
    _replace_with_backup(Path(path), old, new_text)
