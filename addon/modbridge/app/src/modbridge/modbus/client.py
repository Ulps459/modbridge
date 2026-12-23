"""One Modbus TCP connection per device with timeouts and strictly sequential requests.

Many devices cannot handle parallel requests, so all requests of a device go
through one lock, with at least `request_gap` seconds between them.
`connect_delay`: some devices ignore a request that arrives right after the TCP
handshake - the first request of a new connection waits that long.
Reconnect/backoff policy lives in the poller; this class only reports errors.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from pymodbus import FramerType
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from modbridge.modbus.planner import ReadBlock
from modbridge.profiles.model import RegisterType

log = logging.getLogger(__name__)


class ModbusConnectionError(ConnectionError):
    """Device not reachable, timeout or broken connection."""


class ModbusUnconfirmedWrite(ModbusConnectionError):
    """A write request went out, but no valid answer came back - it may have taken effect."""


class ModbusReadError(Exception):
    """Device answered with a Modbus exception (e.g. 2 = illegal address)."""

    def __init__(self, block: ReadBlock, exception_code: int) -> None:
        self.block = block
        self.exception_code = exception_code
        super().__init__(
            f"Modbus-Exception {exception_code} bei {block.register_type} "
            f"{block.start}..{block.start + block.count - 1}"
        )


class ModbusWriteError(Exception):
    """Device rejected a write with a Modbus exception (e.g. 3 = illegal value)."""

    def __init__(self, address: int, exception_code: int) -> None:
        self.address = address
        self.exception_code = exception_code
        super().__init__(f"Gerät lehnt Schreiben ab (Modbus-Exception {exception_code})")


class Backoff:
    """Exponential backoff: 1, 2, 4, ... up to `maximum` seconds."""

    def __init__(self, initial: float = 1.0, maximum: float = 60.0) -> None:
        self.initial = initial
        self.maximum = maximum
        self._next = initial

    def next(self) -> float:
        delay = self._next
        self._next = min(self._next * 2, self.maximum)
        return delay

    def reset(self) -> None:
        self._next = self.initial


class DeviceClient:
    def __init__(
        self,
        host: str,
        port: int,
        unit_id: int,
        timeout: float = 3.0,
        request_gap: float = 0.02,
        framer: str = "tcp",
        connect_delay: float = 0.0,
    ) -> None:
        # "rtu": Modbus RTU frames (with CRC) over the TCP connection - what serial
        # converters without their own Modbus TCP gateway pass through
        self.framer = framer
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self.request_gap = request_gap
        self.connect_delay = connect_delay
        self._ready_at = 0.0  # no request before this time (monotonic)
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self._client: AsyncModbusTcpClient | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.connected

    async def connect(self) -> None:
        await self.close()
        # pymodbus' own reconnect is disabled (reconnect_delay=0); the poller decides.
        self._client = AsyncModbusTcpClient(
            self.host,
            port=self.port,
            framer=FramerType.RTU if self.framer == "rtu" else FramerType.SOCKET,
            timeout=self.timeout,
            retries=0,
            reconnect_delay=0,
        )
        try:
            ok = await asyncio.wait_for(self._client.connect(), timeout=self.timeout + 1)
        except (TimeoutError, OSError) as err:
            await self.close()
            raise ModbusConnectionError(
                f"Verbindung zu {self.host}:{self.port} fehlgeschlagen"
            ) from err
        if not ok:
            await self.close()
            raise ModbusConnectionError(f"Verbindung zu {self.host}:{self.port} fehlgeschlagen")
        self._ready_at = time.monotonic() + self.connect_delay

    async def _pace(self) -> None:
        """Wait until the next request may go out (call with the lock held)."""
        now = time.monotonic()
        wait = max(self.request_gap - (now - self._last_request), self._ready_at - now)
        if wait > 0:
            await asyncio.sleep(wait)

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    async def read(self, block: ReadBlock) -> list[int] | list[bool]:
        """Read one block; raises ModbusConnectionError or ModbusReadError."""
        async with self._lock:
            client = self._client
            if client is None or not client.connected:
                raise ModbusConnectionError("Nicht verbunden")
            await self._pace()
            try:
                rr = await self._request(client, block)
            except (ModbusException, TimeoutError, OSError) as err:
                await self.close()
                raise ModbusConnectionError(f"Lesefehler: {err}") from err
            finally:
                self._last_request = time.monotonic()
        if rr.isError():
            code = getattr(rr, "exception_code", None)
            if code is None:
                await self.close()
                raise ModbusConnectionError(f"Ungültige Antwort: {rr}")
            raise ModbusReadError(block, int(code))
        if block.register_type.is_bit:
            return list(rr.bits[: block.count])
        regs = list(rr.registers)
        if len(regs) != block.count:
            raise ModbusConnectionError(f"{block.count} Register erwartet, {len(regs)} erhalten")
        return regs

    async def write(
        self,
        register_type: RegisterType,
        address: int,
        values: list[int] | list[bool],
        multiple: bool = False,
    ) -> None:
        """Write coils (FC05) or holding registers (FC06 for one, FC16 for several).

        `multiple`: use FC16 for a single register as well (some devices lack FC06).

        Raises ModbusConnectionError or ModbusWriteError.
        """
        if not register_type.is_writable:
            raise ValueError(f"{register_type} ist nicht schreibbar")
        async with self._lock:
            client = self._client
            if client is None or not client.connected:
                raise ModbusConnectionError("Nicht verbunden")
            await self._pace()
            kwargs: dict[str, Any] = {"device_id": self.unit_id}
            try:
                if register_type is RegisterType.COIL:
                    if len(values) != 1:
                        raise ValueError("Es wird genau eine Coil geschrieben")
                    rr = await client.write_coil(address, bool(values[0]), **kwargs)
                elif len(values) == 1 and not multiple:
                    rr = await client.write_register(address, int(values[0]), **kwargs)
                else:
                    rr = await client.write_registers(address, [int(v) for v in values], **kwargs)
            except (ModbusException, TimeoutError, OSError) as err:
                await self.close()
                raise ModbusUnconfirmedWrite(f"Schreibfehler: {err}") from err
            finally:
                self._last_request = time.monotonic()
        if rr.isError():
            code = getattr(rr, "exception_code", None)
            if code is None:
                await self.close()
                raise ModbusConnectionError(f"Ungültige Antwort: {rr}")
            raise ModbusWriteError(address, int(code))

    async def _request(self, client: AsyncModbusTcpClient, block: ReadBlock) -> Any:
        kwargs: dict[str, Any] = {"count": block.count, "device_id": self.unit_id}
        match block.register_type:
            case RegisterType.COIL:
                return await client.read_coils(block.start, **kwargs)
            case RegisterType.DISCRETE_INPUT:
                return await client.read_discrete_inputs(block.start, **kwargs)
            case RegisterType.INPUT:
                return await client.read_input_registers(block.start, **kwargs)
            case RegisterType.HOLDING:
                return await client.read_holding_registers(block.start, **kwargs)
