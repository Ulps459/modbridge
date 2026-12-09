"""Register explorer: read raw registers (read only!) and show every decoding side by side.

Per register: hex, uint16, int16, bits, ASCII. For every pair of registers starting
at a row: uint32/int32/float32 in all four orders ABCD, CDAB, BADC, DCBA.
Only Modbus read function codes (FC01-FC04) are used.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from modbridge.modbus.client import DeviceClient
from modbridge.modbus.codec import decode_raw
from modbridge.modbus.planner import ReadBlock
from modbridge.profiles.model import DataType, RegisterType

ORDERS: dict[str, tuple[str, str]] = {  # name -> (byte_order, word_order)
    "ABCD": ("big", "big"),
    "CDAB": ("big", "little"),
    "BADC": ("little", "big"),
    "DCBA": ("little", "little"),
}
MAX_REGISTERS = 125
MAX_BITS = 2000


class ExplorerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=502, ge=1, le=65535)
    unit_id: int = Field(default=1, ge=0, le=255)
    framer: Literal["tcp", "rtu"] = "tcp"
    register_type: RegisterType = Field(default=RegisterType.HOLDING, alias="register")
    start: int = Field(default=0, ge=0, le=65535)
    count: int = Field(default=10, ge=1, le=MAX_BITS)

    @model_validator(mode="after")
    def _limits(self) -> ExplorerRequest:
        limit = MAX_BITS if self.register_type.is_bit else MAX_REGISTERS
        if self.count > limit:
            raise ValueError(
                f"Höchstens {limit} {'Bits' if self.register_type.is_bit else 'Register'}"
            )
        if self.start + self.count > 65536:
            raise ValueError("Adressbereich überschreitet 65535")
        return self


def _ascii(reg: int) -> str:
    chars = []
    for b in (reg >> 8, reg & 0xFF):
        chars.append(chr(b) if 32 <= b < 127 else "·")
    return "".join(chars)


def _float(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "NaN"
    return f"{value:.7g}"


def decode_table(register: RegisterType, start: int, values: list[Any]) -> list[dict[str, Any]]:
    """One row per address with all interpretations."""
    if register.is_bit:
        return [{"address": start + i, "value": bool(v)} for i, v in enumerate(values)]
    rows = []
    for i, reg in enumerate(values):
        row: dict[str, Any] = {
            "address": start + i,
            "hex": f"0x{reg:04X}",
            "uint16": reg,
            "int16": decode_raw([reg], DataType.INT16),
            "bits": f"{reg >> 8:08b} {reg & 0xFF:08b}",
            "ascii": _ascii(reg),
        }
        if i + 1 < len(values):
            pair = values[i : i + 2]
            for name, (bo, wo) in ORDERS.items():
                row[f"uint32_{name}"] = decode_raw(pair, DataType.UINT32, bo, wo)
                row[f"int32_{name}"] = decode_raw(pair, DataType.INT32, bo, wo)
                row[f"float32_{name}"] = _float(decode_raw(pair, DataType.FLOAT32, bo, wo))
        rows.append(row)
    return rows


async def read_registers(req: ExplorerRequest, client: DeviceClient | None = None) -> list[Any]:
    """Read the requested range. Uses `client` if given (an existing device connection,
    so no parallel connection to the same device), otherwise a short-lived one.

    If the device connection is down (the poller is waiting to reconnect), a short-lived
    connection is used as well - otherwise a device that fails could never be examined."""
    block = ReadBlock(req.register_type, req.start, req.count, "explorer", ())
    if client is not None and client.connected:
        return await client.read(block)
    temp = DeviceClient(
        req.host, req.port, req.unit_id, timeout=3.0, request_gap=0, framer=req.framer
    )
    try:
        await temp.connect()
        return await temp.read(block)
    finally:
        await temp.close()
