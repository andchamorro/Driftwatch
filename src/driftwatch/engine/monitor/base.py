"""Shared types for the device/network monitor subsystem."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Literal, Protocol

from ...config import Watch


@dataclass
class DeviceEvent:
    watch_name: str
    trigger_kind: Literal["device", "network"]
    detail: str
    fired_at: datetime = field(default_factory=lambda: datetime.now(UTC))


EventCallback = Callable[[DeviceEvent], None]


class MonitorBackend(Protocol):
    """Interface every OS-specific monitor backend must satisfy."""

    def apply(self, watches: dict[str, Watch]) -> None:
        """Update which watches to monitor. Must be idempotent."""
        ...

    def start(self, callback: EventCallback) -> None:
        """Begin monitoring; call callback when an event fires. Non-blocking."""
        ...

    def stop(self) -> None:
        """Stop monitoring; must not block for more than a few seconds."""
        ...
