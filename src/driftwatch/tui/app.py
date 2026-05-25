"""Driftwatch TUI — entry point.

Layout
------
┌─ Header ──────────────────────────────────────────────┐
│ WATCHES              │ RECENT RUNS                     │
│ DataTable            │ DataTable                       │
│                      │                                 │
├──────────────────────────────────────────────────────-─┤
│ LIVE EVENTS  RichLog                                    │
├─ Status bar ──────────────────────────────────────────-┤
│ Footer (key bindings)                                   │
└────────────────────────────────────────────────────────┘

Navigation
----------
q  quit
"""

from __future__ import annotations

from textual.app import App, ComposeResult
from textual.binding import Binding

from .. import CONFIG_PATH
from ..config import Config
from .api_client import APIClient
from .screens.dashboard import DashboardScreen
from .state import AppState


class DriftwatchTUI(App[None]):
    """Driftwatch interactive terminal dashboard."""

    TITLE = "Driftwatch"
    SUB_TITLE = "plan-then-apply sync"

    BINDINGS = [
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, host: str | None = None, port: int | None = None) -> None:
        super().__init__()
        try:
            cfg = Config.load(CONFIG_PATH)
            base = f"http://{cfg.globals.api_host}:{cfg.globals.api_port}"
            headers: dict[str, str] = (
                {"Authorization": f"Bearer {cfg.globals.api_token}"}
                if cfg.globals.api_token
                else {}
            )
        except Exception:
            base = f"http://{host or '127.0.0.1'}:{port or 7733}"
            headers = {}

        self._state = AppState(base_url=base, headers=headers)
        self._client = APIClient(base_url=base, headers=headers)

    def on_mount(self) -> None:
        self.push_screen(DashboardScreen(self._state, self._client))
