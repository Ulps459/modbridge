"""Subscribe to /set topics and hand commands to the write pipeline.

- <base>/<device>/<point>/set     -> write guard, answer on .../result
- <base>/bridge/write_lock/set    -> ON/OFF switches the global write lock

Retained messages on /set topics are ignored and deleted on the broker, so a
stale command can never be executed after a restart. Because MQTT 3.1.1 delivers a
retained message to already connected clients WITHOUT the retain flag, every
processed command also deletes a possibly retained copy afterwards.
"""

from __future__ import annotations

import logging

import aiomqtt

from modbridge.mqtt.publisher import MqttPublisher
from modbridge.safety.write_guard import WriteGuard, WriteLock

log = logging.getLogger(__name__)

_ON = {"on", "true", "1", "an", "ein"}
_OFF = {"off", "false", "0", "aus"}


class CommandHandler:
    def __init__(self, publisher: MqttPublisher, guard: WriteGuard, lock: WriteLock) -> None:
        self.publisher = publisher
        self.guard = guard
        self.lock = lock
        self.topics = publisher.topics
        lock.on_change(publisher.publish_write_lock)
        publisher.add_handler(self.topics.command_filter, self.handle)

    async def handle(self, message: aiomqtt.Message) -> None:
        topic = str(message.topic)
        raw = message.payload
        payload = (
            raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")
        )
        payload = payload.strip()

        if message.retain:
            if payload:  # empty = our own deletion echo
                log.warning(
                    "Retained-Befehl auf %s ignoriert und gelöscht (Wert %r)", topic, payload
                )
                self.publisher.clear_retained(topic)
            return
        if not payload:
            return
        self.publisher.clear_retained(topic)  # never let this command be replayed

        if topic == self.topics.write_lock_command:
            self._handle_write_lock(payload)
            return

        device_id, point_id = self._split(topic)
        if device_id is None or device_id == "bridge":
            log.warning("Unbekanntes Befehls-Topic %s ignoriert", topic)
            return
        # the guard reports the result (also later, after a release in the web UI)
        await self.guard.write(device_id, point_id, payload, source="mqtt")

    def _handle_write_lock(self, payload: str) -> None:
        value = payload.lower()
        if value in _ON:
            self.lock.set(True, source="mqtt")
        elif value in _OFF:
            self.lock.set(False, source="mqtt")
        else:
            log.warning("Ungültiger Wert für Schreibschutz: %r (erwartet ON/OFF)", payload)
        self.publisher.publish_write_lock(self.lock.active)

    def _split(self, topic: str) -> tuple[str | None, str]:
        prefix = self.topics.base + "/"
        if not topic.startswith(prefix) or not topic.endswith("/set"):
            return None, ""
        parts = topic[len(prefix) : -len("/set")].split("/")
        if len(parts) != 2 or not all(parts):
            return None, ""
        return parts[0], parts[1]
