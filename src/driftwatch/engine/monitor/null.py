"""Null monitor backend — used when no OS-specific backend is available."""

from __future__ import annotations

import logging

from ...config import Watch
from .base import EventCallback

_log = logging.getLogger(__name__)


class NullMonitorBackend:
    """No-op backend; logs a warning once so the user knows monitoring is inactive."""

    def __init__(self) -> None:
        self._warned = False

    def apply(self, watches: dict[str, Watch]) -> None:
        if watches and not self._warned:
            _log.warning(
                "Device/network monitoring is not supported on this platform; "
                "trigger-based watches will not fire automatically."
            )
            self._warned = True

    def start(self, callback: EventCallback) -> None:
        pass

    def stop(self) -> None:
        pass
