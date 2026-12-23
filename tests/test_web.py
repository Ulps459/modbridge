"""Web UI / API tests against the local simulator (real guard, client and poller)."""

import asyncio
import json
import logging
import re

import httpx
import pytest

from modbridge.config import DeviceConfig
from modbridge.modbus.client import DeviceClient
from modbridge.modbus.poller import DevicePoller
from modbridge.profiles.model import RegisterType
from modbridge.safety.write_guard import AuditLog, DeviceContext, WriteGuard, WriteLock
from modbridge.web.app import SESSION_COOKIE, WebState, create_app, serve_web
from modbridge.web.explorer import decode_table
from tests.conftest import free_port

INTERVALS = {"fast": 1, "normal": 1, "slow": 1}


class Sink:
    def publish_point(self, *a):
        pass

    def publish_availability(self, *a):
        pass

    def publish_diag(self, *a):
        pass

    def publish_sunspec(self, *a):
        pass


@pytest.fixture
async def web(simulator, demo_profile, tmp_path):
    """Factory: (state, client) with device 'wp' on the simulator, write_enabled, real writes."""
    sim, port = simulator
    opened = []

    async def make(
        password=None, client_ip="127.0.0.1", devices=True, dry_run=False, ingress=False
    ):
        cfg = DeviceConfig(
            id="wp",
            name="Demo-WP",
            profile="demo_heatpump",
            host="127.0.0.1",
            port=port,
            write_enabled=True,
        )
        dclient = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
        poller = DevicePoller("wp", demo_profile, dclient, INTERVALS, Sink())
        await dclient.connect()
        for c in poller.plan:
            await poller.poll(c)
        opened.append(dclient)
        contexts = {"wp": DeviceContext(cfg, demo_profile, dclient, poller)} if devices else {}
        lock = WriteLock(tmp_path / "state.json")
        audit = AuditLog(tmp_path / "audit.log")
        guard = WriteGuard(contexts, lock, audit, Sink(), dry_run=dry_run)
        state = WebState(
            contexts,
            guard,
            lock,
            dry_run,
            audit_path=tmp_path / "audit.log",
            password=password,
            mqtt_connected=lambda: True,
            ingress=ingress,
        )
        transport = httpx.ASGITransport(app=create_app(state), client=(client_ip, 12345))
        http = httpx.AsyncClient(transport=transport, base_url="http://modbridge")
        opened.append(http)
        return state, http

    yield sim, port, make
    for o in opened:
        if isinstance(o, httpx.AsyncClient):
            await o.aclose()
        else:
            await o.close()


async def post(http, url, body=None):
    return await http.post(url, json=body if body is not None else {})


# --- access control -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ip", "status"),
    [("127.0.0.1", 200), ("192.168.1.20", 200), ("10.0.0.5", 200), ("8.8.8.8", 403)],
)
async def test_lan_only(web, ip, status):
    _, _, make = web
    _, http = await make(client_ip=ip)
    assert (await http.get("/api/status")).status_code == status


async def test_no_password_no_login(web):
    _, _, make = web
    _, http = await make()
    r = await http.get("/api/session")
    assert r.json() == {"password_required": False, "logged_in": True}
    assert (await http.get("/api/status")).status_code == 200


async def test_password_login_flow(web):
    _, _, make = web
    _, http = await make(password="geheim")
    assert (await http.get("/api/status")).status_code == 401
    assert (await post(http, "/api/login", {"password": "falsch"})).status_code == 401
    r = await post(http, "/api/login", {"password": "geheim"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert (await http.get("/api/status")).status_code == 200
    await post(http, "/api/logout")
    http.cookies.clear()
    assert (await http.get("/api/status")).status_code == 401


async def test_forged_and_expired_session(web):
    _, _, make = web
    state, http = await make(password="geheim")
    http.cookies.set(SESSION_COOKIE, "9999999999.deadbeef")
    assert (await http.get("/api/status")).status_code == 401
    import hashlib
    import hmac

    expired = "1000"
    sig = hmac.new(state.secret, expired.encode(), hashlib.sha256).hexdigest()
    http.cookies.set(SESSION_COOKIE, f"{expired}.{sig}")
    assert (await http.get("/api/status")).status_code == 401


async def test_writes_need_login(web):
    sim, _, make = web
    _, http = await make(password="geheim")
    r = await post(http, "/api/devices/wp/points/heiz_sollwert/write", {"value": "40"})
    assert r.status_code == 401
    assert (await post(http, "/api/write_lock", {"active": False})).status_code == 401
    assert sim.values["heiz_sollwert"] == 37.5


async def test_form_posts_rejected(web):
    """Cross-site form posts cannot send JSON -> rejected before anything happens."""
    sim, _, make = web
    _, http = await make()
    r = await http.post("/api/devices/wp/points/heiz_sollwert/write", data={"value": "40"})
    assert r.status_code == 415
    assert sim.values["heiz_sollwert"] == 37.5


# --- pages ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/device",
        "/explorer",
        "/scanner",
        "/import",
        "/audit",
        "/login",
        "/help",
        "/setup",
        "/settings",
    ],
)
async def test_pages(web, path):
    _, _, make = web
    _, http = await make(password="geheim")  # pages carry no data -> no login needed
    r = await http.get(path)
    assert r.status_code == 200 and "<html" in r.text and 'lang="de"' in r.text


async def test_static_assets(web):
    _, _, make = web
    _, http = await make()
    for f in (
        "app.js",
        "lang-en.js",
        "lang-en-server.js",
        "app.css",
        "overview.js",
        "device.js",
        "explorer.js",
        "audit.js",
        "login.js",
        "help.js",
        "setup.js",
        "settings.js",
        "logo.svg",
    ):
        assert (await http.get(f"/static/{f}")).status_code == 200, f


async def test_no_innerhtml_in_scripts():
    """All dynamic text is set via textContent - guards against HTML injection via profiles."""
    import re

    from modbridge.web.app import STATIC_DIR

    unsafe = re.compile(r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write")
    scripts = list(STATIC_DIR.glob("*.js"))
    assert len(scripts) >= 6
    for js in scripts:
        assert not unsafe.search(js.read_text(encoding="utf-8")), js.name


# --- status / device ------------------------------------------------------------------


async def test_status(web):
    _, _, make = web
    _, http = await make()
    st = (await http.get("/api/status")).json()
    assert st["dry_run"] is False and st["write_lock"] is False and st["mqtt_connected"] is True
    [dev] = st["devices"]
    assert dev["id"] == "wp" and dev["online"] is True and dev["write_enabled"] is True
    assert dev["todo_points"] == 1


async def test_device_points(web):
    _, _, make = web
    _, http = await make()
    dev = (await http.get("/api/devices/wp")).json()
    points = {p["id"]: p for p in dev["points"]}
    assert points["heiz_sollwert"]["display"] == "37.5"
    assert points["heiz_sollwert"]["write"] == {
        "min": 20.0,
        "max": 55.0,
        "allowed": None,
        "confirm": False,
        "rate_limit": 30.0,
        "step": 0.1,
        "length": None,
    }
    assert points["betriebsart"]["display"] == "Aus"
    assert [o["label"] for o in points["betriebsart"]["options"]][:2] == ["Aus", "Automatik"]
    assert points["evu_sperre"]["write"]["confirm"] is True
    assert points["firmware"]["access"] == "r" and "write" not in points["firmware"]
    bits = {b["id"]: b for b in points["stoerung_bits"]["bits"]}
    assert bits["hd_stoerung"]["problem"] is True and bits["durchfluss_ok"]["value"] is True
    assert points["verdichter_drehzahl"]["todo"] is True
    assert (await http.get("/api/devices/nope")).status_code == 404


# --- writing --------------------------------------------------------------------------


async def test_write_via_web(web, tmp_path):
    sim, _, make = web
    _, http = await make()
    r = (await post(http, "/api/devices/wp/points/heiz_sollwert/write", {"value": "42.5"})).json()
    assert r["ok"] is True and r["value"] == 42.5
    assert sim.values["heiz_sollwert"] == 42.5
    audit = [json.loads(x) for x in (tmp_path / "audit.log").read_text("utf-8").splitlines()]
    assert audit[-1]["source"] == "web"


async def test_write_rejected_via_web(web):
    sim, _, make = web
    _, http = await make()
    r = (await post(http, "/api/devices/wp/points/heiz_sollwert/write", {"value": 90})).json()
    assert r["ok"] is False and "außerhalb" in r["error"]
    assert sim.values["heiz_sollwert"] == 37.5


async def test_confirm_point_via_web(web):
    sim, _, make = web
    _, http = await make()
    url = "/api/devices/wp/points/evu_sperre/write"
    r = (await post(http, url, {"value": "ON"})).json()
    assert r["pending"] is True and sim.values["evu_sperre"] is False
    r = (await post(http, url, {"value": "ON", "confirmed": True})).json()
    assert r["ok"] is True and sim.values["evu_sperre"] is True


async def test_pending_approve_and_reject(web):
    sim, _, make = web
    state, http = await make()
    pid = (await state.guard.write("wp", "evu_sperre", "ON", source="mqtt")).pending_id
    [item] = (await http.get("/api/pending")).json()
    assert item["id"] == pid and item["point_name"] == "EVU-Sperre" and item["expires_in"] > 290
    r = (await post(http, f"/api/pending/{pid}/approve")).json()
    assert r["ok"] is True and sim.values["evu_sperre"] is True

    pid = (await state.guard.write("wp", "evu_sperre", "OFF", source="mqtt")).pending_id
    r = (await post(http, f"/api/pending/{pid}/reject")).json()
    assert r["ok"] is False and "verweigert" in r["error"]
    assert sim.values["evu_sperre"] is True
    assert (await http.get("/api/pending")).json() == []


async def test_write_lock_via_web(web, tmp_path):
    _, _, make = web
    state, http = await make()
    assert (await post(http, "/api/write_lock", {"active": True})).json() == {"write_lock": True}
    r = (await post(http, "/api/devices/wp/points/heiz_sollwert/write", {"value": "40"})).json()
    assert r["ok"] is False and "Schreibschutz" in r["error"]
    assert json.loads((tmp_path / "state.json").read_text())["write_lock"] is True
    await post(http, "/api/write_lock", {"active": False})
    assert state.lock.active is False


async def test_dry_run_via_web(web):
    sim, _, make = web
    _, http = await make(dry_run=True)
    r = (await post(http, "/api/devices/wp/points/heiz_sollwert/write", {"value": "40"})).json()
    assert r["ok"] is True and r["dry_run"] is True
    assert sim.values["heiz_sollwert"] == 37.5


# --- explorer -------------------------------------------------------------------------


async def test_explorer_uses_device_connection(web):
    _, port, make = web
    _, http = await make()
    body = {
        "host": "127.0.0.1",
        "port": port,
        "unit_id": 1,
        "register": "holding",
        "start": 100,
        "count": 4,
    }
    r = (await post(http, "/api/explorer/read", body)).json()
    assert r["device"] == "wp"
    assert [row["address"] for row in r["rows"]] == [100, 101, 102, 103]
    assert r["rows"][1]["int16"] == 375  # heiz_sollwert raw (37.5 * 10)
    assert "float32_CDAB" in r["rows"][0] and "float32_ABCD" not in r["rows"][3]


async def test_explorer_reads_while_device_connection_is_down(web):
    _, port, make = web
    state, http = await make()
    await state.devices["wp"].client.close()
    body = {"host": "127.0.0.1", "port": port, "register": "holding", "start": 100, "count": 2}
    r = await post(http, "/api/explorer/read", body)
    assert r.status_code == 200
    assert r.json()["rows"][1]["int16"] == 375


async def test_explorer_temporary_connection(web):
    _, port, make = web
    _, http = await make(devices=False)
    body = {"host": "127.0.0.1", "port": port, "register": "coil", "start": 0, "count": 1}
    r = (await post(http, "/api/explorer/read", body)).json()
    assert r["device"] is None and r["rows"] == [{"address": 0, "value": False}]


async def test_explorer_errors(web):
    _, port, make = web
    _, http = await make(devices=False)
    too_many = {"host": "127.0.0.1", "port": port, "register": "holding", "start": 0, "count": 126}
    assert (await post(http, "/api/explorer/read", too_many)).status_code == 422
    bad_type = {"host": "127.0.0.1", "port": port, "register": "irgendwas"}
    assert (await post(http, "/api/explorer/read", bad_type)).status_code == 422
    outside = {"host": "127.0.0.1", "port": port, "register": "holding", "start": 500, "count": 2}
    r = await post(http, "/api/explorer/read", outside)
    assert r.status_code == 502 and "Exception 2" in r.json()["detail"]
    nobody = {"host": "127.0.0.1", "port": free_port(), "register": "holding"}
    r = await post(http, "/api/explorer/read", nobody)
    assert r.status_code == 502 and "Keine Verbindung" in r.json()["detail"]


async def test_explorer_says_when_a_device_answers_only_after_a_delay(
    web, slow_start_device, monkeypatch
):
    from modbridge.web import explorer

    monkeypatch.setattr(explorer, "TIMEOUT", 0.6)
    monkeypatch.setattr(explorer, "SLOW_START_DELAY", 0.5)
    _, _, make = web
    _, http = await make(devices=False)
    body = {"host": "127.0.0.1", "port": slow_start_device, "register": "holding", "count": 1}
    r = await post(http, "/api/explorer/read", body)
    assert r.status_code == 200 and r.json()["slow_start"] == 0.5
    assert r.json()["rows"][0]["uint16"] == 7


def test_decode_table_vectors():
    rows = decode_table(RegisterType.HOLDING, 10, [0x3F80, 0x0000, 0x4142])
    assert rows[0]["address"] == 10 and rows[0]["hex"] == "0x3F80"
    assert rows[0]["float32_ABCD"] == "1" and rows[0]["uint32_ABCD"] == 0x3F800000
    assert rows[0]["uint32_CDAB"] == 0x00003F80
    assert rows[0]["uint32_BADC"] == 0x803F0000 and rows[0]["uint32_DCBA"] == 0x0000803F
    assert rows[2]["ascii"] == "AB" and "uint32_ABCD" not in rows[2]  # last row: no pair
    neg = decode_table(RegisterType.INPUT, 0, [0xFFFF])
    assert neg[0]["int16"] == -1 and neg[0]["uint16"] == 65535 and neg[0]["ascii"] == "··"
    assert decode_table(RegisterType.COIL, 5, [True, False]) == [
        {"address": 5, "value": True},
        {"address": 6, "value": False},
    ]


# --- audit ----------------------------------------------------------------------------


async def test_audit_api(web):
    _, _, make = web
    state, http = await make()
    await state.guard.write("wp", "heiz_sollwert", "40", source="web")
    await state.guard.write("wp", "firmware", "1", source="mqtt")
    entries = (await http.get("/api/audit")).json()
    assert [e["point"] for e in entries] == ["firmware", "heiz_sollwert"]  # newest first
    only = (await http.get("/api/audit", params={"point": "heiz_sollwert"})).json()
    assert len(only) == 1 and only[0]["ok"] is True


# --- server ---------------------------------------------------------------------------


async def test_serve_web_real_server(web):
    _, _, make = web
    state, _ = await make()
    port = free_port()
    stop = asyncio.Event()
    task = asyncio.create_task(serve_web(state, "127.0.0.1", port, stop))
    async with httpx.AsyncClient() as c:
        for _ in range(100):
            try:
                r = await c.get(f"http://127.0.0.1:{port}/api/status")
                break
            except httpx.ConnectError:
                await asyncio.sleep(0.05)
        assert r.status_code == 200
    stop.set()
    await asyncio.wait_for(task, 5)


async def test_serve_web_port_busy(web, caplog):
    import socket

    _, _, make = web
    state, _ = await make()
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    port = blocker.getsockname()[1]
    with caplog.at_level(logging.ERROR):
        await asyncio.wait_for(serve_web(state, "127.0.0.1", port, asyncio.Event()), 5)
    blocker.close()
    assert "ohne Web-UI" in caplog.text


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, ("127.0.0.1", 8080, None)),
        ({"WEB_HOST": "0.0.0.0"}, ("127.0.0.1", 8080, None)),  # no password -> local only
        ({"WEB_PASSWORD": "x"}, ("0.0.0.0", 8080, "x")),
        (
            {"WEB_PASSWORD": "x", "WEB_HOST": "192.168.1.10", "WEB_PORT": "9000"},
            ("192.168.1.10", 9000, "x"),
        ),
        ({"WEB_PORT": "0"}, None),
    ],
)
def test_web_from_env(monkeypatch, env, expected):
    from modbridge.main import web_from_env

    for k in ("WEB_HOST", "WEB_PORT", "WEB_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ws = web_from_env()
    assert (None if ws is None else (ws.host, ws.port, ws.password)) == expected


# --- scanner ----------------------------------------------------------------------------


async def test_scanner_api(web):
    _, port, make = web
    state, http = await make()
    from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profiles

    state.library = load_profiles([BUNDLED_PROFILE_DIR])
    r = await post(
        http,
        "/api/scanner",
        {"network": "127.0.0.1/32", "ports": [port, free_port()], "unit_ids": [1]},
    )
    assert r.status_code == 200
    [res] = r.json()["results"]
    assert res["port"] == port and res["units"] == [1]
    assert res["configured"] is True  # the simulator is the configured device "wp"


async def test_scanner_api_rejects_public_network(web):
    _, _, make = web
    _, http = await make()
    r = await post(http, "/api/scanner", {"network": "8.8.8.0/24"})
    assert r.status_code == 422 and "privates Netz" in r.json()["detail"]


async def test_scanner_api_needs_login(web):
    _, _, make = web
    _, http = await make(password="geheim")
    assert (await post(http, "/api/scanner", {"network": "127.0.0.1/32"})).status_code == 401


# --- HA ingress ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ip", "status"), [("172.30.32.2", 200), ("127.0.0.1", 403), ("192.168.1.20", 403)]
)
async def test_ingress_only_supervisor(web, ip, status):
    _, _, make = web
    _, http = await make(ingress=True, client_ip=ip, password="egal")
    assert (await http.get("/api/status")).status_code == status


async def test_ingress_no_login_and_user_in_audit(web, tmp_path):
    sim, _, make = web
    _, http = await make(ingress=True, client_ip="172.30.32.2", password="wird-ignoriert")
    assert (await http.get("/api/session")).json()["ingress"] is True
    r = await http.post(
        "/api/devices/wp/points/heiz_sollwert/write",
        json={"value": "41"},
        headers={"X-Remote-User-Name": "anna", "X-Remote-User-Display-Name": "Anna"},
    )
    assert r.json()["ok"] is True and sim.values["heiz_sollwert"] == 41
    audit = [json.loads(x) for x in (tmp_path / "audit.log").read_text("utf-8").splitlines()]
    assert audit[-1]["source"] == "web (Anna)"


async def test_user_header_ignored_outside_ingress(web, tmp_path):
    _, _, make = web
    _, http = await make()
    await http.post(
        "/api/devices/wp/points/heiz_sollwert/write",
        json={"value": "41"},
        headers={"X-Remote-User-Name": "falscher"},
    )
    audit = [json.loads(x) for x in (tmp_path / "audit.log").read_text("utf-8").splitlines()]
    assert audit[-1]["source"] == "web"


def test_frontend_uses_only_relative_urls():
    """Behind HA ingress the UI lives under /api/hassio_ingress/<token>/ - no absolute paths."""
    import re

    from modbridge.web.app import STATIC_DIR

    absolute = re.compile(
        r"""(href|src)=["']/(?!/)|MB\.api\(["'`]/|href: ["'`]/(?!/)|location\.href = ["'`]/"""
    )
    files = list(STATIC_DIR.glob("*.html")) + list(STATIC_DIR.glob("*.js"))
    assert len(files) >= 12
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not absolute.search(text), f"{f.name}: {absolute.search(text).group(0)}"


async def test_pages_link_assets_with_the_version(web):
    """After an update the browser must fetch the new stylesheet and scripts."""
    from modbridge import __version__

    _, _, make = web
    _, http = await make()
    r = await http.get("/")
    # version plus a digest of the assets: a rebuild with the same version gets new links
    stamp = re.search(r'href="static/app\.css\?v=([^"]+)"', r.text).group(1)
    assert re.fullmatch(re.escape(__version__) + r"-[0-9a-f]{8}", stamp)
    assert f'src="static/overview.js?v={stamp}"' in r.text
    assert r.headers["cache-control"] == "no-store"
    assert (await http.get(f"/static/app.css?v={__version__}")).status_code == 200


async def test_diagnostics_download(web):
    _, _, make = web
    _, http = await make(password="geheim")
    assert (await http.get("/api/diagnostics")).status_code == 401  # needs the login

    _, http = await make()
    r = await http.get("/api/diagnostics")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    data = r.json()
    (dev,) = data["status"]["devices"]
    assert dev["id"] == "wp" and dev["host"] == "**REDACTED**" and dev["name"] == "**REDACTED**"
    assert "127.0.0.1" not in r.text and "Demo-WP" not in r.text


async def test_switched_off_device_shows_its_points(web, tmp_path):
    """A device with enabled: false is not running, but its registers can be prepared."""
    _, _, make = web
    state, http = await make()
    state.config_dir = tmp_path
    (tmp_path / "devices.yaml").write_text(
        "mqtt: {host: 127.0.0.1}\n"
        "devices:\n"
        "  - {id: aus, name: Aus, profile: demo_heatpump, host: 127.0.0.1, enabled: false}\n"
        "  - {id: kaputt, name: Ohne Profil, profile: gibt_es_nicht, host: 127.0.0.1}\n",
        encoding="utf-8",
    )
    r = await http.get("/api/devices/aus")
    assert r.status_code == 200
    dev = r.json()
    assert dev["inactive"] is True and dev["enabled"] is False and dev["online"] is False
    assert dev["profile"] == "demo_heatpump" and dev["write_enabled"] is False
    assert len(dev["points"]) > 5
    assert all(p["value"] is None and p["display"] is None for p in dev["points"])

    running = (await http.get("/api/devices/wp")).json()
    assert running["inactive"] is False

    r = await http.get("/api/devices/kaputt")
    assert r.status_code == 404 and "gibt_es_nicht" in r.json()["detail"]
    assert (await http.get("/api/devices/unbekannt")).status_code == 404
    # nothing is written to a device that is not running
    r = await http.post("/api/devices/aus/points/soll_temp/write", json={"value": 21})
    assert r.status_code == 404


async def test_inactive_device_without_config_dir(web):
    _, _, make = web
    _, http = await make()
    assert (await http.get("/api/devices/aus")).status_code == 404


async def test_setup_probe_reads_points_at_three_addresses(web):
    """Live check of the setup assistant: read only, shows a shift by one address."""
    _, _, make = web
    state, http = await make()
    port = state.devices["wp"].client.port
    body = {"profile": "demo_heatpump", "host": "127.0.0.1", "port": port, "unit_id": 1}
    r = await http.post("/api/setup/probe", json=body)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["address_base"] == 0 and res["sunspec"] is False
    assert 1 <= len(res["rows"]) <= 8
    first = res["rows"][0]
    assert [c["shift"] for c in first["cells"]] == [-1, 0, 1]
    middle = first["cells"][1]
    assert middle["address"] == first["address"] and middle["text"]
    # every point has a value at its own address; below address 0 there is nothing to read
    assert all(row["cells"][1].get("text") is not None for row in res["rows"])
    zero = next(row for row in res["rows"] if row["address"] == 0)
    assert zero["cells"][0] == {"shift": -1, "address": -1, "error": "–"}

    assert (
        await http.post("/api/setup/probe", json={**body, "profile": "gibt_es_nicht"})
    ).status_code == 404
    # nothing listens there: a clear answer instead of a server error
    r = await http.post("/api/setup/probe", json={**body, "unit_id": 1, "port": 1})
    assert r.status_code == 502 and "Keine Verbindung" in r.json()["detail"]


async def test_setup_probe_skips_sunspec_profiles(web):
    _, _, make = web
    _, http = await make()
    body = {"profile": "fronius_gen24", "host": "127.0.0.1", "port": 1, "unit_id": 1}
    r = await http.post("/api/setup/probe", json=body)
    assert r.status_code == 200 and r.json() == {
        "profile": "fronius_gen24",
        "address_base": r.json()["address_base"],
        "sunspec": True,
        "rows": [],
    }


async def test_probe_point_reads_one_point_as_entered(web):
    """Dialog „Punkt hinzufügen“: read the register before it is saved (read only)."""
    _, _, make = web
    _, http = await make()
    shown = (await http.get("/api/devices/wp")).json()["points"]
    want = next(p for p in shown if p["id"] == "vorlauf_temp")
    point = {"register": "input", "address": 1, "type": "int16", "scale": 0.1, "unit": "°C"}
    r = await http.post("/api/devices/wp/probe", json={"point": {**point, "precision": 1}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["address"] == 1 and res["count"] == 1
    assert re.fullmatch(r"0x[0-9A-F]{4}", res["raw"][0])
    assert res["text"].endswith(" °C")
    assert abs(float(res["text"].split()[0]) - float(want["display"])) < 5

    # other fields of the dialog (name, write limits, ...) do not matter for reading
    r = await http.post(
        "/api/devices/wp/probe", json={"point": {**point, "name": "x", "write": {"min": 1}}}
    )
    assert r.status_code == 200
    # a bitfield without bit names yet shows the number
    r = await http.post(
        "/api/devices/wp/probe",
        json={"point": {"register": "input", "address": 1, "type": "bitfield"}},
    )
    assert r.status_code == 200 and r.json()["text"].isdigit()


async def test_probe_point_says_what_is_wrong(web):
    _, _, make = web
    _, http = await make()
    base = {"register": "input", "address": 1, "type": "int16"}
    r = await http.post("/api/devices/wp/probe", json={"point": {**base, "address": "TODO"}})
    assert r.status_code == 422 and "TODO" in r.json()["detail"]
    r = await http.post("/api/devices/wp/probe", json={"point": {**base, "type": "string"}})
    assert r.status_code == 422 and "length" in r.json()["detail"]
    r = await http.post("/api/devices/wp/probe", json={"point": {**base, "address": 60000}})
    assert r.status_code == 502 and "Modbus-Exception" in r.json()["detail"]
    r = await http.post("/api/devices/unbekannt/probe", json={"point": base})
    assert r.status_code == 404


async def test_probe_point_of_a_switched_off_device(web, tmp_path):
    """Not running: the connection data comes from devices.yaml."""
    _, port, make = web
    state, http = await make(devices=False)
    state.config_dir = tmp_path
    (tmp_path / "devices.yaml").write_text(
        "mqtt: {host: 127.0.0.1}\n"
        "devices:\n"
        f"  - {{id: aus, name: Aus, profile: demo_heatpump, host: 127.0.0.1, port: {port},"
        " enabled: false}\n"
        "  - {id: weg, name: Weg, profile: demo_heatpump, host: 127.0.0.1, port: 1,"
        " enabled: false}\n",
        encoding="utf-8",
    )
    point = {"register": "input", "address": 0, "type": "int16", "scale": 0.1}
    r = await http.post("/api/devices/aus/probe", json={"point": point})
    assert r.status_code == 200, r.text
    assert r.json()["address"] == 0
    r = await http.post("/api/devices/weg/probe", json={"point": point})
    assert r.status_code == 502 and "Keine Verbindung" in r.json()["detail"]


def test_point_dialog_offers_every_device_class_modbridge_knows():
    """The selection list in device.js and the lists in mqtt/discovery.py must not drift apart."""
    import re
    from pathlib import Path

    import modbridge.web
    from modbridge.mqtt import discovery

    script = (Path(modbridge.web.__file__).parent / "static" / "device.js").read_text("utf-8")
    start = script.index("const DC_COMMON")
    offered = set(
        re.findall(r"[a-z0-9_]+", script[start : script.index("function deviceClassSelect")])
    )
    known = (
        discovery.SENSOR_DEVICE_CLASSES
        | discovery.BINARY_SENSOR_DEVICE_CLASSES
        | set(discovery.SWITCH_DEVICE_CLASSES)
    )
    assert known <= offered, known - offered
