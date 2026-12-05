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


def test_weider_read_only_and_slow():
    p = _load("weider_wp")
    assert all(pt.access == "r" for pt in p.points)
    assert {pt.poll for pt in p.points} == {"slow"}  # device updates every 60 s
    assert all(pt.type in ("int16", "bitfield") for pt in p.points)


# --- simulator round trip ------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("pid", ["kostal_ksem", "weider_wp"])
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
                    decode_point(pt, profile.defaults, b.slice_for(pt, 0, rr.registers))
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


def test_keba_p30_is_read_only_and_reads_one_value_per_request():
    p = _load("keba_p30")
    assert p.defaults.unit_id == 255
    assert p.defaults.max_block == 2
    assert all(pt.access == "r" for pt in p.points)
    assert all(pt.address < 5000 for pt in p.points)  # write-only registers are left out
    blocks = [b for bl in plan_reads(p).values() for b in bl]
    assert all(b.count == 2 and len(b.points) == 1 for b in blocks)


def test_victron_gx_reads_the_system_service_only():
    p = _load("victron_gx")
    assert p.defaults.unit_id == 100
    assert all(pt.access == "r" for pt in p.points)
    assert all(800 <= pt.address <= 866 for pt in p.points)
    soc = next(pt for pt in p.points if pt.id == "batterie_soc")
    assert (soc.address, soc.unit) == (843, "%")
