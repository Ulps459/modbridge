"""Network scan for ports 502/1502, unit-id probing, SunSpec detection, profile suggestion.

Read only: only TCP connects and Modbus read requests (FC03) are sent.
Safety limits: IPv4, private or loopback networks only, at most 256 addresses,
limited parallelism, short timeouts.

A unit counts as present if it answers with data or with Modbus exception 1/2/3
("device there, but this request is not possible"). Exceptions 4/10/11 and
timeouts count as "not present" (typical gateway answers for unknown units).

RTU over TCP: a transparent RS485 converter passes the bytes through and does not answer
Modbus TCP frames at all. If no unit answers on an open port, the same units are asked
once more with RTU frames (longer timeout - a serial bus is slow).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from modbridge.modbus.client import DeviceClient, ModbusConnectionError, ModbusReadError
from modbridge.modbus.planner import ReadBlock
from modbridge.modbus.sunspec import detect, read_common
from modbridge.profiles.loader import ProfileLibrary
from modbridge.profiles.model import RegisterType

log = logging.getLogger(__name__)

DEFAULT_PORTS = (502, 1502)
DEFAULT_UNIT_IDS = (1, 0, 3, 71, 126, 247)
MAX_ADDRESSES = 256
PRESENT_EXCEPTIONS = {1, 2, 3}
RTU_TIMEOUT = 1.0  # at least: request and answer travel over a serial line


class ScanError(ValueError):
    """Invalid scan request; message is meant for the user (German)."""


@dataclass
class ScanResult:
    host: str
    port: int
    units: list[int] = field(default_factory=list)
    framer: str = "tcp"  # "rtu": the units answered RTU frames only (transparent converter)
    sunspec_unit: int | None = None
    sunspec: dict[str, Any] | None = None  # base, models, manufacturer, model, serial, version
    suggestions: list[str] = field(default_factory=list)
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_network(text: str) -> ipaddress.IPv4Network:
    """Validate the scan target: IPv4, private/loopback, at most MAX_ADDRESSES addresses."""
    try:
        net = ipaddress.ip_network(text.strip(), strict=False)
    except ValueError as err:
        raise ScanError(f"Ungültiges Netz {text!r} (Beispiel: 192.168.1.0/24)") from err
    if not isinstance(net, ipaddress.IPv4Network):
        raise ScanError("Nur IPv4-Netze werden gescannt")
    if not (net.is_private or net.is_loopback) or net.is_link_local:
        raise ScanError(f"{net} ist kein privates Netz – gescannt werden nur lokale Netze")
    if net.num_addresses > MAX_ADDRESSES:
        raise ScanError(f"{net} ist zu groß – höchstens /24 ({MAX_ADDRESSES} Adressen)")
    return net


def _hosts(net: ipaddress.IPv4Network) -> list[str]:
    hosts = list(net.hosts()) if net.num_addresses > 2 else list(net)
    return [str(h) for h in hosts]


async def _port_open(host: str, port: int, timeout: float) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


async def _unit_present(
    host: str, port: int, unit: int, timeout: float, framer: str = "tcp"
) -> bool:
    client = DeviceClient(host, port, unit, timeout=timeout, request_gap=0, framer=framer)
    try:
        await client.connect()
        await client.read(ReadBlock(RegisterType.HOLDING, 0, 1, "scan", ()))
        return True
    except ModbusReadError as err:
        return err.exception_code in PRESENT_EXCEPTIONS
    except ModbusConnectionError:
        return False
    finally:
        await client.close()


async def _sunspec_info(
    host: str, port: int, unit: int, timeout: float, framer: str = "tcp"
) -> dict[str, Any] | None:
    client = DeviceClient(host, port, unit, timeout=timeout, request_gap=0, framer=framer)
    try:
        await client.connect()
        smap = await detect(client)
        if smap is None:
            return None
        common = await read_common(client, smap)
        return {
            "base": smap.base,
            "models": [m.id for m in smap.models],
            "manufacturer": common.get("Mn", ""),
            "model": common.get("Md", ""),
            "serial": common.get("SN", ""),
            "version": common.get("Vr", ""),
        }
    except (ModbusConnectionError, ModbusReadError):
        return None
    finally:
        await client.close()


def suggest_profiles(result: ScanResult, library: ProfileLibrary | None) -> list[str]:
    """Profile ids that fit: SunSpec manufacturer matches, or default port/unit match."""
    if library is None:
        return []
    found: list[str] = []
    manufacturer = (result.sunspec or {}).get("manufacturer", "").lower()
    for pid, prof in sorted(library.profiles.items()):
        uses_sunspec = any(p.is_sunspec for p in prof.points)
        if result.sunspec and uses_sunspec and manufacturer:
            ours = prof.manufacturer.lower()
            if ours in manufacturer or manufacturer in ours:
                found.append(pid)
    return found


async def scan(
    network: str,
    ports: Iterable[int] = DEFAULT_PORTS,
    unit_ids: Iterable[int] = DEFAULT_UNIT_IDS,
    library: ProfileLibrary | None = None,
    timeout: float = 0.5,
    concurrency: int = 32,
    progress: Callable[[str], None] | None = None,
    rtu: bool = True,
) -> list[ScanResult]:
    """Scan `network` (read only). Returns one result per open host:port.

    `rtu`: ask a port where no unit answers Modbus TCP once more with RTU frames.
    """
    net = parse_network(network)
    ports = sorted({int(p) for p in ports if 1 <= int(p) <= 65535})
    unit_ids = list(dict.fromkeys(int(u) for u in unit_ids if 0 <= int(u) <= 255))
    if not ports or not unit_ids:
        raise ScanError("Mindestens ein Port und eine Unit-ID angeben")
    hosts = _hosts(net)
    started = time.monotonic()
    log.info("Scanner: %s (%d Adressen), Ports %s, Unit-IDs %s", net, len(hosts), ports, unit_ids)
    sem = asyncio.Semaphore(concurrency)

    async def check(host: str, port: int) -> tuple[str, int] | None:
        async with sem:
            return (host, port) if await _port_open(host, port, timeout) else None

    endpoints = [e for e in await asyncio.gather(*(check(h, p) for h in hosts for p in ports)) if e]
    if progress:
        progress(f"{len(endpoints)} offene Modbus-Ports gefunden, prüfe Unit-IDs …")

    async def probe(host: str, port: int) -> ScanResult:
        result = ScanResult(host, port)
        async with sem:
            try:
                # sequential per device - many devices dislike parallel requests
                for unit in unit_ids:
                    if await _unit_present(host, port, unit, timeout):
                        result.units.append(unit)
                if not result.units and rtu:
                    slow = max(timeout, RTU_TIMEOUT)
                    for unit in unit_ids:
                        if unit and await _unit_present(host, port, unit, slow, "rtu"):
                            result.units.append(unit)
                    if result.units:
                        result.framer = "rtu"
                for unit in result.units[:3]:
                    info = await _sunspec_info(host, port, unit, max(timeout, 1.0), result.framer)
                    if info:
                        result.sunspec, result.sunspec_unit = info, unit
                        break
            except Exception as err:  # never let one device break the scan
                result.error = str(err)
        result.suggestions = suggest_profiles(result, library)
        return result

    results = await asyncio.gather(*(probe(h, p) for h, p in endpoints))
    results.sort(key=lambda r: (ipaddress.ip_address(r.host), r.port))
    log.info("Scanner fertig nach %.1f s: %d Endpunkt(e)", time.monotonic() - started, len(results))
    return list(results)
