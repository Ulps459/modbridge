"""Diagnostics download for bug reports: state and setup with sensitive data redacted.

Redacted are addresses (host names, IP and MAC addresses), names given by the user,
user names, passwords and tokens. Measured values are not part of the file at all, so
serial numbers read from a device cannot leak. Register addresses and profile contents
stay readable - they are what a bug report needs.
"""

from __future__ import annotations

import platform
import re
from pathlib import Path
from typing import Any

import yaml

from modbridge import __version__
from modbridge.profiles.loader import ProfileLibrary

REDACTED = "**REDACTED**"
# keys whose value is always replaced, wherever they appear
SENSITIVE_KEYS = frozenset(
    {
        "host",
        "name",
        "username",
        "user",
        "password",
        "token",
        "secret",
        "client_id",
        "serial_number",
    }
)
PROFILE_KEYS = SENSITIVE_KEYS - {"name"}
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]|\.\d)")
_MAC = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")

NOTE = (
    "Diagnose für Fehlermeldungen. Adressen, Namen, Benutzer und Passwörter sind "
    "geschwärzt, Messwerte sind nicht enthalten. Vor dem Weitergeben trotzdem durchsehen."
)


def scrub(text: str, hosts: frozenset[str] = frozenset()) -> str:
    """Remove known host names and everything that looks like an IP or MAC address."""
    for host in sorted(hosts, key=len, reverse=True):
        if host:
            text = text.replace(host, REDACTED)
    return _MAC.sub(REDACTED, _IPV4.sub(REDACTED, text))


def redact(
    value: Any,
    hosts: frozenset[str] = frozenset(),
    keys: frozenset[str] = SENSITIVE_KEYS,
) -> Any:
    """Copy of `value` without sensitive data: values of `keys`, addresses in all texts."""
    if isinstance(value, dict):
        return {
            scrub(key, hosts) if isinstance(key, str) else key: (
                REDACTED
                if str(key).lower() in keys and item is not None
                else redact(item, hosts, keys)
            )
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(item, hosts, keys) for item in value]
    if isinstance(value, str):
        return scrub(value, hosts)
    return value


def _hosts(value: Any) -> set[str]:
    """All values stored under the key `host` anywhere in `value`."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "host" and isinstance(item, str):
                found.add(item)
            else:
                found |= _hosts(item)
    elif isinstance(value, list):
        for item in value:
            found |= _hosts(item)
    return found


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        return {"error": f"{type(err).__name__}: {err}"}


def _profiles(library: ProfileLibrary | None, config_dir: Path | None) -> list[dict[str, Any]]:
    if library is None:
        return []
    own_dir = (config_dir / "profiles").resolve() if config_dir is not None else None
    result = []
    for profile_id, profile in sorted(library.profiles.items()):
        source = library.sources.get(profile_id)
        own = own_dir is not None and source is not None and source.resolve().parent == own_dir
        entry: dict[str, Any] = {
            "id": profile_id,
            "manufacturer": profile.manufacturer,
            "model": profile.model,
            "version": profile.version,
            "own": own,
            "points": len(profile.points),
            "todo_points": len(profile.todo_points),
            "writable_points": sum(1 for p in profile.points if p.is_writable),
        }
        if own and source is not None:
            entry["content"] = _read_yaml(source)  # own profiles: the report needs the registers
        result.append(entry)
    return result


def build_diagnostics(
    status: dict[str, Any],
    config_dir: Path | None,
    library: ProfileLibrary | None,
    ingress: bool,
) -> dict[str, Any]:
    """`status` is the answer of /api/status (devices with their state)."""
    devices_yaml = _read_yaml(config_dir / "devices.yaml") if config_dir is not None else None
    hosts = _hosts(devices_yaml) | _hosts(status)
    known = frozenset(h for h in hosts if len(h) >= 4)  # do not blank out fragments like "a"
    errors = [str(e) for e in (library.errors.values() if library else [])]
    return {
        "note": NOTE,
        "modbridge": {
            "version": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "ingress": ingress,
        },
        "status": redact(status, known),
        "devices_yaml": redact(devices_yaml, known),
        # names of points and models are what a report needs: only addresses are removed
        "profiles": redact(_profiles(library, config_dir), known, PROFILE_KEYS),
        "profile_errors": redact(errors, known),
    }
