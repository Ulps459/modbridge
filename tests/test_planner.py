"""Tests for the read block planner."""

from modbridge.modbus.planner import plan_reads, split_block
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, load_profile_file
from modbridge.profiles.model import Profile, RegisterType


def make(points, **defaults):
    return Profile.model_validate(
        {"id": "t", "manufacturer": "T", "model": "M", "defaults": defaults, "points": points}
    )


def pt(pid, address, type="uint16", register="holding", poll="normal", **kw):
    return {
        "id": pid,
        "name": pid,
        "register": register,
        "address": address,
        "type": type,
        "poll": poll,
        **kw,
    }


def spans(blocks):
    return [(b.register_type.value, b.start, b.count) for b in blocks]


def test_adjacent_points_merge():
    plan = plan_reads(make([pt("a", 0), pt("b", 1), pt("c", 2, "uint32")]))
    assert spans(plan["normal"]) == [("holding", 0, 4)]


def test_gap_within_tolerance_merges():
    plan = plan_reads(make([pt("a", 0), pt("b", 6)], gap_tolerance=5))
    assert spans(plan["normal"]) == [("holding", 0, 7)]


def test_gap_above_tolerance_splits():
    plan = plan_reads(make([pt("a", 0), pt("b", 7)], gap_tolerance=5))
    assert spans(plan["normal"]) == [("holding", 0, 1), ("holding", 7, 1)]


def test_gap_tolerance_zero_merges_only_adjacent():
    plan = plan_reads(make([pt("a", 0), pt("b", 1), pt("c", 3)], gap_tolerance=0))
    assert spans(plan["normal"]) == [("holding", 0, 2), ("holding", 3, 1)]


def test_max_block_respected():
    points = [pt(f"p{i}", i) for i in range(10)]
    plan = plan_reads(make(points, max_block=4))
    assert spans(plan["normal"]) == [("holding", 0, 4), ("holding", 4, 4), ("holding", 8, 2)]
    assert all(b.count <= 4 for b in plan["normal"])


def test_multi_register_point_not_split_by_max_block():
    plan = plan_reads(make([pt("a", 0), pt("s", 1, "string", length=8)], max_block=5))
    assert spans(plan["normal"]) == [("holding", 0, 1), ("holding", 1, 8)]


def test_overlapping_points_share_block():
    bits = {0: {"id": "b0", "name": "B0"}}
    plan = plan_reads(make([pt("raw", 5), pt("flags", 5, "bitfield", bits=bits)]))
    assert spans(plan["normal"]) == [("holding", 5, 1)]
    assert {p.id for p in plan["normal"][0].points} == {"raw", "flags"}


def test_separated_by_register_type_and_poll():
    plan = plan_reads(
        make(
            [
                pt("h", 0),
                pt("i", 1, register="input"),
                pt("f", 2, poll="fast"),
                pt("c", 0, "bool", register="coil"),
                pt("d", 0, "bool", register="discrete_input"),
            ]
        )
    )
    assert set(plan) == {"normal", "fast"}
    assert spans(plan["fast"]) == [("holding", 2, 1)]
    assert sorted(spans(plan["normal"])) == [
        ("coil", 0, 1),
        ("discrete_input", 0, 1),
        ("holding", 0, 1),
        ("input", 1, 1),
    ]


def test_coils_merge_by_bit():
    plan = plan_reads(
        make([pt("a", 0, "bool", register="coil"), pt("b", 3, "bool", register="coil")])
    )
    assert spans(plan["normal"]) == [("coil", 0, 4)]


def test_todo_points_ignored():
    plan = plan_reads(make([pt("a", "TODO"), pt("b", 2)]))
    assert spans(plan["normal"]) == [("holding", 2, 1)]


def test_address_base_one():
    plan = plan_reads(make([pt("a", 40001), pt("b", 40002)], address_base=1))
    assert spans(plan["normal"]) == [("holding", 40000, 2)]


def test_slice_for():
    prof = make([pt("a", 10), pt("b", 12, "uint32")])
    block = plan_reads(prof)["normal"][0]
    data = [1, 2, 3, 4]  # registers 10..13
    a, b = block.points
    assert block.slice_for(a, 0, data) == [1]
    assert block.slice_for(b, 0, data) == [3, 4]


def test_slice_for_bits():
    prof = make([pt("a", 0, "bool", register="coil"), pt("b", 2, "bool", register="coil")])
    block = plan_reads(prof)["normal"][0]
    assert block.slice_for(block.points[1], 0, [True, False, True, False]) == [True]


def test_split_block():
    prof = make([pt("a", 0), pt("b", 2, "uint32")])
    block = plan_reads(prof)["normal"][0]
    parts = split_block(block, 0)
    assert spans(parts) == [("holding", 0, 1), ("holding", 2, 2)]
    assert all(len(p.points) == 1 for p in parts)


def test_demo_profile_plan():
    prof = load_profile_file(BUNDLED_PROFILE_DIR / "demo_heatpump.yaml")
    plan = plan_reads(prof)
    planned = {p.id for blocks in plan.values() for b in blocks for p in b.points}
    assert planned == {p.id for p in prof.active_points}
    for blocks in plan.values():
        for b in blocks:
            assert b.count <= prof.defaults.max_block
    fast_input = [b for b in plan["fast"] if b.register_type is RegisterType.INPUT]
    assert spans(fast_input) == [("input", 1, 2), ("input", 10, 4)]
