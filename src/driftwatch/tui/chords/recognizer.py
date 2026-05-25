"""Stateful chord recognizer FSM.

Usage
-----
    cr = ChordRecognizer(chord_map)
    result = cr.feed("ctrl+x")   # → Pending("ctrl+x")
    result = cr.feed("ctrl+w")   # → Match("watch.edit")

    cr.cancel()                  # reset to idle (e.g. on Escape or timeout)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Match:
    action: str


@dataclass
class Pending:
    prefix: str  # human-readable description of pending prefix


@dataclass
class Invalid:
    attempted: str  # the full sequence that had no binding


@dataclass
class Idle:
    pass


ChordResult = Match | Pending | Invalid | Idle


class ChordRecognizer:
    """Walk a nested dict chord map key-by-key.

    The map format is::

        {
            "ctrl+x": {
                "ctrl+w": "watch.edit",
                "ctrl+n": "watch.new",
            },
            "ctrl+c": {
                "ctrl+r": "watch.run",
            },
        }

    Leaf values are action name strings; intermediate values are dicts.
    """

    def __init__(self, chord_map: dict[str, Any]) -> None:
        self._map = chord_map
        self._node: dict[str, Any] | None = None  # None = idle
        self._prefix: list[str] = []

    @property
    def is_pending(self) -> bool:
        return self._node is not None

    def feed(self, key: str) -> ChordResult:
        """Feed one key press; returns the current state."""
        if self._node is None:
            # Idle — check if this key starts a chord
            candidate = self._map.get(key)
            if candidate is None:
                return Idle()
            if isinstance(candidate, str):
                # Single-key chord (rare but valid)
                self._reset()
                return Match(candidate)
            # Enter pending state
            self._node = candidate
            self._prefix = [key]
            return Pending(self._fmt_prefix())
        else:
            # Pending — look up next key in current node
            candidate = self._node.get(key)
            if candidate is None:
                attempted = self._fmt_prefix() + " " + key
                self._reset()
                return Invalid(attempted)
            if isinstance(candidate, str):
                self._reset()
                return Match(candidate)
            # Deeper nesting
            self._node = candidate
            self._prefix.append(key)
            return Pending(self._fmt_prefix())

    def cancel(self) -> None:
        """Abort any pending chord sequence."""
        self._reset()

    def _reset(self) -> None:
        self._node = None
        self._prefix = []

    def _fmt_prefix(self) -> str:
        return " ".join(self._prefix)
