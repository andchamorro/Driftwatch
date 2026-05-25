"""Device & network monitor facade.

Wraps an OS-specific MonitorBackend with:
  - per-watch debouncing (TriggerConfig.debounce_seconds)
  - idle-guard (TriggerConfig.require_idle — waits until no sync is running)
  - routes events to a user-supplied callback after guards pass
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable

from ...config import Config, Watch
from .base import DeviceEvent, EventCallback, MonitorBackend

_log = logging.getLogger(__name__)

# Signature: (watch_name) -> bool
IsRunningCallback = Callable[[str], bool]


def get_monitor_backend() -> MonitorBackend:
    """Return the best MonitorBackend for the current platform."""
    if sys.platform == "linux":
        try:
            from .linux import LinuxMonitorBackend
            return LinuxMonitorBackend()
        except Exception as exc:
            _log.warning("Linux monitor backend unavailable: %s", exc)
    elif sys.platform == "darwin":
        try:
            from .macos import MacOSMonitorBackend
            return MacOSMonitorBackend()
        except Exception as exc:
            _log.warning("macOS monitor backend unavailable: %s", exc)

    from .null import NullMonitorBackend
    return NullMonitorBackend()


class DeviceMonitor:
    """High-level monitor that debounces events and respects the idle guard."""

    def __init__(
        self,
        config: Config,
        *,
        is_running: IsRunningCallback,
        backend: MonitorBackend | None = None,
    ) -> None:
        self._config = config
        self._is_running = is_running
        self._backend: MonitorBackend = backend or get_monitor_backend()
        self._callback: EventCallback | None = None
        # per-watch last-fire timestamp for debounce
        self._last_fire: dict[str, float] = {}
        self._lock = threading.Lock()

    def apply(self, watches: dict[str, Watch]) -> None:
        self._backend.apply(watches)

    def start(self, callback: EventCallback) -> None:
        self._callback = callback
        self._backend.start(self._on_raw_event)

    def stop(self) -> None:
        self._backend.stop()

    # ── Internal ──────────────────────────────────────────────────────────────

    def _on_raw_event(self, event: DeviceEvent) -> None:
        watch = self._config.watches.get(event.watch_name)
        if watch is None or watch.triggers is None:
            return

        triggers = watch.triggers
        debounce = triggers.debounce_seconds

        with self._lock:
            last = self._last_fire.get(event.watch_name, 0.0)
            now = time.monotonic()
            if now - last < debounce:
                _log.debug(
                    "debounce: dropping %s event for %r (%.1fs < %.1fs)",
                    event.trigger_kind, event.watch_name, now - last, debounce,
                )
                return
            self._last_fire[event.watch_name] = now

        if triggers.require_idle and self._is_running(event.watch_name):
            _log.debug(
                "idle guard: dropping %s event for %r — sync already running",
                event.trigger_kind, event.watch_name,
            )
            return

        if self._callback is not None:
            try:
                self._callback(event)
            except Exception:
                _log.debug("DeviceMonitor callback raised", exc_info=True)
