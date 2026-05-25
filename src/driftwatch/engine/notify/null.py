"""Null notifier — silently discards every notification."""

from __future__ import annotations

from .base import Urgency


class NullNotifier:
    def send(self, title: str, body: str, *, urgency: Urgency = "normal") -> None:
        pass
