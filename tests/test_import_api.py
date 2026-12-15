"""Web API: register list import and adding devices."""

import base64

import httpx
import pytest
import yaml

from modbridge.addon import DEVICES_TEMPLATE
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles
from modbridge.safety.write_guard import AuditLog, WriteGuard, WriteLock
from modbridge.web.app import WebState, create_app

CSV = (
    "Bezeichnung;Adresse;Datentyp;Faktor;Einheit;Zugriff;Min;Max\n"
    "Vorlauf;1;S16;0,1;°C;R;;\n"
    "Sollwert;10;S16;0,1;°C;RW;20;55\n"
    "Kaputt;x;U16;;;R;;\n"
).encode()


class Sink:
    def publish_point(self, *a): ...
    def publish_availability(self, *a): ...
    def publish_diag(self, *a): ...

    def publish_sunspec(self, *a): ...


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "core-mosquitto")  # set by the app at runtime
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "devices.yaml").write_text(DEVICES_TEMPLATE, encoding="utf-8")
    clients = []

    async def make(password=None, config_dir=cfg):
        lock = WriteLock(None)
        guard = WriteGuard({}, lock, AuditLog(None), Sink())
        state = WebState({}, guard, lock, True, password=password, config_dir=config_dir)
        transport = httpx.ASGITransport(app=create_app(state), client=("127.0.0.1", 1))
        c = httpx.AsyncClient(transport=transport, base_url="http://m")
        clients.append(c)
        return c

    yield make, cfg
    for c in clients:
        await c.aclose()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


SETTINGS = {
    "profile_id": "meine_wp",
    "manufacturer": "Weider",
    "model": "Test",
    "port": 502,
    "unit_id": 3,
    "address_base": 1,
    "header_row": 0,
}


async def uploaded(c, data=CSV, name="liste.csv"):
    r = await c.post("/api/import/upload", json={"filename": name, "data": b64(data)})
    assert r.status_code == 200, r.text
    return r.json()


async def test_upload_suggests_mapping(api):
    make, _ = api
    c = await make()
    up = await uploaded(c)
    assert up["sheets"] == ["CSV"] and up["header_row"] == 0
    assert up["mapping"]["name"] == 0 and up["mapping"]["address"] == 1
    assert up["mapping"]["min"] == 6 and up["mapping"]["max"] == 7
    assert up["fields"]["address"] == "Adresse"
    assert up["rows"][1][0] == "Vorlauf"


async def test_preview_and_save(api):
    make, cfg = api
    c = await make()
    up = await uploaded(c)
    body = {
        "token": up["token"],
        "sheet": "CSV",
        "settings": {**SETTINGS, "mapping": up["mapping"]},
    }
    pre = (await c.post("/api/import/preview", json=body)).json()
    # the writable point with a factor gets a hint to check its limits
    assert pre["counts"] == {"ok": 1, "hinweis": 1, "fehler": 1}
    assert pre["rows"][2]["status"] == "fehler" and pre["exists"] is False
    assert pre["yaml"].startswith("# Importiert aus „liste.csv“")

    r = await c.post("/api/import/save", json=body)
    assert r.json() == {
        "ok": True,
        "profile": "meine_wp",
        "file": "meine_wp.yaml",
        "points": 2,
        "devices": [],
        "problems": {},
    }
    saved = yaml.safe_load((cfg / "profiles" / "meine_wp.yaml").read_text(encoding="utf-8"))
    points = {p["id"]: p for p in saved["profile"]["points"]}
    assert points["sollwert"]["access"] == "rw" and points["sollwert"]["write"]["max"] == 55
    assert saved["profile"]["defaults"]["unit_id"] == 3

    assert (await c.post("/api/import/save", json=body)).status_code == 409  # exists
    assert (await c.post("/api/import/preview", json=body)).json()["exists"] is True
    assert (await c.post("/api/import/save", json={**body, "overwrite": True})).status_code == 200

    profiles = {p["id"]: p for p in (await c.get("/api/profiles")).json()}
    assert profiles["meine_wp"]["own"] is True and profiles["meine_wp"]["points"] == 2
    assert profiles["kostal_plenticore"]["own"] is False


async def test_upload_xlsx_and_switch_sheet(api):
    import io

    import openpyxl

    make, _ = api
    wb = openpyxl.Workbook()
    wb.active.title = "Info"
    wb.active.append(["nur Text"])
    ws = wb.create_sheet("Register")
    ws.append(["Address", "Name", "Type"])
    ws.append([100, "Power", "S32"])
    buf = io.BytesIO()
    wb.save(buf)
    c = await make()
    up = await uploaded(c, buf.getvalue(), "liste.xlsx")
    assert up["sheets"] == ["Info", "Register"]
    sheet = (
        await c.post("/api/import/sheet", json={"token": up["token"], "sheet": "Register"})
    ).json()
    assert sheet["mapping"]["address"] == 0 and sheet["mapping"]["type"] == 2


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"filename": "a.csv", "data": "%%% kein base64"}, 422),
        ({"filename": "a.pdf", "data": b64(b"x")}, 422),
        ({"filename": "a.csv", "data": "A" * 7_000_000}, 422),
    ],
)
async def test_bad_uploads(api, body, status):
    make, _ = api
    c = await make()
    assert (await c.post("/api/import/upload", json=body)).status_code == status


async def test_unknown_token_and_bad_settings(api):
    make, _ = api
    c = await make()
    r = await c.post(
        "/api/import/preview",
        json={"token": "x", "sheet": "CSV", "settings": {**SETTINGS, "mapping": {}}},
    )
    assert r.status_code == 410
    up = await uploaded(c)
    bad = {**SETTINGS, "profile_id": "../böse", "mapping": up["mapping"]}
    r = await c.post(
        "/api/import/save", json={"token": up["token"], "sheet": "CSV", "settings": bad}
    )
    assert r.status_code == 422


async def test_add_device(api):
    make, cfg = api
    c = await make()
    body = {
        "id": "wr",
        "name": "Wechselrichter",
        "profile": "kostal_plenticore",
        "host": "192.168.20.5",
    }
    r = await c.post("/api/devices/add", json=body)
    assert r.json() == {"ok": True, "restart_needed": True}
    data = yaml.safe_load((cfg / "devices.yaml").read_text(encoding="utf-8"))
    [dev] = data["devices"]
    assert dev["host"] == "192.168.20.5" and dev["write_enabled"] is False
    assert "port" not in dev  # taken from the profile at runtime

    dup = await c.post("/api/devices/add", json=body)
    assert dup.status_code == 422 and "doppelt" in dup.json()["detail"]
    unknown = await c.post("/api/devices/add", json={**body, "id": "x", "profile": "gibts_nicht"})
    assert unknown.status_code == 422
    bad_host = await c.post("/api/devices/add", json={**body, "id": "y", "host": "a b"})
    assert bad_host.status_code == 422


async def test_add_device_without_config_dir(api):
    make, _ = api
    c = await make(config_dir=None)
    r = await c.post(
        "/api/devices/add",
        json={"id": "wr", "name": "W", "profile": "kostal_plenticore", "host": "10.0.0.1"},
    )
    assert r.status_code == 409


async def test_import_needs_login(api):
    make, _ = api
    c = await make(password="geheim")
    assert (await c.get("/api/profiles")).status_code == 401
    assert (
        await c.post("/api/import/upload", json={"filename": "a.csv", "data": b64(CSV)})
    ).status_code == 401
    assert (await c.post("/api/devices/add", json={})).status_code == 401


DEVICE = {"id": "wr", "name": "Wechselrichter", "profile": "kostal_plenticore", "host": "10.0.0.5"}


async def test_remove_device(api):
    make, cfg = api
    c = await make()
    assert (await c.post("/api/devices/add", json=DEVICE)).status_code == 200
    # not running yet (active after a restart) -> listed as inactive, can be removed
    [inactive] = (await c.get("/api/status")).json()["inactive_devices"]
    assert inactive["id"] == "wr" and inactive["enabled"] is True

    r = await c.post("/api/devices/remove", json={"id": "wr"})
    assert r.json() == {"ok": True, "was_active": False}
    assert yaml.safe_load((cfg / "devices.yaml").read_text(encoding="utf-8"))["devices"] == []
    assert (await c.get("/api/status")).json()["inactive_devices"] == []

    again = await c.post("/api/devices/remove", json={"id": "wr"})
    assert again.status_code == 422 and "steht nicht" in again.json()["detail"]
    assert (await c.post("/api/devices/remove", json={"id": "../x"})).status_code == 422


async def test_remove_running_device_stops_it(tmp_path, monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "core-mosquitto")
    (tmp_path / "devices.yaml").write_text(DEVICES_TEMPLATE, encoding="utf-8")
    stopped = []
    lock = WriteLock(None)
    devices = {"wr": object()}  # running device (context is not looked at here)

    async def stop_device(device_id):
        stopped.append(device_id)
        devices.pop(device_id)

    state = WebState(
        devices,
        WriteGuard({}, lock, AuditLog(None), Sink()),
        lock,
        True,
        config_dir=tmp_path,
        remove_device=stop_device,
    )
    transport = httpx.ASGITransport(app=create_app(state), client=("127.0.0.1", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://m") as c:
        assert (await c.post("/api/devices/add", json=DEVICE)).status_code == 200
        r = await c.post("/api/devices/remove", json={"id": "wr"})
    assert r.json() == {"ok": True, "was_active": True}
    assert stopped == ["wr"] and devices == {}


async def test_remove_device_needs_login_and_config_dir(api):
    make, _ = api
    c = await make(password="geheim")
    assert (await c.post("/api/devices/remove", json={"id": "wr"})).status_code == 401
    c = await make(config_dir=None)
    assert (await c.post("/api/devices/remove", json={"id": "wr"})).status_code == 409


async def with_sync(tmp_path, monkeypatch, problem=None):
    """API with a sync callback, as in the running gateway. Returns (client, synced ids)."""
    monkeypatch.setenv("MQTT_HOST", "core-mosquitto")
    (tmp_path / "devices.yaml").write_text(DEVICES_TEMPLATE, encoding="utf-8")
    synced = []

    async def sync(device_id):
        synced.append(device_id)
        return problem

    lock = WriteLock(None)
    state = WebState(
        {},
        WriteGuard({}, lock, AuditLog(None), Sink()),
        lock,
        True,
        config_dir=tmp_path,
        sync_device=sync,
    )
    transport = httpx.ASGITransport(app=create_app(state), client=("127.0.0.1", 1))
    return httpx.AsyncClient(transport=transport, base_url="http://m"), synced


async def test_import_over_existing_profile_reloads_its_devices(tmp_path, monkeypatch):
    c, synced = await with_sync(tmp_path, monkeypatch)
    async with c:
        up = await uploaded(c)
        body = {
            "token": up["token"],
            "sheet": "CSV",
            "settings": {**SETTINGS, "mapping": up["mapping"]},
        }
        assert (await c.post("/api/import/save", json=body)).json()["devices"] == []
        device = {"id": "wp1", "name": "WP", "profile": "meine_wp", "host": "10.0.0.7"}
        assert (await c.post("/api/devices/add", json=device)).status_code == 200
        synced.clear()
        r = await c.post("/api/import/save", json={**body, "overwrite": True})
        assert r.json()["devices"] == ["wp1"] and r.json()["problems"] == {}
        assert synced == ["wp1"]


async def test_add_and_update_take_effect_at_once(tmp_path, monkeypatch):
    c, synced = await with_sync(tmp_path, monkeypatch)
    async with c:
        r = await c.post("/api/devices/add", json=DEVICE)
        assert r.json() == {"ok": True, "restart_needed": False, "problem": None}
        r = await c.post(
            "/api/devices/update",
            json={"id": "wr", "name": "WR Dach", "host": "10.0.0.9", "enabled": False},
        )
        assert r.json() == {"ok": True, "restart_needed": False, "problem": None}
        assert synced == ["wr", "wr"]
        [dev] = yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))["devices"]
        assert dev["name"] == "WR Dach" and dev["host"] == "10.0.0.9" and dev["enabled"] is False
        assert dev["write_enabled"] is False and dev["profile"] == "kostal_plenticore"

        bad = [
            {"id": "wr"},  # nothing to change
            {"id": "wr", "profile": "gibts_nicht"},
            {"id": "wr", "host": "a b"},
            {"id": "wr", "write_enabled": True},  # not an editable field -> nothing to change
            {"id": "x", "name": "Y"},
        ]
        for body in bad:
            assert (await c.post("/api/devices/update", json=body)).status_code == 422, body
        assert synced == ["wr", "wr"]


async def test_problem_of_a_device_is_reported(tmp_path, monkeypatch):
    c, _ = await with_sync(tmp_path, monkeypatch, problem="Profil fehlerhaft")
    async with c:
        r = await c.post("/api/devices/add", json=DEVICE)
        assert r.json()["problem"] == "Profil fehlerhaft"


async def test_edit_points_of_a_bundled_profile(tmp_path, monkeypatch):
    c, synced = await with_sync(tmp_path, monkeypatch)
    url = "/api/profiles/demo_heatpump"
    own_file = tmp_path / "profiles" / "demo_heatpump.yaml"
    async with c:
        await c.post("/api/devices/add", json={**DEVICE, "id": "wp", "profile": "demo_heatpump"})
        synced.clear()
        detail = (await c.get(url)).json()
        assert detail["own"] is False and detail["devices"] == ["wp"]
        points = {p["id"]: p for p in detail["profile"]["points"]}
        soll = points["heiz_sollwert"]
        assert soll["access"] == "rw" and "min" in soll["write"]

        # a device class Home Assistant would reject is refused with a clear message
        r = await c.post(
            f"{url}/points",
            json={"point_id": "aussen_temp", "point": {"device_class": "int16"}},
        )
        assert r.status_code == 422 and "Datentyp" in r.json()["detail"]
        assert not own_file.exists()

        # change: name and scale of a read-only point, max of a writable one
        r = await c.post(
            f"{url}/points",
            json={"point_id": "aussen_temp", "point": {"name": "Außen", "precision": 2}},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {
            "ok": True,
            "copied_from_bundled": True,
            "devices": ["wp"],
            "problems": {},
            "restart_needed": False,
        }
        assert synced == ["wp"] and own_file.exists()
        r = await c.post(
            f"{url}/points",
            json={"point_id": "heiz_sollwert", "point": {"access": "rw", "write": {"max": 50}}},
        )
        assert r.json()["copied_from_bundled"] is False  # own copy exists now
        assert own_file.with_name("demo_heatpump.yaml.bak").exists()

        # add and delete
        new = {"id": "neu", "name": "Neu", "register": "input", "address": 900, "type": "uint16"}
        assert (await c.post(f"{url}/points", json={"point": new})).status_code == 200
        r = await c.post(f"{url}/points", json={"point_id": "betriebsart", "point": None})
        assert r.status_code == 200

        detail = (await c.get(url)).json()
        assert detail["own"] is True
        points = {p["id"]: p for p in detail["profile"]["points"]}
        assert points["aussen_temp"]["name"] == "Außen" and points["aussen_temp"]["precision"] == 2
        assert points["heiz_sollwert"]["write"] == {**soll["write"], "max": 50}
        assert points["neu"]["address"] == 900 and "betriebsart" not in points
        assert "stoerung_bits" in points and points["stoerung_bits"]["bits"]  # untouched

        # the saved file is a valid profile that overrides the bundled one

        lib = load_profiles([BUNDLED_PROFILE_DIR, tmp_path / "profiles"])
        assert lib.sources["demo_heatpump"] == own_file and not lib.errors


@pytest.mark.parametrize(
    ("body", "status", "msg"),
    [
        ({"point_id": "gibts_nicht", "point": {"name": "X"}}, 404, "nicht im Profil"),
        ({"point_id": None, "point": None}, 422, "Weder Punkt"),
        ({"point_id": "aussen_temp", "point": {"id": "anders"}}, 422, "ID eines Punkts"),
        ({"point_id": "aussen_temp", "point": {"address": -1}}, 422, "negativ"),
        ({"point_id": "aussen_temp", "point": {"access": "rw"}}, 422, "nicht schreibbar"),
        ({"point_id": "aussen_temp", "point": {"gibts": "nicht"}}, 422, "Ungültig"),
        (
            {
                "point": {
                    "id": "aussen_temp",
                    "name": "Doppelt",
                    "register": "input",
                    "address": 1,
                    "type": "uint16",
                }
            },
            422,
            "doppelt",
        ),
    ],
)
async def test_invalid_point_changes_write_nothing(tmp_path, monkeypatch, body, status, msg):
    c, synced = await with_sync(tmp_path, monkeypatch)
    async with c:
        r = await c.post("/api/profiles/demo_heatpump/points", json=body)
    assert r.status_code == status and msg in r.json()["detail"], r.text
    assert not (tmp_path / "profiles").exists() and synced == []


async def test_profile_routes_need_login_and_known_profile(api):
    make, _ = api
    c = await make(password="geheim")
    assert (await c.get("/api/profiles/demo_heatpump")).status_code == 401
    assert (await c.post("/api/profiles/demo_heatpump/points", json={})).status_code == 401
    assert (await c.post("/api/devices/update", json={"id": "wr"})).status_code == 401
    c = await make()
    assert (await c.get("/api/profiles/gibts_nicht")).status_code == 404


async def test_export_profile_is_the_file_itself(api):
    make, _ = api
    c = await make()
    r = await c.get("/api/profiles/demo_heatpump/export")
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="demo_heatpump.yaml"'
    assert r.content == (BUNDLED_PROFILE_DIR / "demo_heatpump.yaml").read_bytes()
    assert (await c.get("/api/profiles/gibts_nicht/export")).status_code == 404
    locked = await make(password="geheim")
    assert (await locked.get("/api/profiles/demo_heatpump/export")).status_code == 401
    assert (await locked.post("/api/profiles/upload", json={"data": ""})).status_code == 401


async def test_exported_profile_can_be_taken_over(api):
    make, cfg = api
    c = await make()
    text = (await c.get("/api/profiles/demo_heatpump/export")).text
    shared = text.replace("id: demo_heatpump", "id: wp_vom_kollegen", 1)
    body = {"filename": "wp.yaml", "data": b64(shared.encode())}
    r = await c.post("/api/profiles/upload", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["profile"] == "wp_vom_kollegen" and r.json()["points"] > 0
    target = cfg / "profiles" / "wp_vom_kollegen.yaml"
    assert target.read_text(encoding="utf-8") == shared.replace("\r\n", "\n")  # comments kept
    assert any(
        p["id"] == "wp_vom_kollegen" and p["own"] for p in (await c.get("/api/profiles")).json()
    )

    # same id again: only with "overwrite", the previous file is kept as .bak
    assert (await c.post("/api/profiles/upload", json=body)).status_code == 409
    r = await c.post("/api/profiles/upload", json={**body, "overwrite": True})
    assert r.status_code == 200
    assert target.with_name("wp_vom_kollegen.yaml.bak").exists()

    # a bundled profile is not replaced by accident
    r = await c.post("/api/profiles/upload", json={"data": b64(text.encode())})
    assert r.status_code == 409 and "mitgeliefert" in r.json()["detail"]
    assert not (cfg / "profiles" / "demo_heatpump.yaml").exists()


@pytest.mark.parametrize(
    ("data", "status", "msg"),
    [
        ("kein base64!", 422, "nicht lesbar"),
        (b64(b"\xff\xfe\x00"), 422, "nicht lesbar"),
        (b64(b"a: [1, 2"), 422, "Kein gültiges YAML"),
        (b64(b"devices: []"), 422, "keine Profildatei"),
        (b64(b"profile: {id: x, manufacturer: A, model: B, points: [{id: p}]}"), 422, "Ungültig"),
        (b64(b"profile: {id: ../x, manufacturer: A, model: B}"), 422, "Ungültig"),
    ],
)
async def test_bad_profile_files_write_nothing(api, data, status, msg):
    make, cfg = api
    c = await make()
    r = await c.post("/api/profiles/upload", json={"data": data})
    assert r.status_code == status and msg in r.json()["detail"], r.text
    assert not (cfg / "profiles").exists()


async def test_write_enabled_needs_the_confirmed_warning(tmp_path, monkeypatch):
    c, synced = await with_sync(tmp_path, monkeypatch)

    def flag():
        [dev] = yaml.safe_load((tmp_path / "devices.yaml").read_text(encoding="utf-8"))["devices"]
        return dev["write_enabled"]

    async with c:
        await c.post("/api/devices/add", json=DEVICE)
        synced.clear()
        url = "/api/devices/write_enabled"
        r = await c.post(url, json={"id": "wr", "enabled": True})
        assert r.status_code == 422 and "Bestätigung" in r.json()["detail"]
        assert flag() is False and synced == []

        r = await c.post(url, json={"id": "wr", "enabled": True, "confirm": True})
        assert r.json() == {"ok": True, "restart_needed": False, "problem": None}
        assert flag() is True and synced == ["wr"]

        r = await c.post(url, json={"id": "wr", "enabled": False})  # no question to lock
        assert r.status_code == 200 and flag() is False and synced == ["wr", "wr"]

        r = await c.post(url, json={"id": "gibts_nicht", "enabled": False})
        assert r.status_code == 422


async def test_edit_option_texts_and_bits(tmp_path, monkeypatch):
    """Option texts and bits of a point can be set in the web UI (JSON has text keys)."""
    c, _ = await with_sync(tmp_path, monkeypatch)
    url = "/api/profiles/demo_heatpump/points"
    own_file = tmp_path / "profiles" / "demo_heatpump.yaml"

    def saved(point_id):
        data = yaml.safe_load(own_file.read_text(encoding="utf-8"))
        return next(pt for pt in data["profile"]["points"] if pt["id"] == point_id)

    async with c:
        new = {
            "id": "modus",
            "name": "Modus",
            "register": "holding",
            "address": 900,
            "type": "uint16",
            "access": "rw",
            "options": {"0": "Off", "1": "Man. On", "2": "Auto"},
            "write": {"min": None, "max": None, "allowed": [0, 1, 2]},
        }
        r = await c.post(url, json={"point_id": None, "point": new})
        assert r.status_code == 200, r.text
        point = saved("modus")
        assert point["options"] == {0: "Off", 1: "Man. On", 2: "Auto"}
        assert point["write"] == {"allowed": [0, 1, 2]}

        # remove one text, then all of them
        change = {"options": {"0": "Off", "2": "Auto"}, "write": {"allowed": [0, 2]}}
        assert (await c.post(url, json={"point_id": "modus", "point": change})).status_code == 200
        assert saved("modus")["options"] == {0: "Off", 2: "Auto"}
        change = {"options": None, "write": {"allowed": None, "min": 0, "max": 2}}
        assert (await c.post(url, json={"point_id": "modus", "point": change})).status_code == 200
        assert "options" not in saved("modus") and saved("modus")["write"] == {"min": 0, "max": 2}

        bits = {
            "id": "meldungen",
            "name": "Meldungen",
            "register": "holding",
            "address": 901,
            "type": "bitfield",
            "bits": {
                "0": {"id": "pumpe_laeuft", "name": "Pumpe läuft", "device_class": "running"},
                "3": {"id": "filter", "name": "Filter", "device_class": None},
            },
        }
        r = await c.post(url, json={"point_id": None, "point": bits})
        assert r.status_code == 200, r.text
        assert saved("meldungen")["bits"] == {
            0: {"id": "pumpe_laeuft", "name": "Pumpe läuft", "device_class": "running"},
            3: {"id": "filter", "name": "Filter"},
        }
        r = await c.post(
            url, json={"point_id": "meldungen", "point": {"bits": {"16": {"id": "x", "name": "X"}}}}
        )
        assert r.status_code == 422 and "außerhalb" in r.json()["detail"]


async def test_create_empty_profile_and_add_a_point(api):
    make, cfg = api
    locked = await make(password="geheim")
    assert (await locked.post("/api/profiles/create", json={})).status_code == 401

    c = await make()
    body = {"id": "mein_zaehler", "manufacturer": "Acme", "model": "Z1", "unit_id": 5}
    r = await c.post("/api/profiles/create", json={**body, "address_base": 1})
    assert r.status_code == 200, r.text
    data = yaml.safe_load((cfg / "profiles" / "mein_zaehler.yaml").read_text(encoding="utf-8"))
    assert data["profile"]["points"] == []
    assert data["profile"]["defaults"] == {
        "port": 502,
        "unit_id": 5,
        "address_base": 1,
        "byte_order": "big",
        "word_order": "big",
    }
    listed = {p["id"]: p for p in (await c.get("/api/profiles")).json()}
    assert listed["mein_zaehler"]["own"] and listed["mein_zaehler"]["points"] == 0

    # neither an own nor a bundled profile is replaced
    assert (await c.post("/api/profiles/create", json=body)).status_code == 409
    r = await c.post("/api/profiles/create", json={**body, "id": "kostal_ksem"})
    assert r.status_code == 409 and "mitgeliefert" in r.json()["detail"]
    assert (
        await c.post("/api/profiles/create", json={**body, "id": "Mit Leerzeichen"})
    ).status_code == 422
    assert (
        await c.post("/api/profiles/create", json={**body, "id": "x", "address_base": 2})
    ).status_code == 422

    # the points are added afterwards, one by one
    point = {
        "id": "leistung",
        "name": "Leistung",
        "register": "holding",
        "address": 101,
        "type": "int16",
    }
    r = await c.post("/api/profiles/mein_zaehler/points", json={"point": point})
    assert r.status_code == 200, r.text
    lib = load_profiles([BUNDLED_PROFILE_DIR, cfg / "profiles"])
    assert [p.id for p in lib.profiles["mein_zaehler"].points] == ["leistung"]


async def test_create_empty_profile_needs_a_config_dir(api):
    make, _ = api
    c = await make(config_dir=None)
    body = {"id": "ohne_ordner", "manufacturer": "Acme", "model": "Z1"}
    assert (await c.post("/api/profiles/create", json=body)).status_code == 409


async def test_address_base_of_a_profile_can_be_changed(api):
    make, cfg = api
    c = await make()
    body = {"id": "zaehlung", "manufacturer": "Acme", "model": "Z1"}
    assert (await c.post("/api/profiles/create", json=body)).status_code == 200
    point = {"id": "p", "name": "P", "register": "holding", "address": 0, "type": "uint16"}
    assert (await c.post("/api/profiles/zaehlung/points", json={"point": point})).status_code == 200

    # address 0 cannot be a register counted from 1
    r = await c.post("/api/profiles/zaehlung/address_base", json={"address_base": 1})
    assert r.status_code == 422
    assert (
        await c.post("/api/profiles/zaehlung/address_base", json={"address_base": 2})
    ).status_code == 422

    point["address"] = 101
    await c.post("/api/profiles/zaehlung/points", json={"point_id": "p", "point": point})
    r = await c.post("/api/profiles/zaehlung/address_base", json={"address_base": 1})
    assert r.status_code == 200 and r.json()["copied_from_bundled"] is False
    lib = load_profiles([BUNDLED_PROFILE_DIR, cfg / "profiles"])
    assert lib.profiles["zaehlung"].defaults.address_base == 1
    assert lib.profiles["zaehlung"].points[0].protocol_address(1) == 100
    assert (cfg / "profiles" / "zaehlung.yaml.bak").exists()

    # a bundled profile is copied, never changed in place
    r = await c.post("/api/profiles/demo_heatpump/address_base", json={"address_base": 0})
    assert r.status_code == 200 and r.json()["copied_from_bundled"] is True
    assert (cfg / "profiles" / "demo_heatpump.yaml").exists()
    assert (
        await c.post("/api/profiles/gibt_es_nicht/address_base", json={"address_base": 0})
    ).status_code == 404


async def test_import_probe_reads_the_list_from_a_device_before_saving(api, simulator):
    """Live check of the import: the list as set up right now, read only, nothing saved."""
    make, cfg = api
    _, port = simulator
    c = await make()
    data = "Name;Adresse;Typ;Faktor;Einheit\nVorlauf;1;int16;0,1;°C\nRuecklauf;2;int16;0,1;°C\n"
    up = await uploaded(c, data.encode())
    settings = {
        **SETTINGS,
        "address_base": 0,
        "default_register": "input",
        "mapping": up["mapping"],
    }
    body = {
        "token": up["token"],
        "sheet": "CSV",
        "settings": settings,
        "host": "127.0.0.1",
        "port": port,
        "unit_id": 1,
    }
    r = await c.post("/api/import/probe", json=body)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["address_base"] == 0 and [row["address"] for row in res["rows"]] == [1, 2]
    first = res["rows"][0]
    assert [cell["shift"] for cell in first["cells"]] == [-1, 0, 1]
    assert first["cells"][1]["text"].endswith("°C")
    assert not (cfg / "profiles" / "meine_wp.yaml").exists()  # nothing was saved

    # the other way of counting moves every read by one address
    counted = {**body, "settings": {**settings, "address_base": 1}}
    shifted = (await c.post("/api/import/probe", json=counted)).json()
    assert shifted["rows"][0]["cells"][1]["address"] == 0

    r = await c.post("/api/import/probe", json={**body, "port": 1})
    assert r.status_code == 502 and "Keine Verbindung" in r.json()["detail"]
    # a list without a usable profile: the reason instead of a read
    broken = {**body, "settings": {**settings, "mapping": {}}}
    assert (await c.post("/api/import/probe", json=broken)).status_code == 422
