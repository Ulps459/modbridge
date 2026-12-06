"""Read-only Modbus TCP proxy: other programs read a device through modbridge.

Many devices accept only a few Modbus connections. With `proxy_port` set for a device,
modbridge opens a Modbus TCP server on that port. It answers read requests (function
codes 1-4) from the registers the poller has read last - the device itself gets no
additional requests.

Rules (see CLAUDE.md):
- Read only. Every write request and every other function code is refused with
  exception 1 (illegal function). Writing stays with the write guard (MQTT / web UI).
- Only registers that modbridge polls itself. Anything else: exception 2 (illegal data
  address). Nothing is passed through to the device.
- No stale data. Values older than their poll interval allows, or of a device that is
  offline: exception 11 (gateway target device failed to respond).
- The unit id must be the one of the device, else exception 10 (gateway path unavailable).
- Off by default; one port per device. Modbus has no login - whoever reaches the port
  can read these values.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import time
from typing import Any

from modbridge.profiles.model import RegisterType

log = logging.getLogger(__name__)

ILLEGAL_FUNCTION = 0x01
ILLEGAL_ADDRESS = 0x02
ILLEGAL_VALUE = 0x03
GATEWAY_PATH_UNAVAILABLE = 0x0A
GATEWAY_NO_RESPONSE = 0x0B

READ_FUNCTIONS = {
    1: RegisterType.COIL,
    2: RegisterType.DISCRETE_INPUT,
    3: RegisterType.HOLDING,
    4: RegisterType.INPUT,
}
MAX_BITS = 2000
MAX_REGISTERS = 125
MAX_CLIENTS = 8
IDLE_TIMEOUT = 300.0
MAX_AGE_FACTOR = 3.0  # a value may be this many poll intervals old ...
MAX_AGE_EXTRA = 5.0  # ... plus this many seconds


class CacheMiss(Exception):
    """The request cannot be answered from the cache; `code` is the Modbus exception."""

    def __init__(self, code: int) -> None:
        super().__init__(f"Modbus exception {code}")
        self.code = code


class RegisterCache:
    """Raw registers and bits as last read by the poller, each with an expiry time."""

    def __init__(self) -> None:
        self._data: dict[RegisterType, dict[int, tuple[int, float]]] = {}

    def store(
        self, register_type: RegisterType, start: int, values: list[Any], poll_interval: float
    ) -> None:
        expires = time.monotonic() + poll_interval * MAX_AGE_FACTOR + MAX_AGE_EXTRA
        table = self._data.setdefault(register_type, {})
        for offset, value in enumerate(values):
            table[start + offset] = (int(value), expires)

    def invalidate(self) -> None:
        """Device offline: keep the known addresses, but hand out no values."""
        for table in self._data.values():
            for address, (value, _) in table.items():
                table[address] = (value, 0.0)

    def read(self, register_type: RegisterType, start: int, count: int) -> list[int]:
        if not self._data:  # nothing read yet (just started, or device never reached)
            raise CacheMiss(GATEWAY_NO_RESPONSE)
        table = self._data.get(register_type, {})
        now = time.monotonic()
        values = []
        stale = False
        for address in range(start, start + count):
            entry = table.get(address)
            if entry is None:
                raise CacheMiss(ILLEGAL_ADDRESS)
            stale = stale or entry[1] < now
            values.append(entry[0])
        if stale:
            raise CacheMiss(GATEWAY_NO_RESPONSE)
        return values


def answer(pdu: bytes, cache: RegisterCache) -> bytes:
    """Response PDU for a request PDU. Never raises."""
    if not pdu:
        return bytes([0x80, ILLEGAL_FUNCTION])
    function = pdu[0]
    register_type = READ_FUNCTIONS.get(function)
    if register_type is None:  # writes and everything else
        return bytes([function | 0x80, ILLEGAL_FUNCTION])
    if len(pdu) != 5:
        return bytes([function | 0x80, ILLEGAL_VALUE])
    start, count = struct.unpack(">HH", pdu[1:5])
    limit = MAX_BITS if register_type.is_bit else MAX_REGISTERS
    if not 1 <= count <= limit:
        return bytes([function | 0x80, ILLEGAL_VALUE])
    if start + count > 0x10000:
        return bytes([function | 0x80, ILLEGAL_ADDRESS])
    try:
        values = cache.read(register_type, start, count)
    except CacheMiss as miss:
        return bytes([function | 0x80, miss.code])
    if register_type.is_bit:
        packed = bytearray((count + 7) // 8)
        for i, bit in enumerate(values):
            if bit:
                packed[i // 8] |= 1 << (i % 8)
        data = bytes(packed)
    else:
        data = b"".join(struct.pack(">H", v & 0xFFFF) for v in values)
    return bytes([function, len(data)]) + bytes(data)


class ProxyServer:
    """Modbus TCP server of one device, answering from its RegisterCache."""

    def __init__(
        self, device_id: str, unit_id: int, cache: RegisterCache, host: str, port: int
    ) -> None:
        self.device_id = device_id
        self.unit_id = unit_id
        self.cache = cache
        self.host = host
        self.port = port
        self.listening = False
        self.requests = 0
        self.refused = 0
        self.error: str | None = None
        self._clients: set[asyncio.StreamWriter] = set()

    @property
    def clients(self) -> int:
        return len(self._clients)

    def status(self) -> dict[str, Any]:
        return {
            "port": self.port,
            "listening": self.listening,
            "clients": self.clients,
            "requests": self.requests,
            "refused": self.refused,
            "error": self.error,
        }

    async def run(self, stop: asyncio.Event) -> None:
        try:
            server = await asyncio.start_server(self._client, self.host, self.port)
        except OSError as err:
            self.error = f"Port {self.port} nicht nutzbar: {err}"
            log.error("%s: Modbus-Proxy startet nicht – %s", self.device_id, self.error)
            return
        self.listening = True
        log.info(
            "%s: Modbus-Proxy (nur lesend) auf Port %d, Unit-ID %d",
            self.device_id,
            self.port,
            self.unit_id,
        )
        try:
            await stop.wait()
        finally:
            self.listening = False
            server.close()
            for writer in list(self._clients):
                writer.close()
            with contextlib.suppress(Exception):
                await server.wait_closed()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        if len(self._clients) >= MAX_CLIENTS:
            log.warning(
                "%s: Modbus-Proxy: zu viele Verbindungen, %s abgewiesen", self.device_id, peer
            )
            writer.close()
            return
        self._clients.add(writer)
        log.info("%s: Modbus-Proxy: Verbindung von %s", self.device_id, peer)
        try:
            while True:
                header = await asyncio.wait_for(reader.readexactly(7), IDLE_TIMEOUT)
                transaction, protocol, length, unit = struct.unpack(">HHHB", header)
                if protocol != 0 or not 2 <= length <= 254:
                    break  # not Modbus TCP
                pdu = await asyncio.wait_for(reader.readexactly(length - 1), IDLE_TIMEOUT)
                if unit != self.unit_id:
                    reply = bytes([pdu[0] | 0x80, GATEWAY_PATH_UNAVAILABLE])
                else:
                    reply = answer(pdu, self.cache)
                self.requests += 1
                if reply[0] & 0x80:
                    self.refused += 1
                writer.write(struct.pack(">HHHB", transaction, 0, len(reply) + 1, unit) + reply)
                await writer.drain()
        except (asyncio.IncompleteReadError, TimeoutError, OSError):
            pass
        finally:
            self._clients.discard(writer)
            writer.close()
