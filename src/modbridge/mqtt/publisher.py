"""Publish point states and availability to MQTT.

- States and availability are retained and only sent when the payload changes;
  every REFRESH_INTERVAL all retained states are sent again.
- bridge/status uses a Last Will ("offline"); on start "online".
- Discovery is sent on every (re)connect and again when HA announces
  `<discovery_prefix>/status = online` (HA restart).
- While the broker is unreachable, the latest values are kept and sent after
  the reconnect (exponential backoff up to 60 s).

The poller calls publish_* synchronously; sending happens in `run()`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import ssl
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any

import aiomqtt

from modbridge.config import DeviceConfig, MqttConfig
from modbridge.modbus.client import Backoff
from modbridge.modbus.codec import DecodedValue, option_label
from modbridge.mqtt.discovery import OFF, ON, bridge_discovery, device_discovery
from modbridge.mqtt.topics import Topics
from modbridge.profiles.model import DataType, Point, Profile

log = logging.getLogger(__name__)

REFRESH_INTERVAL = 300.0
Handler = Callable[[aiomqtt.Message], Awaitable[None]]
NONE_PAYLOAD = "None"  # HA MQTT treats "None" as unknown state


def format_value(point: Point, value: DecodedValue) -> str:
    """Engineering value -> MQTT payload (bool ON/OFF, enum label, rounded number)."""
    if value is None:
        return NONE_PAYLOAD
    if isinstance(value, bool):
        return ON if value else OFF
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        raise TypeError("bitfields are expanded per bit")
    if point.options:
        label = option_label(point, value)
        # a value without label is unknown: Home Assistant rejects states outside the options
        return label if label is not None else NONE_PAYLOAD
    if isinstance(value, float):
        if point.precision is not None:
            return f"{value:.{point.precision}f}"
        return repr(value)
    return str(value)


@dataclass
class _Message:
    payload: str
    retain: bool
    qos: int = 0


class MqttPublisher:
    def __init__(
        self,
        cfg: MqttConfig,
        devices: list[tuple[DeviceConfig, Profile]],
        write_lock: bool = False,
        dry_run: bool = True,
        client_factory: Callable[..., aiomqtt.Client] = aiomqtt.Client,
        refresh_interval: float = REFRESH_INTERVAL,
    ) -> None:
        self.cfg = cfg
        self.topics = Topics(cfg.base_topic)
        self.devices = devices
        self._client_factory = client_factory
        self.refresh_interval = refresh_interval
        self._retained: dict[str, str] = {}  # last value of every retained topic
        # device id -> firmware / serial number read from points with `device_info`
        self._device_info: dict[str, dict[str, str]] = {}
        # device id -> points without discovery: SunSpec points, until the poller knows
        # which of them the device has; afterwards only the ones it does not have
        self._unannounced: dict[str, set[str]] = {}
        self._pending: dict[str, _Message] = {}
        self._wakeup = asyncio.Event()
        self.connected = False
        self._handlers: list[tuple[str, Handler]] = []
        self._handler_tasks: set[asyncio.Task[None]] = set()
        self.publish_write_lock(write_lock)
        self._set_retained(self.topics.dry_run, ON if dry_run else OFF, qos=1)
        for device, profile in devices:
            self._default_offline(device.id)
            self._hold_sunspec(device.id, profile)

    # --- StateSink (called by pollers) ----------------------------------------

    def publish_point(self, device_id: str, point: Point, value: DecodedValue) -> None:
        if point.type is DataType.BITFIELD and isinstance(value, dict):
            assert point.bits is not None
            for bit in point.bits.values():
                self._set_retained(
                    self.topics.state(device_id, bit.id), ON if value[bit.id] else OFF
                )
            return
        self._set_retained(self.topics.state(device_id, point.id), format_value(point, value))
        if point.device_info and isinstance(value, str) and value.strip():
            info = self._device_info.setdefault(device_id, {})
            if info.get(point.device_info) != value.strip():
                info[point.device_info] = value.strip()
                self._announce(device_id)  # device info is part of every discovery message

    def publish_availability(self, device_id: str, online: bool) -> None:
        payload = "online" if online else "offline"
        self._set_retained(self.topics.availability(device_id), payload, qos=1)

    def publish_sunspec(self, device_id: str, absent: Collection[str]) -> None:
        """The poller knows the SunSpec models of the device: announce its SunSpec points.

        `absent`: points whose model or field the device does not have. They get no
        entity; an entity an older version created for them is removed.
        """
        entry = next((e for e in self.devices if e[0].id == device_id), None)
        if entry is None:
            return
        self._unannounced[device_id] = set(absent)
        prefix = self.cfg.discovery_prefix
        keep = {t for t, _ in device_discovery(self.topics, prefix, *entry, skip=absent)}
        for topic, _ in device_discovery(self.topics, prefix, *entry):
            if topic not in keep:
                self.clear_retained(topic)
        self._announce(device_id)

    def _hold_sunspec(self, device_id: str, profile: Profile) -> None:
        self._unannounced[device_id] = {p.id for p in profile.points if p.is_sunspec}

    def _default_offline(self, device_id: str) -> None:
        """A device counts as offline until its poller has read it. This replaces the
        "online" the broker still keeps from the previous run, so Home Assistant does
        not show values from before the restart as current."""
        if self.topics.availability(device_id) not in self._retained:
            self.publish_availability(device_id, False)

    def publish_diag(self, device_id: str, diag: dict[str, Any]) -> None:
        self._queue(self.topics.diag(device_id), _Message(json.dumps(diag), retain=False))

    # --- bridge, results, commands ---------------------------------------------------

    def publish_write_lock(self, active: bool) -> None:
        self._set_retained(self.topics.write_lock, ON if active else OFF, qos=1)

    def publish_result(self, device_id: str, key: str, payload: dict[str, Any]) -> None:
        self._queue(
            self.topics.result(device_id, key), _Message(json.dumps(payload), retain=False, qos=1)
        )

    def clear_retained(self, topic: str) -> None:
        """Delete a retained message on the broker (empty retained payload)."""
        self._queue(topic, _Message("", retain=True, qos=1))

    def _announce(self, device_id: str) -> None:
        """Queue the discovery messages of one device (again)."""
        entry = next((e for e in self.devices if e[0].id == device_id), None)
        if entry is None:
            return
        info = self._device_info.get(device_id)
        for topic, payload in device_discovery(
            self.topics,
            self.cfg.discovery_prefix,
            *entry,
            info,
            self.cfg.language,
            self._unannounced.get(device_id, ()),
        ):
            message = _Message(json.dumps(payload, ensure_ascii=False), retain=True, qos=1)
            self._queue(topic, message)

    def set_device(self, device: DeviceConfig, profile: Profile, announce: bool = True) -> None:
        """Add a device or replace it after a change of its settings or profile.

        Entities and states that no longer exist are deleted on the broker; everything
        else is kept, so Home Assistant updates the existing entities in place.
        announce=False: discovery is only sent with the next (re)connect.
        """
        discovery = dict(device_discovery(self.topics, self.cfg.discovery_prefix, device, profile))
        old = next((e for e in self.devices if e[0].id == device.id), None)
        if old is not None:
            self.devices.remove(old)
            keep = {self.topics.availability(device.id)}
            for point in profile.all_points:
                if not point.is_todo:
                    keys = [b.id for b in point.bits.values()] if point.bits else [point.id]
                    keep.update(self.topics.state(device.id, key) for key in keys)
            prefix = f"{self.cfg.base_topic}/{device.id}/"
            stale = [
                t
                for t, _ in device_discovery(self.topics, self.cfg.discovery_prefix, *old)
                if t not in discovery
            ]
            stale += [t for t in self._retained if t.startswith(prefix) and t not in keep]
            for topic in stale:
                self._retained.pop(topic, None)
                self.clear_retained(topic)
        self.devices.append((device, profile))
        self._default_offline(device.id)
        self._hold_sunspec(device.id, profile)
        kinds = {p.device_info for p in profile.points}
        known = self._device_info.get(device.id, {})
        self._device_info[device.id] = {k: v for k, v in known.items() if k in kinds}
        if announce:
            self._announce(device.id)

    def remove_device(self, device_id: str) -> None:
        """Forget a device: delete its discovery entries and retained states on the broker.

        An empty retained discovery payload removes the entities from Home Assistant.
        The poller of the device must already be stopped.
        """
        entry = next((e for e in self.devices if e[0].id == device_id), None)
        if entry is None:
            return
        self.devices.remove(entry)
        self._device_info.pop(device_id, None)
        self._unannounced.pop(device_id, None)
        prefix = f"{self.cfg.base_topic}/{device_id}/"
        topics = [t for t, _ in device_discovery(self.topics, self.cfg.discovery_prefix, *entry)]
        topics += [t for t in self._retained if t.startswith(prefix)]
        for topic in [t for t in self._pending if t.startswith(prefix)]:
            del self._pending[topic]  # unsent states, diag, results
        for topic in topics:
            self._retained.pop(topic, None)
            self.clear_retained(topic)

    def add_handler(self, topic_filter: str, handler: Handler) -> None:
        """Subscribe `topic_filter` on every (re)connect and pass matching messages to `handler`."""
        self._handlers.append((topic_filter, handler))

    # --- queueing ---------------------------------------------------------------

    def _set_retained(self, topic: str, payload: str, qos: int = 0) -> None:
        if self._retained.get(topic) == payload:
            return
        self._retained[topic] = payload
        self._queue(topic, _Message(payload, retain=True, qos=qos))

    def _queue(self, topic: str, message: _Message) -> None:
        self._pending[topic] = message  # newer value replaces an unsent older one
        self._wakeup.set()

    def _queue_all_retained(self) -> None:
        for topic, payload in self._retained.items():
            self._pending.setdefault(topic, _Message(payload, retain=True))
        self._wakeup.set()

    # --- connection loop ----------------------------------------------------------

    def _make_client(self) -> aiomqtt.Client:
        password = self.cfg.password.get_secret_value() if self.cfg.password else None
        tls: dict[str, Any] = {}
        if self.cfg.tls:
            context = ssl.create_default_context()
            if self.cfg.tls_insecure:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            tls = {"tls_context": context}
        return self._client_factory(
            self.cfg.host,
            self.cfg.port,
            username=self.cfg.username,
            password=password,
            **tls,
            identifier=f"{self.cfg.base_topic}-{socket.gethostname()}",
            will=aiomqtt.Will(self.topics.bridge_status, "offline", qos=1, retain=True),
        )

    async def run(self, stop: asyncio.Event) -> None:
        backoff = Backoff(1.0, 60.0)
        while not stop.is_set():
            try:
                async with self._make_client() as client:
                    self.connected = True
                    backoff.reset()
                    log.info("MQTT verbunden mit %s:%d", self.cfg.host, self.cfg.port)
                    await self._session(client, stop)
                    # graceful shutdown: LWT is only sent on unexpected disconnects
                    await client.publish(self.topics.bridge_status, "offline", qos=1, retain=True)
            except aiomqtt.MqttError as err:
                delay = backoff.next()
                log.warning(
                    "MQTT-Verbindung %s:%d: %s – neuer Versuch in %.0f s",
                    self.cfg.host,
                    self.cfg.port,
                    err,
                    delay,
                )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=delay)
            finally:
                self.connected = False

    async def _session(self, client: aiomqtt.Client, stop: asyncio.Event) -> None:
        # device availability first: with the bridge "online" a stale retained "online"
        # of a device would make its old values look current
        for device, _ in self.devices:
            topic = self.topics.availability(device.id)
            await client.publish(topic, self._retained.get(topic, "offline"), qos=1, retain=True)
        await client.publish(self.topics.bridge_status, "online", qos=1, retain=True)
        await client.subscribe(f"{self.cfg.discovery_prefix}/status")
        for topic_filter, _ in self._handlers:
            await client.subscribe(topic_filter, qos=1)
        await self._send_discovery(client)
        self._queue_all_retained()

        listener = asyncio.create_task(self._listen(client))
        refresher = asyncio.create_task(self._refresh_loop())
        stopper = asyncio.create_task(stop.wait())
        try:
            while True:
                waiter = asyncio.create_task(self._wakeup.wait())
                done, _ = await asyncio.wait(
                    {waiter, listener, stopper}, return_when=asyncio.FIRST_COMPLETED
                )
                waiter.cancel()
                if listener in done:
                    listener.result()  # re-raises MqttError -> reconnect
                    return
                await self._flush(client)
                if stopper in done:
                    return
        finally:
            for task in (listener, refresher, stopper):
                task.cancel()
            await asyncio.gather(listener, refresher, stopper, return_exceptions=True)

    async def _flush(self, client: aiomqtt.Client) -> None:
        self._wakeup.clear()
        while self._pending:
            topic, msg = next(iter(self._pending.items()))
            await client.publish(topic, msg.payload, qos=msg.qos, retain=msg.retain)
            if self._pending.get(topic) is msg:  # not replaced meanwhile
                del self._pending[topic]

    async def _listen(self, client: aiomqtt.Client) -> None:
        ha_status = f"{self.cfg.discovery_prefix}/status"
        async for message in client.messages:
            if str(message.topic) == ha_status:
                if message.payload in (b"online", "online"):
                    log.info("Home Assistant online – sende Discovery erneut")
                    await self._send_discovery(client)
                    self._queue_all_retained()
                continue
            for topic_filter, handler in self._handlers:
                if message.topic.matches(topic_filter):
                    # own task: a slow write (read-back) must not block the listener
                    task = asyncio.create_task(self._run_handler(handler, message))
                    self._handler_tasks.add(task)
                    task.add_done_callback(self._handler_tasks.discard)
                    break

    @staticmethod
    async def _run_handler(handler: Handler, message: aiomqtt.Message) -> None:
        try:
            await handler(message)
        except Exception:
            log.exception("Fehler bei Verarbeitung von %s", message.topic)

    async def _refresh_loop(self) -> None:
        while True:
            await asyncio.sleep(self.refresh_interval)
            self._queue_all_retained()

    async def _send_discovery(self, client: aiomqtt.Client) -> None:
        count = 0
        for topic, payload in bridge_discovery(
            self.topics, self.cfg.discovery_prefix, self.cfg.language
        ):
            await client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=True)
            count += 1
        for device, profile in self.devices:
            for topic, payload in device_discovery(
                self.topics,
                self.cfg.discovery_prefix,
                device,
                profile,
                self._device_info.get(device.id),
                self.cfg.language,
                self._unannounced.get(device.id, ()),
            ):
                await client.publish(
                    topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=True
                )
                count += 1
        log.info("Discovery gesendet: %d Entitäten", count)
