"""Backup and restore of the user's configuration: devices.yaml and own profiles.

A backup is a zip file with `devices.yaml` and `profiles/<id>.yaml`. Nothing else is
ever written on restore: every entry name is checked against that pattern, sizes are
limited (zip bombs), and all files are validated before the first one is replaced.
Previous versions are kept as `<name>.bak`. audit.log and state.json are not part of it.
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from modbridge.common import format_validation_error
from modbridge.config import ConfigError, parse_config
from modbridge.profiles.model import ProfileFile

MAX_BACKUP_BYTES = 5_000_000
MAX_UNPACKED_BYTES = 20_000_000
MAX_ENTRIES = 300
_PROFILE_ENTRY = re.compile(r"^profiles/([a-z0-9_]{1,60})\.yaml$")


class BackupError(ValueError):
    """Backup cannot be read or is invalid; message is meant for the user (German)."""


def make_backup(config_dir: Path) -> bytes:
    """Zip with devices.yaml and all own profiles of `config_dir`."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        devices = config_dir / "devices.yaml"
        if devices.is_file():
            zf.writestr("devices.yaml", devices.read_bytes())
        profile_dir = config_dir / "profiles"
        if profile_dir.is_dir():
            for path in sorted(profile_dir.glob("*.yaml")):
                if _PROFILE_ENTRY.match(f"profiles/{path.name}"):
                    zf.writestr(f"profiles/{path.name}", path.read_bytes())
    return buf.getvalue()


def _read_entries(data: bytes) -> dict[str, str]:
    if len(data) > MAX_BACKUP_BYTES:
        raise BackupError("Sicherung zu groß (höchstens 5 MB)")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise BackupError("Das ist keine modbridge-Sicherung (keine Zip-Datei)") from err
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRIES:
            raise BackupError("Sicherung enthält zu viele Dateien")
        if sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
            raise BackupError("Sicherung ist entpackt zu groß")
        entries: dict[str, str] = {}
        for info in infos:
            name = info.filename
            if name != "devices.yaml" and not _PROFILE_ENTRY.match(name):
                raise BackupError(f"Unerwartete Datei in der Sicherung: {name[:80]!r}")
            try:
                entries[name] = zf.read(info).decode("utf-8-sig")
            except (UnicodeDecodeError, zipfile.BadZipFile, OSError) as err:
                raise BackupError(f"{name}: nicht lesbar") from err
    if not entries:
        raise BackupError("Die Sicherung ist leer")
    return entries


def check_backup(data: bytes, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Validate a backup without writing anything. Returns what it contains."""
    entries = _read_entries(data)
    profiles: list[str] = []
    for name, text in sorted(entries.items()):
        m = _PROFILE_ENTRY.match(name)
        if not m:
            continue
        try:
            profile = ProfileFile.model_validate(yaml.safe_load(text)).profile
        except yaml.YAMLError as err:
            raise BackupError(f"{name}: kein gültiges YAML: {err}") from err
        except ValidationError as err:
            raise BackupError(f"{name} ist ungültig:\n" + format_validation_error(err)) from err
        if profile.id != m.group(1):
            raise BackupError(f"{name}: Dateiname passt nicht zur Profil-ID {profile.id!r}")
        profiles.append(profile.id)
    devices: list[str] = []
    write_enabled: list[str] = []
    if "devices.yaml" in entries:
        try:
            parsed = yaml.safe_load(entries["devices.yaml"])
            cfg = parse_config(parsed, os.environ if env is None else env)
        except yaml.YAMLError as err:
            raise BackupError(f"devices.yaml: kein gültiges YAML: {err}") from err
        except ConfigError as err:
            raise BackupError(str(err)) from err
        devices = [d.id for d in cfg.devices]
        write_enabled = [d.id for d in cfg.devices if d.write_enabled]
    return {
        "devices": devices,
        "profiles": profiles,
        "write_enabled": write_enabled,
        "has_devices_file": "devices.yaml" in entries,
        "_entries": entries,
    }


def restore_backup(
    config_dir: Path, data: bytes, env: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """Validate everything, then replace devices.yaml and the profiles of the backup.

    Profiles that are not in the backup stay as they are. Previous versions -> `.bak`.
    """
    info = check_backup(data, env)
    entries: dict[str, str] = info.pop("_entries")
    (config_dir / "profiles").mkdir(parents=True, exist_ok=True)
    for name, text in entries.items():
        target = config_dir / name  # name is "devices.yaml" or "profiles/<slug>.yaml"
        if target.is_file():
            target.with_name(target.name + ".bak").write_bytes(target.read_bytes())
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
    return info
