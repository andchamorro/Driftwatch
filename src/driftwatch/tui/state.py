"""Shared application state for the TUI.

Held as a singleton on DriftwatchTUI; passed to every screen and widget
so they can read/update data without reaching back through the App.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config


@dataclass
class ProgressSnapshot:
    transferred: int = 0
    total: int = 0
    speed: float | None = None


@dataclass
class AppState:
    base_url: str
    headers: dict[str, str]
    config: "Config | None" = None
    known_runs: dict[int, dict] = field(default_factory=dict)
    live_progress: dict[int, ProgressSnapshot] = field(default_factory=dict)
    syncing_runs: set[int] = field(default_factory=set)
    sse_connected: bool = False
