"""Checks for the real-device profiles built from manufacturer documents.

Addresses are compared against the documents (KSEM DOC02506045-0007,
Weider "WT08 Modbus TCP" Rev. 1); the simulator round trip checks that every
planned block can be read and decoded.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.server import ModbusTcpServer

from modbridge.modbus.codec import decode_point
from modbridge.modbus.planner import plan_reads
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.simulator import SimulatedDevice


def _load(pid: str):
    return load_profile_file(BUNDLED_PROFILE_DIR / f"{pid}.yaml")


def _addr(profile, pid):
    return next(p for p in profile.points if p.id == pid).address


# --- KSEM ---------------------------------------------------------------------


def test_ksem_addresses_from_document():
    p = _load("kostal_ksem")
    assert p.defaults.port == 502
    assert (p.defaults.byte_order, p.defaults.word_order) == ("big", "big")
    expected = {
        "netz_bezug": 0,
        "netz_einspeisung": 2,
        "frequenz": 26,
        "l1_spannung": 62,
        "l3_strom": 140,
        "energie_bezug": 512,
        "energie_einspeisung": 516,
        "seriennummer": 8228,
        "ef_hausverbrauch": 40982,
        "ef_batterie_soc": 40986,
    }
    assert {k: _addr(p, k) for k in expected} == expected


def test_ksem_never_reads_undocumented_registers():
    """KSEM answers undocumented registers with exception 0x02 → blocks without gaps."""
    p = _load("kostal_ksem")
    assert p.defaults.gap_tolerance == 0
    for blocks in plan_reads(p).values():
        for b in blocks:
            assert b.count == sum(pt.register_count for pt in b.points), b


def test_ksem_energy_scaled_to_kwh():
    p = _load("kostal_ksem")
    e = next(pt for pt in p.points if pt.id == "energie_bezug")
    assert e.type == "uint64" and e.scale == pytest.approx(0.0001) and e.unit == "kWh"


def test_ksem_read_only():
    assert all(pt.access == "r" for pt in _load("kostal_ksem").points)


# --- Weider WT08 -----------------------------------------------------------------


def test_weider_address_equals_code():
    """Doc: Modbus register 4000(1+N) = code N → protocol address N."""
    p = _load("weider_wp")
    assert (p.defaults.port, p.defaults.unit_id, p.defaults.address_base) == (502, 1, 0)
    assert _addr(p, "raum_soll") == 1
    assert _addr(p, "boiler_soll") == 3
    assert _addr(p, "vorlauf_soll") == 5
    assert _addr(p, "stoer_w1_niederdruck_wp1") == 50
    assert _addr(p, "stoer_f8_verdampferfuehler_wp2") == 74
    assert _addr(p, "eingaenge") == 76
    assert _addr(p, "ausgaenge") == "TODO"  # contradictory in the document
    # codes 1-49 without gaps, each at the address of its code
    codes = sorted(pt.address for pt in p.points if pt.address != "TODO" and pt.address < 50)
    assert codes == list(range(1, 50))
    assert _addr(p, "exv_max_schritte_wp1") == 29
    assert _addr(p, "schaltwert_6") == 44


def test_weider_heating_curve_factor_is_scaled():
    """Checked at a display: raw 60 is shown as 0.60."""
    p = _load("weider_wp")
    by_id = {pt.id: pt for pt in p.points}
    for pid in (
        "heizkurvenfaktor_roh",
        "heizkurvenfaktor_auto_roh",
        "heizkurvenfaktor_mk2",
        "heizkurvenfaktor_mk2_auto",
    ):
        assert (by_id[pid].scale, by_id[pid].precision) == (0.01, 2)
        assert decode_point(by_id[pid], p.defaults, [60]) == pytest.approx(0.6)
    assert by_id["quellenbetrieb"].options is None  # air heat pumps report other values


def test_weider_read_only_and_slow():
    p = _load("weider_wp")
    assert all(pt.access == "r" for pt in p.points)
    assert {pt.poll for pt in p.points} == {"slow"}  # device updates every 60 s
    assert all(pt.type in ("int16", "bitfield") for pt in p.points)
    assert all(pt.name_en for pt in p.points)


# --- simulator round trip ------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("pid", ["kostal_ksem", "weider_wp", "mennekes_ecu", "komfovent_c6"])
async def test_profile_blocks_readable_in_simulator(pid):
    profile = _load(pid)
    device = SimulatedDevice(profile, seed=3)
    port = _free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    client = AsyncModbusTcpClient("127.0.0.1", port=port, timeout=2, retries=0)
    try:
        for _ in range(50):
            if await client.connect():
                break
            await asyncio.sleep(0.05)
        assert client.connected
        unit = profile.defaults.unit_id
        decoded = 0
        for blocks in plan_reads(profile).values():
            for b in blocks:
                rr = await client.read_holding_registers(b.start, count=b.count, device_id=unit)
                assert not rr.isError(), (pid, b.start, rr)
                for pt in b.points:
                    base = profile.defaults.address_base
                    decode_point(pt, profile.defaults, b.slice_for(pt, base, rr.registers))
                    decoded += 1
        assert decoded == len(profile.active_points)
    finally:
        client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()


# --- Smartfox -----------------------------------------------------------------


def test_smartfox_profile_from_manufacturer_list():
    p = _load("smartfox")
    assert p.defaults.address_base == 1
    assert p.defaults.write_function == "fc16"
    assert len(p.points) == 111
    assert _addr(p, "pt1000") == 41039  # list address; read at protocol 41038
    writable = {pt.id for pt in p.points if pt.access == "rw"}
    assert writable == {"control_via_modbus", "control_analogout_u", "control_analogout_i"}
    assert all(pt.address != "TODO" for pt in p.points)


# --- Wallboxes and Victron (from manufacturer documents, not verified on a device) ---


def test_goe_charger_writes_only_the_volatile_current_and_force_state():
    p = _load("goe_charger")
    assert p.defaults.write_function == "fc16"  # the charger has no FC06
    assert p.defaults.gap_tolerance == 0
    rw = {pt.id: pt for pt in p.points if pt.access == "rw"}
    assert set(rw) == {"ladestrom", "ladefreigabe"}
    assert (rw["ladestrom"].address, rw["ladestrom"].write.min, rw["ladestrom"].write.max) == (
        299,
        6,
        32,
    )
    assert rw["ladefreigabe"].write.allowed == [0, 1, 2]
    # the EEPROM current register (limited write cycles) must stay read-only
    eeprom = next(pt for pt in p.points if pt.address == 300)
    assert eeprom.access == "r"


def test_keba_p30_reads_one_value_per_request_and_never_reads_write_only_registers():
    p = _load("keba_p30")
    assert p.defaults.unit_id == 255
    assert p.defaults.max_block == 2
    writable = {pt.id: pt for pt in p.points if pt.access != "r"}
    assert set(writable) == {"ladestrom_vorgabe", "ladefreigabe"}
    assert all(pt.access == "w" for pt in writable.values())  # KEBA: "wo ... write only"
    current = writable["ladestrom_vorgabe"]
    assert (current.address, current.scale, current.write.min, current.write.max) == (
        5004,
        0.001,
        6,
        63,
    )
    assert (writable["ladefreigabe"].address, writable["ladefreigabe"].write.allowed) == (
        5014,
        [0, 1],
    )
    blocks = [b for bl in plan_reads(p).values() for b in bl]
    assert all(b.count == 2 and len(b.points) == 1 for b in blocks)
    assert all(b.start < 5000 for b in blocks)


def test_victron_gx_reads_the_system_service_only():
    p = _load("victron_gx")
    assert p.defaults.unit_id == 100
    assert all(pt.access == "r" for pt in p.points)
    assert all(800 <= pt.address <= 866 for pt in p.points)
    soc = next(pt for pt in p.points if pt.id == "batterie_soc")
    assert (soc.address, soc.unit) == (843, "%")


# --- Shelly, NIBE, Fronius (from manufacturer documents, not verified on a device) ---


def test_shelly_em1_profiles_use_documented_blocks():
    # EM1:n starts at 32000 + 20 n, EM1Data:n at 32300 + 20 n (documentation numbers)
    for name, channels in (("shelly_pro_em", 2), ("shelly_pro_3em_mono", 3)):
        p = _load(name)
        assert p.defaults.word_order == "little" and p.defaults.gap_tolerance == 0
        for n in range(channels):
            s, b, d = n + 1, 2000 + 20 * n, 2300 + 20 * n
            assert _addr(p, f"spannung_{s}") == b + 3
            assert _addr(p, f"leistung_{s}") == b + 7
            assert _addr(p, f"frequenz_{s}") == b + 16
            assert _addr(p, f"energie_bezug_{s}") == d + 10
            assert _addr(p, f"energie_einspeisung_{s}") == d + 12
    mono = _load("shelly_pro_3em_mono")
    assert all(pt.access == "r" for pt in mono.points)
    relay = next(pt for pt in _load("shelly_pro_em").points if pt.id == "relais")
    assert (relay.register_type.value, relay.address, relay.access) == ("coil", 100, "rw")


def test_shelly_gen4_profiles_are_read_only():
    # Switch:n starts at 33000 + 20 n; inputs are discrete inputs 100 + 10 n
    one, two = _load("shelly_gen4_1pm"), _load("shelly_gen4_2pm")
    assert all(pt.access == "r" for pt in [*one.points, *two.points])
    assert (_addr(one, "ausgang"), _addr(one, "leistung"), _addr(one, "energie")) == (
        3000,
        3005,
        3011,
    )
    assert (_addr(two, "ausgang_2"), _addr(two, "leistung_2"), _addr(two, "ueberlast_2")) == (
        3020,
        3025,
        3038,
    )
    assert (_addr(two, "eingang_1"), _addr(two, "eingang_2")) == (100, 110)
    reserved = {3019, 3039}
    for blocks in plan_reads(two).values():
        for block in blocks:
            assert not reserved & set(range(block.start, block.start + block.count))


def test_shelly_pro_3em_uses_documented_input_registers():
    p = _load("shelly_pro_3em")
    assert p.defaults.word_order == "little"  # the documentation example reads "-B mixed"
    assert p.defaults.gap_tolerance == 0  # reserved registers are never read
    assert all(pt.access == "r" and pt.register_type.value == "input" for pt in p.points)
    expected = {  # documentation number minus 30000
        "geraetemodell": 6,
        "strom_n": 1007,
        "leistung_gesamt": 1013,
        "spannung_l1": 1020,
        "frequenz_l1": 1033,
        "spannung_l2": 1040,
        "leistung_l3": 1064,
        "energie_bezug": 1162,
        "energie_einspeisung": 1164,
        "energie_einspeisung_l3": 1224,
    }
    assert {k: _addr(p, k) for k in expected} == expected
    reserved = set(range(1017, 1020)) | set(range(1035, 1040)) | set(range(1166, 1170))
    for blocks in plan_reads(p).values():
        for b in blocks:
            assert not reserved & set(range(b.start, b.start + b.count)), b


def test_nibe_s1155_is_read_only_with_addresses_from_the_document():
    p = _load("nibe_s1155_s1255")
    assert all(pt.access == "r" for pt in p.points)
    assert p.defaults.gap_tolerance == 0
    pts = {pt.id: pt for pt in p.points}
    expected = {
        "aussentemperatur": ("input", 1, 0.1),
        "sauggas": ("input", 16, 0.1),
        "verdichterfuehler": ("input", 86, 0.1),
        "verdichterfrequenz": ("input", 1046, 0.1),
        "verdichterstarts": ("input", 1083, 1.0),
        "energiezaehler_be7": ("input", 396, 0.01),
        "gradminuten": ("holding", 18, 0.1),
        "betriebsmodus": ("holding", 237, 1.0),
    }
    got = {k: (pts[k].register_type.value, pts[k].address, pts[k].scale) for k in expected}
    assert got == expected
    assert pts["verdichterstarts"].register_count == 2
    assert pts["betriebsprioritaet"].options[20] == "Warmwasser"


@pytest.mark.parametrize(
    ("pid", "unit", "models"),
    [("fronius_gen24", 1, {1, 113, 120, 124, 160}), ("fronius_smart_meter", 200, {1, 213})],
)
def test_fronius_profiles_use_the_float_sunspec_models(pid, unit, models):
    from modbridge.modbus.sunspec import check_profile

    p = _load(pid)
    assert p.defaults.unit_id == unit
    assert check_profile(p) == []
    assert {pt.sunspec_model for pt in p.points} == models
    assert all(pt.is_sunspec and pt.access == "r" for pt in p.points)


def test_fronius_profiles_resolve_on_a_float_device():
    from modbridge.modbus.sunspec import FoundModel, SunSpecMap, resolve_profile

    # start addresses of the manual for the setting "float" (protocol = number - 1)
    inverter = SunSpecMap(
        40000,
        [
            FoundModel(1, 40002, 65),
            FoundModel(113, 40069, 60),
            FoundModel(120, 40131, 26),
            FoundModel(124, 40343, 24),
            FoundModel(160, 40262, 88),  # two trackers + charge + discharge
        ],
    )
    resolved, _, problems = resolve_profile(_load("fronius_gen24"), inverter)
    assert problems == []
    pts = {pt.id: pt for pt in resolved.points}
    assert pts["mpp2_leistung"].address == 40262 + 10 + 20 + 11
    assert pts["batterie_entladeleistung"].address == 40262 + 10 + 60 + 11
    assert pts["ac_leistung"].type.value == "float32"
    assert pts["nennleistung"].address == 40131 + 3
    assert pts["batterie_ladezustand"].address == 40343 + 8

    meter = SunSpecMap(40000, [FoundModel(1, 40002, 65), FoundModel(213, 40069, 124)])
    resolved, _, problems = resolve_profile(_load("fronius_smart_meter"), meter)
    assert problems == []
    pts = {pt.id: pt for pt in resolved.points}
    assert pts["leistung"].address == 40069 + 28 and pts["leistung"].type.value == "float32"

    # without a battery the storage model and MPPT blocks 3/4 are missing: reported, not fatal
    no_battery = SunSpecMap(40000, [*inverter.models[:3], FoundModel(160, 40262, 48)])
    resolved, _, problems = resolve_profile(_load("fronius_gen24"), no_battery)
    assert len(problems) == 8
    assert sum("124" in x for x in problems) == 4 and sum("Block" in x for x in problems) == 4
    assert "mpp2_leistung" in {pt.id for pt in resolved.points}


@pytest.mark.parametrize(
    ("pid", "models", "power"),
    [
        ("fronius_gen24", (1, 113, 120, 124, 160), ("ac_leistung", "m113_w")),
        ("fronius_smart_meter", (1, 213), ("leistung", "m213_w")),
    ],
)
async def test_fronius_profiles_read_a_simulated_float_device(pid, models, power):
    from modbridge.modbus.client import DeviceClient
    from modbridge.modbus.poller import DevicePoller
    from modbridge.simulator import sunspec_profile

    class Sink:
        def __init__(self):
            self.values = {}

        def publish_point(self, device_id, point, value):
            self.values[point.id] = value

        def publish_availability(self, *a):
            pass

        def publish_diag(self, *a):
            pass

        def publish_sunspec(self, *a):
            pass

    sim_profile, fixed = sunspec_profile(models, manufacturer="Fronius", model_name="Sim", blocks=4)
    device = SimulatedDevice(sim_profile, seed=3, fixed=fixed)
    port = _free_port()
    server = ModbusTcpServer(device.build_simdevice(), address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    await asyncio.sleep(0.05)
    profile = _load(pid)
    client = DeviceClient("127.0.0.1", port, 1, timeout=1, request_gap=0)
    await client.connect()
    try:
        sink = Sink()
        poller = DevicePoller("dev", profile, client, {"fast": 1, "normal": 1, "slow": 1}, sink)
        assert await poller.prepare_sunspec()
        for c in poller.plan:
            await poller.poll(c)
        assert set(sink.values) == {pt.id for pt in profile.points}
        point_id, sim_key = power
        assert sink.values[point_id] == pytest.approx(device.values[sim_key], abs=0.5)
    finally:
        await client.close()
        with contextlib.suppress(Exception):
            await server.shutdown()


# --- MENNEKES/Bender, Komfovent (from manufacturer documents, not verified on a device) ---


def test_mennekes_ecu_writes_only_the_hems_current_limit():
    p = _load("mennekes_ecu")
    assert (p.defaults.byte_order, p.defaults.word_order) == ("big", "big")  # spec, chapter 3
    assert all(pt.register_type.value == "holding" for pt in p.points)
    rw = [pt for pt in p.points if pt.access == "rw"]
    assert [pt.id for pt in rw] == ["hems_stromgrenze"]
    hems = rw[0]
    assert (hems.address, hems.write.min, hems.write.max, hems.write.readback) == (
        1000,
        0,
        32,
        True,
    )
    expected = {
        "ladepunkt_status": 104,
        "fahrzeugstatus": 122,
        "energie_l1": 200,
        "strom_l3": 216,
        "energie_gesamt": 218,
        "spannung_l3": 226,
        "signalisierter_strom": 706,
        "geladene_energie": 716,
    }
    assert {k: _addr(p, k) for k in expected} == expected
    # error codes (own byte order) and IdTag registers are left out
    assert not any(105 <= pt.address <= 112 or pt.address >= 1110 for pt in p.points)


def test_komfovent_c6_is_read_only_until_the_address_counting_is_confirmed():
    p = _load("komfovent_c6")
    assert p.defaults.address_base == 1  # table counts register numbers from 1
    assert all(pt.access == "r" and pt.register_type.value == "holding" for pt in p.points)
    pts = {pt.id: pt for pt in p.points}
    assert pts["aussen_temperatur"].address == 904
    assert pts["aussen_temperatur"].protocol_address(1) == 903
    assert (pts["zuluft_menge"].address, pts["zuluft_menge"].register_count) == (906, 2)
    assert pts["energie_geraet_gesamt"].address == 931
    assert pts["status"].bits[11].id == "status_alarm_f"
    assert max(pt.address for pt in p.points) < 1000  # no reset/calibration registers


# --- Stiebel Eltron (ISG) --------------------------------------------------------


def test_stiebel_eltron_wpm3_is_read_only_with_addresses_from_the_document():
    p = _load("stiebel_eltron_wpm3")
    assert (p.defaults.unit_id, p.defaults.address_base, p.defaults.gap_tolerance) == (1, 1, 0)
    assert all(pt.access == "r" for pt in p.points)
    pts = {pt.id: pt for pt in p.points}
    # "Die Adressierung des ISG ist 1 basiert": table address 507 = protocol address 506
    assert (pts["aussentemperatur"].address, pts["aussentemperatur"].protocol_address(1)) == (
        507,
        506,
    )
    assert pts["aussentemperatur"].register_type.value == "input"
    assert (pts["aussentemperatur"].type.value, pts["aussentemperatur"].scale) == ("int16", 0.1)
    assert (pts["heizungsdruck"].address, pts["heizungsdruck"].scale) == (520, 0.01)  # data type 7
    assert pts["betriebsart"].register_type.value == "holding"
    assert pts["betriebsart"].options[5] == "Warmwasserbetrieb"
    assert pts["betriebsstatus"].bits[6].id == "status_verdichter"
    assert pts["bus_status"].options[-3] == "Bus off"
    assert (pts["waerme_heizen_summe_kwh"].address, pts["waerme_heizen_summe_mwh"].address) == (
        3502,
        3503,
    )
    assert (pts["strom_ww_tag"].address, pts["strom_ww_summe_mwh"].address) == (3514, 3516)
    assert pts["sg_ready_betriebszustand"].address == 5001
    # no factory reset (1520), no ISG restart (1521), no cascade values
    addresses = {pt.address for pt in p.points}
    assert not addresses & {1520, 1521} and not any(542 <= a <= 583 for a in addresses)
    # objects that only one of the two controllers has start disabled in Home Assistant
    assert not pts["hk1_soll_509"].enabled_by_default and not pts["hk1_soll_510"].enabled_by_default
    assert pts["hk2_soll"].enabled_by_default
    # only documented registers are read
    for blocks in plan_reads(p).values():
        for b in blocks:
            covered = {
                a
                for pt in b.points
                for a in range(pt.address - 1, pt.address - 1 + pt.register_count)
            }
            assert set(range(b.start, b.start + b.count)) == covered


# --- SMA (SunSpec) ---------------------------------------------------------------


def test_sma_sunspec_profile_uses_unit_126_and_the_integer_models():
    from modbridge.modbus.sunspec import FoundModel, SunSpecMap, check_profile, resolve_profile

    p = _load("sma_sunspec")
    assert p.defaults.unit_id == 126  # SMA unit ID 3 + 123
    assert check_profile(p) == []
    assert {pt.sunspec_model for pt in p.points} == {1, 103, 120, 160}
    assert all(pt.is_sunspec and pt.access == "r" for pt in p.points)

    two_inputs = SunSpecMap(
        40000,
        [
            FoundModel(1, 40002, 66),
            FoundModel(103, 40070, 50),
            FoundModel(120, 40122, 26),
            FoundModel(160, 40150, 48),
        ],
    )
    resolved, _, problems = resolve_profile(p, two_inputs)
    assert problems == []
    pts = {pt.id: pt for pt in resolved.points}
    assert pts["ac_leistung"].address == 40070 + 14 and pts["ac_leistung"].type.value == "int16"
    assert pts["dc2_leistung"].address == 40150 + 10 + 20 + 11

    one_input = SunSpecMap(40000, [*two_inputs.models[:3], FoundModel(160, 40150, 28)])
    resolved, _, problems = resolve_profile(p, one_input)
    assert len(problems) == 3 and all("Block" in x for x in problems)
    assert "dc1_leistung" in {pt.id for pt in resolved.points}


# --- SolarEdge (SunSpec) ---------------------------------------------------------


def test_solaredge_sunspec_profile_resolves_inverter_and_first_meter():
    from modbridge.modbus.sunspec import FoundModel, SunSpecMap, check_profile, resolve_profile

    p = _load("solaredge_sunspec")
    assert (p.defaults.port, p.defaults.unit_id) == (1502, 1)  # SetApp default port
    assert check_profile(p) == []
    assert {pt.sunspec_model for pt in p.points} == {1, 103, 203}
    assert all(pt.is_sunspec and pt.access == "r" for pt in p.points)

    # block addresses of the technical note (protocol addresses, base 0)
    with_meter = SunSpecMap(
        40000,
        [
            FoundModel(1, 40002, 65),
            FoundModel(103, 40069, 50),
            FoundModel(1, 40121, 65),
            FoundModel(203, 40188, 105),
        ],
    )
    resolved, _, problems = resolve_profile(p, with_meter)
    assert problems == []
    pts = {pt.id: pt for pt in resolved.points}
    assert pts["ac_leistung"].address == 40083  # I_AC_Power
    assert pts["energie_gesamt"].address == 40093  # I_AC_Energy_WH
    assert pts["temperatur_kuehlkoerper"].address == 40103  # I_Temp_Sink
    assert pts["betriebszustand"].address == 40107  # I_Status
    assert pts["seriennummer"].address < 40069  # the inverter's common block, not the meter's
    assert pts["zaehler_leistung"].address == 40206  # M_AC_Power
    assert pts["zaehler_energie_export"].address == 40226  # M_Exported
    assert pts["zaehler_energie_import"].address == 40234  # M_Imported

    resolved, _, problems = resolve_profile(p, SunSpecMap(40000, with_meter.models[:2]))
    assert len(problems) == 9 and all("203" in x for x in problems)
    assert "ac_leistung" in {pt.id for pt in resolved.points}


# --- Sigenergy ------------------------------------------------------------------


def test_sigenergy_profiles_are_read_only_input_registers_from_the_document():
    # Sigenergy Modbus Protocol V2.10: tables 5-1 (plant), 5-3 (inverter), 5-5 (AC charger)
    plant, inv, evac = (_load(f"sigenergy_{n}") for n in ("plant", "inverter", "ac_charger"))
    assert (plant.defaults.unit_id, plant.defaults.word_order, plant.defaults.gap_tolerance) == (
        247,
        "big",
        0,
    )
    for p in (plant, inv, evac):
        assert all(pt.access == "r" and pt.register_type.value == "input" for pt in p.points)
        assert all(pt.name_en for pt in p.points)
    assert (_addr(plant, "netz_leistung"), _addr(plant, "batterie_soc")) == (30005, 30014)
    assert (_addr(plant, "pv_leistung"), _addr(plant, "batterie_leistung")) == (30035, 30037)
    assert (_addr(plant, "netz_energie_bezug"), _addr(plant, "netz_energie_einspeisung")) == (
        30216,
        30220,
    )
    assert (_addr(inv, "seriennummer"), _addr(inv, "wirkleistung")) == (30515, 30587)
    assert (_addr(inv, "spannung_l1"), _addr(inv, "pv1_spannung"), _addr(inv, "pv_leistung")) == (
        31011,
        31027,
        31035,
    )
    assert (_addr(evac, "zustand"), _addr(evac, "ladeleistung")) == (32000, 32003)
    # reserved ranges of the document must never be read
    reserved = set(range(30073, 30083)) | set(range(30287, 30292)) | set(range(30554, 30566))
    for p in (plant, inv):
        for blocks in plan_reads(p).values():
            for block in blocks:
                assert not reserved & set(range(block.start, block.start + block.count))


def test_chint_ddsu666_is_read_only_with_the_submitted_addresses():
    # submitted by a user (CHINT document, checked against the display of the meter)
    p = _load("chint_ddsu666")
    assert all(pt.access == "r" and pt.register_type.value == "holding" for pt in p.points)
    assert all(pt.name_en for pt in p.points)
    assert (_addr(p, "spannung"), _addr(p, "strom"), _addr(p, "wirkleistung")) == (
        8192,
        8194,
        8196,
    )
    assert (_addr(p, "leistungsfaktor"), _addr(p, "frequenz")) == (8202, 8206)
    assert [_addr(p, f"energie_{n}") for n in ("gesamt", "bezug", "einspeisung")] == [
        16384,
        16394,
        16396,
    ]
    # the meter reports kW / kvar / kVA
    for pid in ("wirkleistung", "blindleistung", "scheinleistung"):
        assert next(pt for pt in p.points if pt.id == pid).scale == 1000


def test_chint_dtsu666_is_read_only_with_the_submitted_addresses():
    # submitted by a user (CHINT document, checked against the display of the meter)
    p = _load("chint_dtsu666")
    assert all(pt.access == "r" and pt.register_type.value == "holding" for pt in p.points)
    assert all(pt.name_en for pt in p.points)
    assert [_addr(p, f"spannung_l{n}") for n in (1, 2, 3)] == [8198, 8200, 8202]
    assert [_addr(p, f"strom_l{n}") for n in (1, 2, 3)] == [8204, 8206, 8208]
    assert (_addr(p, "wirkleistung"), _addr(p, "blindleistung")) == (8210, 8218)
    assert (_addr(p, "leistungsfaktor"), _addr(p, "frequenz")) == (8234, 8260)
    assert (_addr(p, "energie_bezug"), _addr(p, "energie_einspeisung")) == (4126, 4136)
    scales = {pt.id: pt.scale for pt in p.points}
    assert (scales["spannung_l1"], scales["strom_l1"], scales["wirkleistung"]) == (0.1, 0.001, 0.1)
    # confirmed by the submitter on the meter (9600 baud, address 18 = the unit id used)
    assert (_addr(p, "baudrate"), _addr(p, "modbus_adresse")) == (45, 46)


def test_huawei_sun2000_is_read_only_with_addresses_from_the_document():
    # Huawei "Solar Inverter Modbus Interface Definitions", issue 02 (2021-08-12)
    p = _load("huawei_sun2000")
    assert p.defaults.gap_tolerance == 0
    assert all(pt.access == "r" and pt.register_type.value == "holding" for pt in p.points)
    assert all(pt.name_en for pt in p.points)
    assert (_addr(p, "modell"), _addr(p, "seriennummer"), _addr(p, "nennleistung")) == (
        30000,
        30015,
        30073,
    )
    assert (_addr(p, "pv1_spannung"), _addr(p, "pv_leistung"), _addr(p, "wirkleistung")) == (
        32016,
        32064,
        32080,
    )
    assert (_addr(p, "ertrag_gesamt"), _addr(p, "ertrag_heute")) == (32106, 32114)
    # power meter: positive = feed-in, 37119 = energy fed to the grid, 37121 = from the grid
    assert (_addr(p, "netz_leistung"), _addr(p, "netz_energie_einspeisung")) == (37113, 37119)
    assert _addr(p, "netz_energie_bezug") == 37121
    assert (_addr(p, "speicher_soc"), _addr(p, "speicher_leistung")) == (37760, 37765)
    scales = {pt.id: pt.scale for pt in p.points}
    assert (scales["wirkleistung"], scales["strom_l1"], scales["speicher_soc"]) == (
        0.001,
        0.001,
        0.1,
    )
    # only documented registers are read
    documented = (
        set(range(30000, 30025))
        | {30073, 30074}
        | set(range(32016, 32020))
        | {32064, 32065}
        | set(range(32066, 32091))
        | set(range(32106, 32108))
        | {32114, 32115}
        | set(range(37100, 37123))
        | set(range(37132, 37138))
        | {37758, 37759, 37760}
        | set(range(37762, 37767))
        | set(range(37780, 37788))
    )
    for blocks in plan_reads(p).values():
        for block in blocks:
            assert set(range(block.start, block.start + block.count)) <= documented


# --- profiles written from manufacturer documents, not checked on a device --------


def _read_only_with_english_names(p):
    assert p.defaults.gap_tolerance == 0  # only documented registers are read
    assert all(pt.access == "r" and pt.write is None for pt in p.points)
    assert all(pt.name_en for pt in p.points)
    assert not p.todo_points


def test_idm_navigator_is_read_only_with_addresses_from_the_document():
    # iDM "Modbus TCP Navigatorregelung 2.0" 812170 Rev. 0: floats with the low register
    # first; RO values are input registers, RW values holding registers
    p = _load("idm_navigator")
    _read_only_with_english_names(p)
    assert (p.defaults.byte_order, p.defaults.word_order) == ("big", "little")
    by_id = {pt.id: pt for pt in p.points}
    assert (_addr(p, "aussentemperatur"), _addr(p, "waermespeicher_temperatur")) == (1000, 1008)
    assert (_addr(p, "wp_vorlauf"), _addr(p, "waermemenge_heizen")) == (1050, 1750)
    assert by_id["aussentemperatur"].register_type.value == "input"
    assert by_id["aussentemperatur"].type.value == "float32"
    assert by_id["hk_a_betriebsart"].register_type.value == "holding"
    assert (_addr(p, "hk_a_betriebsart"), _addr(p, "betriebsart_system")) == (1393, 1005)
    # values a building management system has to send are not in the profile
    assert not {pt.address for pt in p.points} & (set(range(1650, 1663)) | {1690, 1692, 1999})


def test_eastron_sdm630_uses_the_protocol_addresses_of_the_document():
    # Eastron "SDM630Modbus Smart Meter Modbus Protocol Implementation V1.8":
    # protocol address = 3xxxx number - 30001, floats, most significant register first,
    # at most 40 values (80 registers) in one request
    p = _load("eastron_sdm630")
    _read_only_with_english_names(p)
    assert (p.defaults.address_base, p.defaults.word_order, p.defaults.max_block) == (
        0,
        "big",
        80,
    )
    assert (_addr(p, "spannung_l1"), _addr(p, "strom_l3"), _addr(p, "wirkleistung")) == (
        0,
        10,
        52,
    )
    assert (_addr(p, "frequenz"), _addr(p, "energie_bezug")) == (70, 72)
    assert (_addr(p, "spannung_l1_l2"), _addr(p, "energie_einspeisung_l1")) == (200, 352)
    inputs = [pt for pt in p.points if pt.register_type.value == "input"]
    assert all(pt.type.value == "float32" and pt.address % 2 == 0 for pt in inputs)
    for blocks in plan_reads(p).values():
        assert all(block.count <= 80 and block.count % 2 == 0 for block in blocks)


def test_siemens_pac2200_is_read_only_with_offsets_from_the_manual():
    # Siemens "7KM PAC2200 Gerätehandbuch" 12/2022, table A-3: offset = protocol address,
    # Float = 2 registers, energy counters as Double = 4 registers in Wh
    p = _load("siemens_pac2200")
    _read_only_with_english_names(p)
    assert all(pt.register_type.value == "holding" for pt in p.points)
    by_id = {pt.id: pt for pt in p.points}
    assert (_addr(p, "spannung_l1"), _addr(p, "strom_l1"), _addr(p, "wirkleistung_l1")) == (
        1,
        13,
        25,
    )
    assert (_addr(p, "frequenz"), _addr(p, "wirkleistung"), _addr(p, "geraetestatus")) == (
        55,
        65,
        205,
    )
    counter = by_id["energie_bezug_t1"]
    assert (counter.address, counter.type.value, counter.scale) == (801, "float64", 0.001)
    assert counter.register_count == 4 and counter.unit == "kWh"
    assert _addr(p, "anschlussart") == 50001
    # the table lists the counters per tariff only: the totals are calculated
    assert {c.id for c in p.calculated} == {"energie_bezug", "energie_einspeisung"}
    # "a read command applied in the second register will generate an error code"
    starts = {pt.address for pt in p.points}
    for blocks in plan_reads(p).values():
        assert all(block.start in starts for block in blocks)


def test_dimplex_wpm_is_read_only_with_data_points_from_the_wiki():
    # Dimplex wiki "Modbus TCP - Datenpunktliste", WPM software L/M: "Register" are
    # holding registers, "Coil" are coils; temperatures in 0.1 °C
    p = _load("dimplex_wpm")
    _read_only_with_english_names(p)
    by_id = {pt.id: pt for pt in p.points}
    assert {pt.register_type.value for pt in p.points} == {"holding", "coil"}
    assert (_addr(p, "aussentemperatur"), _addr(p, "ruecklauf_soll")) == (1, 53)
    assert (_addr(p, "warmwasser_soll"), _addr(p, "laufzeit_verdichter_1")) == (58, 72)
    assert (_addr(p, "statusmeldung"), _addr(p, "betriebsmodus")) == (103, 5015)
    assert (by_id["aussentemperatur"].type.value, by_id["aussentemperatur"].scale) == (
        "int16",
        0.1,
    )
    assert by_id["verdichter_1"].register_type.value == "coil" and _addr(p, "verdichter_1") == 41
    assert by_id["statusmeldung"].options and by_id["betriebsmodus"].options
    # heat quantities come in three registers of four digits each
    assert _addr(p, "waermemenge_heizen_1_4") == 5096
    heating = next(c for c in p.calculated if c.id == "waermemenge_heizen")
    assert "waermemenge_heizen_9_12 * 100000000" in heating.formula
    assert "waermemenge_heizen_5_8 * 10000" in heating.formula


def test_oekofen_pelletronic_is_read_only_with_registers_of_home_automation():
    # ÖkoFEN "HomeAutomation Interface V2.08": one register per value, temperatures in
    # 1/10 °C; register 1 tells which of the four register maps the panel is set to
    p = _load("oekofen_pelletronic")
    _read_only_with_english_names(p)
    assert all(pt.register_type.value == "holding" for pt in p.points)
    assert all(pt.register_count == 1 for pt in p.points)
    by_id = {pt.id: pt for pt in p.points}
    assert _addr(p, "modbus_version") == 1 and by_id["modbus_version"].options[2]
    assert (_addr(p, "aussentemperatur"), _addr(p, "hk1_vorlauf"), _addr(p, "hk1_pumpe")) == (
        2,
        22,
        23,
    )
    assert (_addr(p, "ww1_soll"), _addr(p, "puffer1_oben")) == (54, 72)
    assert (_addr(p, "kessel_temperatur"), _addr(p, "kessel_status")) == (102, 105)
    assert (by_id["hk1_vorlauf"].type.value, by_id["hk1_vorlauf"].scale) == ("int16", 0.1)
    assert set(by_id["kessel_status"].options) == set(range(13))
    # the windows of the second heating circuit block, solar and eco are not read
    addresses = {pt.address for pt in p.points}
    assert not addresses & (set(range(30, 46)) | set(range(75, 98)) | set(range(110, 120)))


def test_carlo_gavazzi_em340_uses_the_physical_addresses_of_the_document():
    # Carlo Gavazzi "EM300 Series ... COMMUNICATION PROTOCOL" V2 R17: "physical address" is
    # the word address in the frame, INT32 with the low word first, Volt*10, Ampere*1000
    p = _load("carlo_gavazzi_em340")
    _read_only_with_english_names(p)
    assert (p.defaults.address_base, p.defaults.byte_order, p.defaults.word_order) == (
        0,
        "big",
        "little",
    )
    assert p.defaults.max_block == 50  # "maximum 50 registers (words) with a single request"
    by_id = {pt.id: pt for pt in p.points}
    assert (_addr(p, "spannung_l1"), _addr(p, "strom_l1"), _addr(p, "wirkleistung")) == (0, 12, 40)
    assert (_addr(p, "frequenz"), _addr(p, "energie_bezug"), _addr(p, "energie_einspeisung")) == (
        51,
        52,
        78,
    )
    assert (by_id["spannung_l1"].type.value, by_id["spannung_l1"].scale) == ("int32", 0.1)
    assert by_id["strom_l1"].scale == 0.001 and by_id["energie_bezug"].scale == 0.1
    assert (by_id["frequenz"].type.value, by_id["frequenz"].register_count) == ("int16", 1)
    # the identification code sits inside V L3-L1 and is left out
    assert by_id["spannung_l3_l1"].address == 10 and 11 not in {pt.address for pt in p.points}


def test_helios_easycontrols_3_reads_fixed_registers_only():
    # Helios "easyControls 3.0 - Modbus RTU" 25483-001 V03: holding registers, 16 bit,
    # temperatures in centi-Kelvin. (easyControls 2.x needs a write before every read
    # and cannot be a profile.)
    p = _load("helios_kwl_easycontrols")
    _read_only_with_english_names(p)
    assert all(pt.register_type.value == "holding" for pt in p.points)
    assert all(pt.type.value == "uint16" and pt.register_count == 1 for pt in p.points)
    by_id = {pt.id: pt for pt in p.points}
    assert (_addr(p, "ventilatorleistung"), _addr(p, "ablufttemperatur")) == (4353, 4354)
    assert (_addr(p, "zulufttemperatur"), _addr(p, "lueftungsprofil")) == (4358, 4609)
    supply = by_id["zulufttemperatur"]
    assert (supply.scale, supply.offset, supply.unit) == (0.01, -273.15, "°C")
    assert "RTU" in p.model


@pytest.mark.parametrize(
    "pid",
    [
        "idm_navigator",
        "eastron_sdm630",
        "siemens_pac2200",
        "dimplex_wpm",
        "oekofen_pelletronic",
        "carlo_gavazzi_em340",
        "helios_kwl_easycontrols",
    ],
)
def test_new_profiles_have_no_overlapping_points(pid):
    """Two points on the same register would be a copy mistake from the document."""
    p = _load(pid)
    used: dict[tuple[str, int], str] = {}
    for pt in p.points:
        size = 1 if pt.register_type.is_bit else pt.register_count
        for reg in range(pt.address, pt.address + size):
            key = (pt.register_type.value, reg)
            assert key not in used, (pt.id, used.get(key), reg)
            used[key] = pt.id
