"""Load and validate profiles from one or more directories.

Directories are processed in order; a later directory overrides profiles with the
same `id` from an earlier one (user profiles in /config/profiles override the
bundled library). Files starting with '_' (e.g. _template.yaml) are skipped.
A broken profile is reported in `errors` and does not stop loading the others.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from modbridge.common import format_validation_error
from modbridge.profiles.model import Profile, ProfileFile

log = logging.getLogger(__name__)

# Bundled library: repo checkout by default, overridable (e.g. in the Docker image).
BUNDLED_PROFILE_DIR = Path(
    os.environ.get("MODBRIDGE_PROFILE_DIR") or Path(__file__).resolve().parents[3] / "profiles"
)


class ProfileError(Exception):
    """Profile could not be loaded; message is meant for the user (German)."""


@dataclass
class ProfileLibrary:
    profiles: dict[str, Profile] = field(default_factory=dict)
    sources: dict[str, Path] = field(default_factory=dict)
    errors: dict[Path, str] = field(default_factory=dict)

    def get(self, profile_id: str) -> Profile | None:
        return self.profiles.get(profile_id)


def load_profile_file(path: Path) -> Profile:
    """Load a single profile file; raises ProfileError with a readable message."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as err:
        raise ProfileError(f"{path}: nicht lesbar: {err}") from err
    except yaml.YAMLError as err:
        raise ProfileError(f"{path}: YAML-Fehler: {err}") from err
    try:
        return ProfileFile.model_validate(data).profile
    except ValidationError as err:
        raise ProfileError(f"{path}: Profil ungültig:\n{format_validation_error(err)}") from err


def load_profiles(dirs: list[Path]) -> ProfileLibrary:
    lib = ProfileLibrary()
    for directory in dirs:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.yaml")):
            if path.name.startswith("_"):
                continue
            try:
                profile = load_profile_file(path)
            except ProfileError as err:
                lib.errors[path] = str(err)
                log.error("%s", err)
                continue
            if profile.id in lib.profiles:
                old = lib.sources[profile.id]
                log.info("Profil %r aus %s überschreibt %s", profile.id, path, old)
            lib.profiles[profile.id] = profile
            lib.sources[profile.id] = path
            if profile.todo_points:
                log.warning(
                    "Profil %r: %d Punkt(e) ohne Adresse (TODO) werden übersprungen: %s",
                    profile.id,
                    len(profile.todo_points),
                    ", ".join(p.id for p in profile.todo_points),
                )
    return lib
