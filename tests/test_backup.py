"""Backup and restore of devices.yaml and own profiles (web UI)."""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest
import yaml

from modbridge.backup import BackupError, check_backup, make_backup, restore_backup
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR
from tests.test_import_api import DEVICE, with_sync

ENV = {"MQTT_HOST": "core-mosquitto"}
DEVICES = """mqtt:
  host: ${MQTT_HOST}
devices:
  - id: wp
    name: WP
    profile: demo_heatpump
    host: 10.0.0.7
    write_enabled: true
"""


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


def _demo_profile(profile_id="demo_heatpump") -> str:
    text = (BUNDLED_PROFILE_DIR / "demo_heatpump.yaml").read_text(encoding="utf-8")
    return text.replace("id: demo_heatpump", f"id: {profile_id}", 1)


def test_round_trip(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "devices.yaml").write_text(DEVICES, encoding="utf-8")
    (tmp_path / "profiles" / "meine.yaml").write_text(_demo_profile("meine"), encoding="utf-8")
    (tmp_path / "audit.log").write_text("geheim", encoding="utf-8")
    data = make_backup(tmp_path)
    assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == [
        "devices.yaml",
        "profiles/meine.yaml",
    ]

    target = tmp_path / "neu"
    target.mkdir()
    (target / "devices.yaml").write_text("alt", encoding="utf-8")
    info = restore_backup(target, data, ENV)
    assert info["devices"] == ["wp"] and info["profiles"] == ["meine"]
    assert info["write_enabled"] == ["wp"]
    assert (target / "devices.yaml").read_text(encoding="utf-8") == DEVICES
    assert (target / "devices.yaml.bak").read_text(encoding="utf-8") == "alt"
    assert (target / "profiles" / "meine.yaml").exists()


@pytest.mark.parametrize(
    ("files", "msg"),
    [
        ({"../evil.yaml": "x"}, "Unerwartete Datei"),
        ({"profiles/../../x.yaml": "x"}, "Unerwartete Datei"),
        ({"state.json": "{}"}, "Unerwartete Datei"),
        ({"devices.yaml": "mqtt: [kaputt"}, "YAML"),
        ({"devices.yaml": "devices: []"}, "ungültig"),
        ({"profiles/abc.yaml": "profile: {id: abc}"}, "ungültig"),
        ({"profiles/abc.yaml": _demo_profile("xyz")}, "passt nicht"),
        ({}, "leer"),
    ],
)
def test_invalid_backups_change_nothing(tmp_path, files, msg):
    (tmp_path / "devices.yaml").write_text(DEVICES, encoding="utf-8")
    with pytest.raises(BackupError, match=msg):
        restore_backup(tmp_path, _zip(files), ENV)
    assert (tmp_path / "devices.yaml").read_text(encoding="utf-8") == DEVICES
    assert not (tmp_path / "devices.yaml.bak").exists()
    assert not (tmp_path.parent / "evil.yaml").exists()


def test_not_a_zip_and_check_only():
    with pytest.raises(BackupError, match="Zip"):
        check_backup(b"kein zip", ENV)
    info = check_backup(_zip({"devices.yaml": DEVICES}), ENV)
    assert info["devices"] == ["wp"] and info["has_devices_file"]


async def test_backup_routes_and_audit_entry_for_write_enabling(tmp_path, monkeypatch):
    c, _ = await with_sync(tmp_path, monkeypatch)
    async with c:
        await c.post("/api/devices/add", json=DEVICE)
        r = await c.get("/api/backup")
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        assert "modbridge-sicherung-" in r.headers["content-disposition"]
        data = base64.b64encode(r.content).decode()

        before = (tmp_path / "devices.yaml").read_text(encoding="utf-8")
        await c.post("/api/devices/remove", json={"id": "wr"})
        check = (await c.post("/api/backup/restore", json={"data": data})).json()
        assert check["restored"] is False and check["devices"] == ["wr"]
        assert (
            yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))["devices"] == []
        )

        done = (await c.post("/api/backup/restore", json={"data": data, "confirm": True})).json()
        assert done["restored"] is True and done["restart_needed"] is True
        assert (tmp_path / "devices.yaml").read_text(encoding="utf-8") == before

        bad = base64.b64encode(b"kein zip").decode()
        assert (await c.post("/api/backup/restore", json={"data": bad})).status_code == 422


async def test_write_enabling_is_written_to_the_audit_log(tmp_path, monkeypatch):
    import httpx

    from modbridge.safety.write_guard import AuditLog, WriteGuard, WriteLock
    from modbridge.web.app import WebState, create_app
    from tests.test_import_api import DEVICES_TEMPLATE, Sink

    monkeypatch.setenv("MQTT_HOST", "core-mosquitto")
    (tmp_path / "devices.yaml").write_text(DEVICES_TEMPLATE, encoding="utf-8")
    lock = WriteLock(None)
    audit_path = tmp_path / "audit.log"
    state = WebState(
        {},
        WriteGuard({}, lock, AuditLog(audit_path), Sink()),
        lock,
        True,
        audit_path=audit_path,
        config_dir=tmp_path,
        ingress=True,
    )
    transport = httpx.ASGITransport(app=create_app(state), client=("172.30.32.2", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://m") as c:
        await c.post("/api/devices/add", json=DEVICE)
        r = await c.post(
            "/api/devices/write_enabled",
            json={"id": "wr", "enabled": True, "confirm": True},
            headers={"X-Remote-User-Name": "anna"},
        )
        assert r.status_code == 200
        [entry] = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        assert entry["event"] == "write_enabled" and entry["device"] == "wr"
        assert entry["source"] == "web (anna)" and entry["payload"] == "Schreiben freigegeben"
        listed = (await c.get("/api/audit")).json()
        assert listed[0]["event"] == "write_enabled"
    assert yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))["devices"][0][
        "write_enabled"
    ]
