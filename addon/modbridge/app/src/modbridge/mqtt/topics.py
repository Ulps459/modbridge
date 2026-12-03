"""MQTT topic layout (see CLAUDE.md, section MQTT-Topics)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Topics:
    base: str = "modbridge"

    @property
    def bridge_status(self) -> str:
        return f"{self.base}/bridge/status"

    @property
    def write_lock(self) -> str:
        return f"{self.base}/bridge/write_lock"

    @property
    def write_lock_command(self) -> str:
        return f"{self.base}/bridge/write_lock/set"

    @property
    def dry_run(self) -> str:
        return f"{self.base}/bridge/dry_run"

    @property
    def command_filter(self) -> str:
        """Subscription for all .../set topics (incl. bridge/write_lock/set)."""
        return f"{self.base}/+/+/set"

    def availability(self, device_id: str) -> str:
        return f"{self.base}/{device_id}/availability"

    def state(self, device_id: str, key: str) -> str:
        return f"{self.base}/{device_id}/{key}"

    def command(self, device_id: str, key: str) -> str:
        return f"{self.base}/{device_id}/{key}/set"

    def result(self, device_id: str, key: str) -> str:
        return f"{self.base}/{device_id}/{key}/result"

    def diag(self, device_id: str) -> str:
        return f"{self.base}/{device_id}/diag"
