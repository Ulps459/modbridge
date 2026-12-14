"""Write guard tests against the local simulator: every rejection case + real writes."""

import json

import pytest

from modbridge.config import DeviceConfig
from modbridge.modbus.client import DeviceClient
from modbridge.modbus.poller import DevicePoller
from modbridge.profiles.model import Profile
from modbridge.safety.write_guard import (
    AuditLog,
    DeviceContext,
    WriteGuard,
    WriteLock,
)

INTERVALS = {"fast": 1, "normal": 1, "slow": 1}


class Sink:
    def __init__(self):
        self.values = {}

    def publish_point(self, device_id, point, value):
        self.values[point.id] = value

    def publish_availability(self, device_id, online):
        pass

    def publish_diag(self, device_id, diag):
        pass

    def publish_sunspec(self, *a):
        pass


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
async def env(simulator, demo_profile, tmp_path):
    """Guard wired to the running simulator; device write_enabled, real writes (no dry-run)."""
    sim, port = simulator
    contexts = {}

    async def make(profile=demo_profile, write_enabled=True, dry_run=False, lock=False):
        cfg = DeviceConfig(
            id="wp",
            name="WP",
            profile=profile.id,
            host="127.0.0.1",
            port=port,
            write_enabled=write_enabled,
        )
        client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
        sink = Sink()
        poller = DevicePoller("wp", profile, client, INTERVALS, sink)
        await client.connect()
        for poll_class in poller.plan:
            await poller.poll(poll_class)  # online + last values
        ctx = DeviceContext(cfg, profile, client, poller)
        contexts["wp"] = ctx
        results = []
        clock = Clock()
        guard = WriteGuard(
            {"wp": ctx},
            WriteLock(tmp_path / "state.json", configured=lock),
            AuditLog(tmp_path / "audit.log"),
            sink,
            dry_run=dry_run,
            on_result=results.append,
            clock=clock,
        )
        guard.results, guard.clock_obj, guard.sink_obj = results, clock, sink
        return guard

    yield sim, make, tmp_path
    for ctx in contexts.values():
        await ctx.client.close()


def audit_lines(tmp_path):
    return [json.loads(line) for line in (tmp_path / "audit.log").read_text("utf-8").splitlines()]


# --- successful writes ----------------------------------------------------------------


async def test_write_number_with_readback(env):
    sim, make, tmp_path = env
    guard = await make()
    r = await guard.write("wp", "heiz_sollwert", "42.5")
    assert r.ok, r.error
    assert r.value == 42.5 and r.readback == 42.5 and r.old_value == 37.5
    assert sim.values["heiz_sollwert"] == 42.5
    assert guard.sink_obj.values["heiz_sollwert"] == 42.5  # new state published right away
    entry = audit_lines(tmp_path)[-1]
    assert entry["ok"] is True and entry["old_value"] == 37.5 and entry["new_value"] == 42.5
    assert entry["source"] == "mqtt" and entry["device"] == "wp"


async def test_write_select_by_label(env):
    sim, make, _ = env
    guard = await make()
    r = await guard.write("wp", "betriebsart", "Heizen")
    assert r.ok, r.error
    assert sim.values["betriebsart"] == 2


async def test_write_coil_switch(env):
    sim, make, _ = env
    guard = await make()
    assert (await guard.write("wp", "ww_boost", "ON")).ok
    assert sim.values["ww_boost"] is True
    guard.clock_obj.t += 5
    assert (await guard.write("wp", "ww_boost", "OFF")).ok
    assert sim.values["ww_boost"] is False


async def test_result_payload_and_callback(env):
    _, make, _ = env
    guard = await make()
    await guard.write("wp", "heiz_sollwert", "40")
    payload = guard.results[-1].as_payload()
    assert set(payload) == {"ok", "value", "error", "ts"}
    assert payload["ok"] is True and payload["value"] == 40


async def test_dry_run_writes_nothing(env):
    sim, make, tmp_path = env
    guard = await make(dry_run=True)
    r = await guard.write("wp", "heiz_sollwert", "50")
    assert r.ok and r.dry_run
    assert r.as_payload()["dry_run"] is True
    assert sim.values["heiz_sollwert"] == 37.5
    assert audit_lines(tmp_path)[-1]["dry_run"] is True


async def test_dry_run_still_checks_everything(env):
    _, make, _ = env
    guard = await make(dry_run=True)
    r = await guard.write("wp", "heiz_sollwert", "99")
    assert not r.ok and "außerhalb" in r.error


# --- rejections, in guard order ---------------------------------------------------------


async def assert_rejected(guard, sim, point, payload, msg):
    before = dict(sim.values)
    r = await guard.write("wp", point, payload)
    assert not r.ok
    assert msg in r.error, r.error
    assert sim.values == before  # nothing written
    return r


async def test_1_write_lock(env):
    sim, make, _ = env
    guard = await make(lock=True)
    await assert_rejected(guard, sim, "heiz_sollwert", "40", "Schreibschutz")


async def test_1_write_lock_wins_over_everything(env):
    sim, make, _ = env
    guard = await make(lock=True, write_enabled=False)
    await assert_rejected(guard, sim, "firmware", "1", "Schreibschutz")


async def test_2_device_not_write_enabled(env):
    sim, make, _ = env
    guard = await make(write_enabled=False)
    await assert_rejected(guard, sim, "heiz_sollwert", "40", "nicht freigegeben")


async def test_3_read_only_point(env):
    sim, make, _ = env
    guard = await make()
    await assert_rejected(guard, sim, "firmware", "1", "nur lesbar")


async def test_3_confirm_point(env):
    sim, make, _ = env
    guard = await make()
    await assert_rejected(guard, sim, "evu_sperre", "ON", "wartet auf Freigabe im Web-UI")


async def test_unknown_device_and_point(env):
    sim, make, tmp_path = env
    guard = await make()
    assert "Unbekanntes Gerät" in (await guard.write("xx", "heiz_sollwert", "40")).error
    await assert_rejected(guard, sim, "gibts_nicht", "1", "Unbekannter Punkt")
    await assert_rejected(guard, sim, "hd_stoerung", "1", "Unbekannter Punkt")  # bit id
    assert len(audit_lines(tmp_path)) == 3  # rejected attempts are audited too


@pytest.mark.parametrize(
    ("point", "payload", "msg"),
    [
        ("heiz_sollwert", "warm", "Ungültiger Wert"),
        ("heiz_sollwert", "19.9", "außerhalb 20.0..55.0"),
        ("heiz_sollwert", "55.1", "außerhalb"),
        ("heiz_sollwert", "21.55", "nicht darstellbar"),
        ("betriebsart", "9", "nicht erlaubt"),
        ("betriebsart", "Turbo", "Ungültiger Wert"),
        ("ww_boost", "vielleicht", "Ungültiger Wert"),
    ],
)
async def test_4_invalid_values(env, point, payload, msg):
    sim, make, _ = env
    guard = await make()
    await assert_rejected(guard, sim, point, payload, msg)


async def test_4_device_offline(env):
    sim, make, _ = env
    guard = await make()
    guard.devices["wp"].poller.online = False
    await assert_rejected(guard, sim, "heiz_sollwert", "40", "offline")


async def test_5_rate_limit(env):
    sim, make, _ = env
    guard = await make()
    assert (await guard.write("wp", "heiz_sollwert", "40")).ok
    guard.clock_obj.t += 10  # rate_limit is 30 s
    await assert_rejected(guard, sim, "heiz_sollwert", "41", "Rate-Limit")
    guard.clock_obj.t += 21
    assert (await guard.write("wp", "heiz_sollwert", "41")).ok


async def test_5_default_rate_limit(env):
    sim, make, _ = env
    guard = await make()
    assert (await guard.write("wp", "heizkurve", "1.2")).ok  # no rate_limit in profile
    await assert_rejected(guard, sim, "heizkurve", "1.3", "Rate-Limit")
    guard.clock_obj.t += 1.1
    assert (await guard.write("wp", "heizkurve", "1.3")).ok


async def test_5_rate_limit_is_per_point(env):
    _, make, _ = env
    guard = await make()
    assert (await guard.write("wp", "heiz_sollwert", "40")).ok
    assert (await guard.write("wp", "ww_sollwert", "45")).ok


async def test_6_device_rejects_write(env, demo_profile):
    """Our profile allows 60 °C, the (simulated) device only 55 -> Modbus exception."""
    sim, make, _ = env
    data = demo_profile.model_dump(by_alias=True)
    p = next(x for x in data["points"] if x["id"] == "heiz_sollwert")
    p["write"]["max"] = 70
    guard = await make(profile=Profile.model_validate(data))
    await assert_rejected(guard, sim, "heiz_sollwert", "60", "Gerät lehnt Schreiben ab")


async def unconfirmed_guard(make, apply=True):
    """Guard whose device takes a write (or not) but never acknowledges it."""
    from modbridge.modbus.client import ModbusUnconfirmedWrite

    guard = await make()
    client = guard.devices["wp"].client
    real_write = client.write

    async def write(*args, **kw):
        if apply:
            await real_write(*args, **kw)
        await client.close()
        raise ModbusUnconfirmedWrite("Schreibfehler: No response received")

    client.write = write
    return guard


async def test_unacknowledged_write_is_confirmed_by_readback(env):
    sim, make, _ = env
    guard = await unconfirmed_guard(make)
    r = await guard.write("wp", "heiz_sollwert", "41")
    assert r.ok, r.error
    assert r.unconfirmed and r.readback == 41
    assert sim.values["heiz_sollwert"] == 41


async def test_unacknowledged_write_that_did_not_arrive_is_rejected(env):
    sim, make, _ = env
    guard = await unconfirmed_guard(make, apply=False)
    r = await guard.write("wp", "heiz_sollwert", "41")
    assert not r.ok
    assert "Read-back abweichend" in r.error
    assert sim.values["heiz_sollwert"] == 37.5


async def test_7_readback_mismatch(env):
    """Device acknowledges the write but keeps the old value."""
    sim, make, _ = env
    guard = await make()
    sim._handle_write = lambda *args: None  # accept, but do not store
    r = await guard.write("wp", "heiz_sollwert", "44")
    assert not r.ok
    assert "Read-back abweichend" in r.error
    assert guard.sink_obj.values["heiz_sollwert"] == 37.5  # real state is published


# --- write lock persistence -----------------------------------------------------------------


def test_write_lock_persists(tmp_path):
    f = tmp_path / "state.json"
    lock = WriteLock(f)
    assert not lock.active
    seen = []
    lock.on_change(seen.append)
    lock.set(True)
    assert seen == [True]
    assert WriteLock(f).active  # survives restart
    lock.set(False)
    assert not WriteLock(f).active


def test_write_lock_config_or_persisted(tmp_path):
    f = tmp_path / "state.json"
    assert WriteLock(f, configured=True).active
    assert WriteLock(f).active  # config lock was persisted
    WriteLock(f).set(False)
    assert WriteLock(f, configured=True).active  # devices.yaml still wins


def test_write_lock_corrupt_state_locks(tmp_path):
    f = tmp_path / "state.json"
    f.write_text("{kaputt", encoding="utf-8")
    assert WriteLock(f).active


def test_audit_log_rotates(tmp_path, monkeypatch):
    import modbridge.safety.write_guard as wg

    monkeypatch.setattr(wg, "AUDIT_MAX_BYTES", 500)
    audit = AuditLog(tmp_path / "audit.log")
    for i in range(50):
        audit.write({"i": i, "text": "x" * 50})
    audit.close()
    assert (tmp_path / "audit.log.1").exists()


# --- watchdog path ------------------------------------------------------------------------


async def test_write_raw_respects_lock_and_dry_run(env, demo_profile):
    sim, make, _ = env
    point = next(p for p in demo_profile.points if p.id == "heizkurve")
    guard = await make(lock=True)
    assert await guard.write_raw("wp", point, 2.0) is False
    guard.lock.set(False)  # the lock is persisted; lift it for the next cases
    guard = await make(dry_run=True)
    assert await guard.write_raw("wp", point, 2.0) is False
    guard = await make(write_enabled=False)
    assert await guard.write_raw("wp", point, 2.0) is False
    assert sim.values["heizkurve"] != 2.0
    guard = await make()
    assert await guard.write_raw("wp", point, 2.0) is True
    assert sim.values["heizkurve"] == 2.0


# --- confirm / release ----------------------------------------------------------------------


async def test_confirm_creates_pending_and_writes_nothing(env):
    sim, make, tmp_path = env
    guard = await make()
    r = await guard.write("wp", "evu_sperre", "ON")
    assert not r.ok and r.pending_id
    assert r.as_payload()["pending"] is True
    assert "wartet auf Freigabe" in r.error
    assert sim.values["evu_sperre"] is False
    [item] = guard.list_pending()
    assert (item.device, item.point, item.value, item.source) == ("wp", "evu_sperre", True, "mqtt")
    assert audit_lines(tmp_path)[-1]["pending"] is True


async def test_approve_writes(env):
    sim, make, tmp_path = env
    guard = await make()
    pid = (await guard.write("wp", "evu_sperre", "ON")).pending_id
    r = await guard.approve(pid)
    assert r.ok, r.error
    assert sim.values["evu_sperre"] is True
    assert guard.list_pending() == []
    assert audit_lines(tmp_path)[-1]["source"] == "web (Freigabe für mqtt)"
    assert guard.results[-1].ok  # result reported again (-> MQTT /result)


async def test_approve_rechecks_everything(env):
    sim, make, _ = env
    guard = await make()
    pid = (await guard.write("wp", "evu_sperre", "ON")).pending_id
    guard.lock.set(True)  # lock switched on while waiting
    r = await guard.approve(pid)
    assert not r.ok and "Schreibschutz" in r.error
    assert sim.values["evu_sperre"] is False
    guard.lock.set(False)


async def test_reject_pending(env):
    sim, make, tmp_path = env
    guard = await make()
    pid = (await guard.write("wp", "evu_sperre", "ON")).pending_id
    r = guard.reject(pid)
    assert not r.ok and "verweigert" in r.error
    assert guard.list_pending() == []
    assert sim.values["evu_sperre"] is False
    assert "verweigert" in audit_lines(tmp_path)[-1]["source"]


async def test_pending_expires(env):
    sim, make, tmp_path = env
    guard = await make()
    pid = (await guard.write("wp", "evu_sperre", "ON")).pending_id
    guard.clock_obj.t += 301
    assert guard.list_pending() == []
    r = await guard.approve(pid)
    assert not r.ok and "abgelaufen" in r.error
    assert sim.values["evu_sperre"] is False
    assert any(a["error"] == "Freigabe abgelaufen" for a in audit_lines(tmp_path))


async def test_newer_pending_replaces_older(env):
    _, make, _ = env
    guard = await make()
    await guard.write("wp", "evu_sperre", "ON")
    await guard.write("wp", "evu_sperre", "OFF")
    [item] = guard.list_pending()
    assert item.value is False


async def test_invalid_value_never_becomes_pending(env):
    _, make, _ = env
    guard = await make()
    r = await guard.write("wp", "evu_sperre", "vielleicht")
    assert not r.ok and r.pending_id is None
    assert guard.list_pending() == []


async def test_confirmed_write_from_web(env):
    sim, make, _ = env
    guard = await make()
    r = await guard.write("wp", "evu_sperre", "ON", source="web", confirmed=True)
    assert r.ok and sim.values["evu_sperre"] is True


async def test_approve_unknown_id(env):
    _, make, _ = env
    guard = await make()
    assert "nicht gefunden" in (await guard.approve("nope")).error
    assert "nicht gefunden" in guard.reject("nope").error
