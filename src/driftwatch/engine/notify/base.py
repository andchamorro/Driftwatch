"""Notifier protocol — every backend must implement send()."""

from __future__ import annotations

from typing import Literal, Protocol

Urgency = Literal["low", "normal", "critical"]


class Notifier(Protocol):
    def send(self, title: str, body: str, *, urgency: Urgency = "normal") -> None: ...
