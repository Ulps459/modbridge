"""Read-only Modbus proxy: cache, protocol answers, server (127.0.0.1 only)."""

import asyncio
import struct

import pytest
from pymodbus.client import AsyncModbusTcpClient

from modbridge.modbus import proxy
from modbridge.modbus.proxy import ProxyServer, RegisterCache, answer
from modbridge.profiles.model import RegisterType
from tests.conftest import free_port

H, INP, C = RegisterType.HOLDING, RegisterType.INPUT, RegisterType.COIL


def read_pdu(function, start, count):
    return struct.pack(">BHH", function, start, count)


def filled():
    cache = RegisterCache()
    cache.store(H, 100, [1, 2, 0xFFFF], 10)
    cache.store(INP, 0, [7], 10)
    cache.store(C, 8, [True, False, True, True, False, False, False, False, True], 10)
    return cache


def test_answers_registers_and_bits_from_the_cache():
    cache = filled()
    assert answer(read_pdu(3, 100, 3), cache) == bytes([3, 6, 0, 1, 0, 2, 0xFF, 0xFF])
    assert answer(read_pdu(3, 101, 1), cache) == bytes([3, 2, 0, 2])
    assert answer(read_pdu(4, 0, 1), cache) == bytes([4, 2, 0, 7])
    assert answer(read_pdu(1, 8, 9), cache) == bytes([1, 2, 0b00001101, 0b00000001])


def test_holding_and_input_registers_are_kept_apart():
    cache = filled()
    assert answer(read_pdu(4, 100, 1), cache) == bytes([0x84, proxy.ILLEGAL_ADDRESS])
    assert answer(read_pdu(2, 8, 1), cache) == bytes([0x82, proxy.ILLEGAL_ADDRESS])


@pytest.mark.parametrize(
    ("start", "count"),
    [(99, 1), (100, 4), (103, 1), (0, 1), (65535, 2)],
)
def test_registers_that_are_not_polled_are_refused(start, count):
    assert answer(read_pdu(3, start, count), filled()) == bytes([0x83, proxy.ILLEGAL_ADDRESS])


@pytest.mark.parametrize(
    "pdu",
    [
        struct.pack(">BHH", 5, 8, 0xFF00),  # write single coil
        struct.pack(">BHH", 6, 100, 42),  # write single register
        struct.pack(">BHHBH", 15, 8, 1, 1, 1),  # write multiple coils
        struct.pack(">BHHBH", 16, 100, 1, 2, 42),  # write multiple registers
        struct.pack(">BHHH", 22, 100, 0, 1),  # mask write register
        struct.pack(">BHHHHBH", 23, 100, 1, 100, 1, 2, 42),  # read/write multiple registers
        bytes([8, 0, 0, 0, 0]),  # diagnostics
        bytes([43, 14, 1, 0]),  # device identification
    ],
)
def test_writes_and_other_functions_are_always_refused(pdu):
    cache = filled()
    assert answer(pdu, cache) == bytes([pdu[0] | 0x80, proxy.ILLEGAL_FUNCTION])
    assert cache.read(H, 100, 3) == [1, 2, 0xFFFF]  # nothing changed


@pytest.mark.parametrize(
    "pdu",
    [read_pdu(3, 100, 0), read_pdu(3, 100, 126), read_pdu(1, 8, 2001), bytes([3, 0, 100])],
)
def test_malformed_requests(pdu):
    assert answer(pdu, filled()) == bytes([pdu[0] | 0x80, proxy.ILLEGAL_VALUE])
    assert answer(b"", filled()) == bytes([0x80, proxy.ILLEGAL_FUNCTION])


def test_old_values_are_not_handed_out(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(proxy.time, "monotonic", lambda: now[0])
    cache = RegisterCache()
    cache.store(H, 0, [5], 10)  # fast point
    cache.store(H, 1, [6], 60)  # slow point
    now[0] += 10 * proxy.MAX_AGE_FACTOR + proxy.MAX_AGE_EXTRA - 0.1
    assert cache.read(H, 0, 2) == [5, 6]
    now[0] += 0.2
    assert cache.read(H, 1, 1) == [6]
    assert answer(read_pdu(3, 0, 1), cache) == bytes([0x83, proxy.GATEWAY_NO_RESPONSE])
    assert answer(read_pdu(3, 0, 2), cache) == bytes([0x83, proxy.GATEWAY_NO_RESPONSE])
    cache.store(H, 0, [9], 10)  # polled again
    assert cache.read(H, 0, 2) == [9, 6]


def test_before_the_first_poll_the_device_counts_as_not_responding():
    cache = RegisterCache()
    assert answer(read_pdu(3, 100, 1), cache) == bytes([0x83, proxy.GATEWAY_NO_RESPONSE])
    cache.store(H, 100, [4], 10)
    assert answer(read_pdu(3, 100, 1), cache) == bytes([3, 2, 0, 4])
    assert answer(read_pdu(3, 99, 1), cache) == bytes([0x83, proxy.ILLEGAL_ADDRESS])


def test_offline_device_gives_no_values():
    cache = filled()
    cache.invalidate()
    assert answer(read_pdu(3, 100, 1), cache) == bytes([0x83, proxy.GATEWAY_NO_RESPONSE])
    assert answer(read_pdu(3, 99, 1), cache) == bytes([0x83, proxy.ILLEGAL_ADDRESS])
    cache.store(H, 100, [4], 10)
    assert cache.read(H, 100, 1) == [4]


@pytest.fixture
async def server():
    port = free_port()
    srv = ProxyServer("wr", 71, filled(), "127.0.0.1", port)
    stop = asyncio.Event()
    task = asyncio.create_task(srv.run(stop))
    for _ in range(100):
        if srv.listening:
            break
        await asyncio.sleep(0.01)
    yield srv, port
    stop.set()
    await asyncio.wait_for(task, 5)


async def test_server_with_a_real_modbus_client(server):
    srv, port = server
    client = AsyncModbusTcpClient("127.0.0.1", port=port, timeout=2)
    assert await client.connect()
    try:
        rr = await client.read_holding_registers(100, count=3, device_id=71)
        assert rr.registers == [1, 2, 0xFFFF]
        rr = await client.read_coils(8, count=9, device_id=71)
        assert rr.bits[:9] == [True, False, True, True, False, False, False, False, True]
        assert srv.status()["clients"] == 1

        rr = await client.write_register(100, 42, device_id=71)
        assert rr.isError() and rr.exception_code == proxy.ILLEGAL_FUNCTION
        rr = await client.write_coil(8, False, device_id=71)
        assert rr.isError() and rr.exception_code == proxy.ILLEGAL_FUNCTION
        rr = await client.read_holding_registers(500, count=1, device_id=71)
        assert rr.isError() and rr.exception_code == proxy.ILLEGAL_ADDRESS
        rr = await client.read_holding_registers(100, count=1, device_id=1)  # other unit id
        assert rr.isError() and rr.exception_code == proxy.GATEWAY_PATH_UNAVAILABLE
        assert srv.cache.read(H, 100, 3) == [1, 2, 0xFFFF]
    finally:
        client.close()
    status = srv.status()
    assert status["requests"] == 6 and status["refused"] == 4 and status["listening"]


async def test_server_survives_garbage_and_limits_clients(server, monkeypatch):
    _, port = server
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"GET / HTTP/1.1\r\n\r\n")
    await writer.drain()
    assert await asyncio.wait_for(reader.read(), 2) == b""  # closed, no answer
    writer.close()

    monkeypatch.setattr(proxy, "MAX_CLIENTS", 1)
    r1, w1 = await asyncio.open_connection("127.0.0.1", port)
    w1.write(struct.pack(">HHHB", 1, 0, 6, 71) + read_pdu(3, 100, 1))
    assert await asyncio.wait_for(r1.readexactly(11), 2) == bytes(
        [0, 1, 0, 0, 0, 5, 71, 3, 2, 0, 1]
    )
    r2, w2 = await asyncio.open_connection("127.0.0.1", port)
    assert await asyncio.wait_for(r2.read(), 2) == b""  # one too many
    for w in (w1, w2):
        w.close()


async def test_port_in_use_is_reported_not_fatal(server):
    _, port = server
    second = ProxyServer("zwei", 1, RegisterCache(), "127.0.0.1", port)
    await asyncio.wait_for(second.run(asyncio.Event()), 5)
    assert second.listening is False and str(port) in second.error
