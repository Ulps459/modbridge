"""Structure checks for the Home Assistant app folder (addon/) and the build script."""

import tomllib
from pathlib import Path

import pytest
import yaml

import modbridge
from modbridge import addon

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "addon" / "modbridge"


@pytest.fixture(scope="module")
def config():
    return yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8"))


def test_required_keys(config):
    for key in ("name", "version", "slug", "description", "arch"):
        assert config.get(key), key
    assert config["slug"] == "modbridge"
    assert set(config["arch"]) <= {"amd64", "aarch64"}


def test_versions_match(config):
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert isinstance(config["version"], str)  # quoted, not parsed as a number
    assert config["version"] == pyproject["project"]["version"] == modbridge.__version__


def test_ingress_and_no_open_ports(config):
    assert config["ingress"] is True
    assert config["ingress_port"] == addon.INGRESS_PORT
    # web UI only through ingress; the only ports are those of the read-only Modbus
    # proxy, and they are closed until the user sets them under "Netzwerk"
    assert config["ports"] == {f"{p}/tcp": None for p in addon.PROXY_PORTS}
    assert set(config["ports_description"]) == set(config["ports"])
    assert f"{addon.INGRESS_PORT}/tcp" not in config["ports"]
    # prebuilt images from .github/workflows/images.yml, one package per architecture
    assert config["image"] == "ghcr.io/ulps459/modbridge-{arch}"


def test_mqtt_service_and_config_map(config):
    assert "mqtt:want" in config["services"]  # own broker possible via options
    assert {"type": "app_config", "read_only": False} in config["map"]
    assert not any(isinstance(m, str) and "addon_config" in m for m in config["map"])  # deprecated


def test_options_match_schema(config):
    assert set(config["options"]) == set(config["schema"])
    assert config["options"]["dry_run"] is True  # safe default
    assert config["schema"]["log_level"].startswith("list(")


def test_repository_yaml():
    repo = yaml.safe_load((REPO / "repository.yaml").read_text(encoding="utf-8"))
    assert repo["name"]


def test_run_sh():
    raw = (APP / "run.sh").read_bytes()
    assert raw.startswith(b"#!/bin/sh\n")
    assert b"\r\n" not in raw  # CRLF would break the shebang in the Linux container
    assert b"exec modbridge" in raw


def test_dockerfile():
    text = (APP / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in text.splitlines()
    assert "COPY app/src" in text and "COPY app/profiles" in text
    assert "MODBRIDGE_PROFILE_DIR=/app/profiles" in text
    assert 'CMD ["/run.sh"]' in text


def test_docs_present():
    for name in ("DOCS.md", "README.md", "CHANGELOG.md"):
        assert (APP / name).read_text(encoding="utf-8").strip(), name
    assert modbridge.__version__ in (APP / "CHANGELOG.md").read_text(encoding="utf-8")


def test_build_script(tmp_path, monkeypatch):
    import shutil
    import sys

    sys.path.insert(0, str(REPO / "tools"))
    try:
        import build_app
    finally:
        sys.path.pop(0)
    app_copy = tmp_path / "modbridge"
    shutil.copytree(APP, app_copy, ignore=shutil.ignore_patterns("app"))
    counts = build_app.build(app_copy)
    out = app_copy / "app"
    assert counts["src"] > 30 and counts["profiles"] >= 5
    for rel in (
        "pyproject.toml",
        "README.md",
        "src/modbridge/main.py",
        "src/modbridge/web/static/index.html",
        "src/modbridge/modbus/sunspec_models/model_103.json",
        "profiles/kostal_plenticore.yaml",
    ):
        assert (out / rel).is_file(), rel
    assert not list(out.rglob("__pycache__"))
    assert b"\r\n" not in (out / "src/modbridge/main.py").read_bytes()


def test_local_copy_has_no_image(tmp_path):
    """The test copy for the own Home Assistant is built by the Supervisor: it must
    not name an image, and everything else must be the published app folder."""
    import sys

    sys.path.insert(0, str(REPO / "tools"))
    try:
        import build_app
    finally:
        sys.path.pop(0)
    out = build_app.make_local_copy(APP, tmp_path / "modbridge")
    local = yaml.safe_load((out / "config.yaml").read_text(encoding="utf-8"))
    published = yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8"))
    assert "image" not in local
    assert local == {k: v for k, v in published.items() if k != "image"}
    for rel in ("Dockerfile", "run.sh", "app/src/modbridge/main.py", "app/pyproject.toml"):
        assert (out / rel).is_file(), rel
    assert not list(out.rglob("__pycache__"))


def test_build_script_rejects_version_mismatch(tmp_path):
    import shutil
    import sys

    sys.path.insert(0, str(REPO / "tools"))
    try:
        import build_app
    finally:
        sys.path.pop(0)
    app_copy = tmp_path / "modbridge"
    shutil.copytree(APP, app_copy, ignore=shutil.ignore_patterns("app"))
    cfg = app_copy / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace('version: "', 'version: "9'), "utf-8")
    with pytest.raises(SystemExit, match="Version passt nicht"):
        build_app.build(app_copy)


def test_app_folder_matches_the_sources():
    """addon/modbridge/app is a generated copy (tools/build_app.py) and is published:
    a forgotten rebuild would ship old code."""

    def norm(path):
        return path.read_bytes().replace(b"\r\n", b"\n")

    def files(root):
        return {
            p.relative_to(root).as_posix(): p
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        }

    app = APP / "app"
    for name in ("src", "profiles"):
        source, copy = files(REPO / name), files(app / name)
        assert sorted(source) == sorted(copy), f"{name}: python tools/build_app.py ausführen"
        stale = [rel for rel in source if norm(source[rel]) != norm(copy[rel])]
        assert not stale, f"veraltet in addon/modbridge/app/{name}: {stale[:5]}"
    for name in ("pyproject.toml", "README.md"):
        assert norm(REPO / name) == norm(app / name), f"{name}: python tools/build_app.py"
