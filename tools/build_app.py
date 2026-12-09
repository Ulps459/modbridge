"""Prepare the Home Assistant app folder (addon/modbridge/).

The image is built only from the app folder, so the source code and the device library
are copied into addon/modbridge/app/ (regenerated on every run and checked in). Checks
that the app version in config.yaml matches pyproject.toml.

    python tools/build_app.py              # prepare addon/modbridge/
    python tools/build_app.py --local      # additionally create dist/local/modbridge/
    python tools/build_app.py --zip        # additionally create dist/modbridge-app-<ver>.zip

addon/modbridge/config.yaml names prebuilt images (`image:`), so Home Assistant pulls
them instead of building. For testing without GitHub, `--local` writes a copy without
that line: copy dist/local/modbridge to the HA share "addons" and the Supervisor builds
it from the Dockerfile.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
APP_DIR = REPO / "addon" / "modbridge"
TEXT_SUFFIXES = {
    ".py",
    ".yaml",
    ".yml",
    ".json",
    ".md",
    ".toml",
    ".html",
    ".js",
    ".css",
    ".sh",
    ".txt",
}
SKIP = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def project_version() -> str:
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def app_version(app_dir: Path = APP_DIR) -> str:
    return str(yaml.safe_load((app_dir / "config.yaml").read_text(encoding="utf-8"))["version"])


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix in TEXT_SUFFIXES or src.name in ("LICENSE", "Dockerfile"):
        # LF line endings: the image is Linux, a CRLF shebang would not start
        text = src.read_text(encoding="utf-8").replace("\r\n", "\n")
        dst.write_text(text, encoding="utf-8", newline="\n")
    else:
        shutil.copy2(src, dst)


def _copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in SKIP for part in rel.parts) or path.suffix == ".pyc" or path.is_dir():
            continue
        _copy_file(path, dst / rel)
        count += 1
    return count


def build(app_dir: Path = APP_DIR) -> dict[str, int]:
    """Fill app_dir/app with source, profiles and metadata. Returns file counts."""
    version, in_app = project_version(), app_version(app_dir)
    if version != in_app:
        raise SystemExit(
            f"Version passt nicht: pyproject.toml {version} ≠ {app_dir / 'config.yaml'} {in_app}"
        )
    target = app_dir / "app"
    if target.exists():
        shutil.rmtree(target)
    counts = {
        "src": _copy_tree(REPO / "src", target / "src"),
        "profiles": _copy_tree(REPO / "profiles", target / "profiles"),
    }
    for name in ("pyproject.toml", "README.md"):
        _copy_file(REPO / name, target / name)
    for name in ("run.sh", "apparmor.txt"):  # own files of the app folder: enforce LF as well
        _copy_file(app_dir / name, app_dir / name)
    return counts


def make_local_copy(app_dir: Path = APP_DIR, out: Path | None = None) -> Path:
    """Copy of the app folder without `image:`, so the Supervisor builds it itself."""
    out = out or REPO / "dist" / "local" / "modbridge"
    if out.exists():
        shutil.rmtree(out)
    _copy_tree(app_dir, out)
    config = out / "config.yaml"
    lines = config.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.startswith("image:")]
    if len(kept) != len(lines) - 1:
        raise SystemExit(f"{app_dir / 'config.yaml'}: genau eine Zeile 'image:' erwartet")
    config.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
    return out


def make_zip(app_dir: Path = APP_DIR) -> Path:
    out = REPO / "dist" / f"modbridge-app-{app_version(app_dir)}.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(app_dir.rglob("*")):
            if path.is_file() and not any(p in SKIP for p in path.parts):
                zf.write(path, Path("modbridge") / path.relative_to(app_dir))
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="HA-App-Ordner vorbereiten")
    parser.add_argument("--zip", action="store_true", help="zusätzlich ZIP in dist/ erzeugen")
    parser.add_argument(
        "--local",
        action="store_true",
        help="zusätzlich Testkopie ohne 'image:' in dist/local/modbridge erzeugen",
    )
    args = parser.parse_args(argv)
    counts = build()
    print(
        f"App {app_version()} vorbereitet: {counts['src']} Code-Dateien, "
        f"{counts['profiles']} Profil-Dateien in {APP_DIR / 'app'}"
    )
    if args.zip:
        print(f"ZIP: {make_zip()}")
    if args.local:
        print(f"Testkopie (baut Home Assistant selbst): {make_local_copy()}")
        print("Nächster Schritt: diesen Ordner auf die HA-Freigabe 'addons' kopieren.")
    else:
        print(
            "Zum Testen auf dem eigenen Home Assistant: mit --local eine Kopie ohne "
            "'image:' erzeugen."
        )


if __name__ == "__main__":
    sys.exit(main())
