"""CommandBar widget — the ':' prompt at the bottom of every screen."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Input, Label, Static

from ..commands import REGISTRY

if TYPE_CHECKING:
    from ..state import AppState

HISTORY_FILE = Path.home() / ".local" / "share" / "driftwatch" / "tui_history"
_MAX_HISTORY = 100


def _load_history() -> list[str]:
    try:
        return HISTORY_FILE.read_text().splitlines()[-_MAX_HISTORY:]
    except Exception:
        return []


def _save_history(history: list[str]) -> None:
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        HISTORY_FILE.write_text("\n".join(history[-_MAX_HISTORY:]))
    except Exception:
        pass


class CommandBar(Static):
    """Bottom-of-screen command input with tab completion and history.

    Parent screens listen for CommandBar.Submitted to act on results.
    """

    class Submitted(Message):
        """Posted when the user submits a command or presses Escape."""
        def __init__(self, line: str, cancelled: bool = False) -> None:
            super().__init__()
            self.line = line
            self.cancelled = cancelled

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", show=False),
        Binding("ctrl+g", "cancel", "Cancel", show=False),
        Binding("tab", "complete", "Complete", show=False),
        Binding("up", "history_prev", "Prev", show=False),
        Binding("down", "history_next", "Next", show=False),
    ]

    DEFAULT_CSS = """
    CommandBar {
        height: 1;
        layout: horizontal;
        background: $panel;
    }
    CommandBar Label#prompt {
        width: 1;
        color: $accent;
    }
    CommandBar #cmd-input {
        width: 1fr;
        height: 1;
        border: none;
        background: $panel;
        padding: 0;
    }
    """

    def __init__(self, state: "AppState") -> None:
        super().__init__()
        self._state = state
        self._history: list[str] = _load_history()
        self._hist_idx: int = len(self._history)

    def compose(self) -> ComposeResult:
        yield Label(":", id="prompt")
        yield Input(placeholder="command…", id="cmd-input")

    def on_mount(self) -> None:
        self.query_one("#cmd-input", Input).focus()

    @on(Input.Submitted)
    async def _submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        if line:
            self._history.append(line)
            self._hist_idx = len(self._history)
            _save_history(self._history)
        self.post_message(self.Submitted(line))

    def action_cancel(self) -> None:
        self.post_message(self.Submitted("", cancelled=True))

    def action_complete(self) -> None:
        inp = self.query_one("#cmd-input", Input)
        candidates = REGISTRY.complete(inp.value, self._state)
        if len(candidates) == 1:
            # Single match — fill it in with a trailing space
            inp.value = candidates[0] + " "
            inp.cursor_position = len(inp.value)
        elif candidates:
            # Multiple — show in a temporary status (no separate popup for now)
            self.app.notify("  ".join(candidates), timeout=3)

    def action_history_prev(self) -> None:
        if self._hist_idx > 0:
            self._hist_idx -= 1
            inp = self.query_one("#cmd-input", Input)
            inp.value = self._history[self._hist_idx]
            inp.cursor_position = len(inp.value)

    def action_history_next(self) -> None:
        inp = self.query_one("#cmd-input", Input)
        if self._hist_idx < len(self._history) - 1:
            self._hist_idx += 1
            inp.value = self._history[self._hist_idx]
        else:
            self._hist_idx = len(self._history)
            inp.value = ""
        inp.cursor_position = len(inp.value)
