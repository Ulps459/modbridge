"""Group profile points into read blocks per register type and poll class.

Points of the same register type and poll class are sorted by address and merged
into one block as long as
- the gap between them is at most `gap_tolerance` registers, and
- the block does not exceed `max_block` registers.
Overlapping points (e.g. a bitfield and a uint16 on the same address) share a block.
Points without a fixed address (TODO, SunSpec) are not planned.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from modbridge.profiles.model import Point, Profile, RegisterType


@dataclass(frozen=True)
class ReadBlock:
    register_type: RegisterType
    start: int  # protocol address
    count: int  # registers (or bits for coils / discrete inputs)
    poll: str
    points: tuple[Point, ...]

    def slice_for(self, point: Point, address_base: int, data: Sequence[Any]) -> list[Any]:
        """Part of the block data that belongs to `point`."""
        offset = point.protocol_address(address_base) - self.start
        size = 1 if self.register_type.is_bit else point.register_count
        return list(data[offset : offset + size])


def _point_span(point: Point, address_base: int) -> tuple[int, int]:
    start = point.protocol_address(address_base)
    size = 1 if point.register_type.is_bit else point.register_count
    return start, start + size  # end exclusive


def plan_reads(profile: Profile) -> dict[str, list[ReadBlock]]:
    """Read blocks per poll class, each list sorted by register type and address."""
    d = profile.defaults
    groups: dict[tuple[str, RegisterType], list[Point]] = defaultdict(list)
    for p in profile.active_points:
        if not p.is_readable:
            continue  # write-only register: the device would answer with an error
        groups[(p.poll, p.register_type)].append(p)

    plan: dict[str, list[ReadBlock]] = defaultdict(list)
    for (poll, rtype), points in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1].value)):
        points.sort(key=lambda p: _point_span(p, d.address_base))
        current: list[Point] = []
        cur_start = cur_end = 0
        for p in points:
            start, end = _point_span(p, d.address_base)
            if current:
                gap = start - cur_end
                new_end = max(cur_end, end)
                if gap <= d.gap_tolerance and new_end - cur_start <= d.max_block:
                    current.append(p)
                    cur_end = new_end
                    continue
                plan[poll].append(_block(rtype, cur_start, cur_end, poll, current))
            current, cur_start, cur_end = [p], start, end
        if current:
            plan[poll].append(_block(rtype, cur_start, cur_end, poll, current))
    return dict(plan)


def split_block(block: ReadBlock, address_base: int) -> list[ReadBlock]:
    """One block per point; used when a device rejects a merged block."""
    result = []
    for p in block.points:
        start, end = _point_span(p, address_base)
        result.append(_block(block.register_type, start, end, block.poll, [p]))
    return result


def point_block(point: Point, address_base: int) -> ReadBlock:
    """Read block for a single point (used for read-back after a write)."""
    start, end = _point_span(point, address_base)
    return _block(point.register_type, start, end, point.poll, [point])


def _block(rtype: RegisterType, start: int, end: int, poll: str, points: list[Point]) -> ReadBlock:
    return ReadBlock(rtype, start, end - start, poll, tuple(points))
