"""Log notifier — emits notifications as log lines (headless / server mode)."""

from __future__ import annotations

import logging

from .base import Urgency

_log = logging.getLogger(__name__)


class LogNotifier:
    def send(self, title: str, body: str, *, urgency: Urgency = "normal") -> None:
        _log.info("[notification] %s — %s", title, body)
