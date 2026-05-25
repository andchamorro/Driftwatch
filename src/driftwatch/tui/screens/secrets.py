"""Secrets screen — set / clear API token in the OS keyring."""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, Static

if TYPE_CHECKING:
    from ..state import AppState

_SERVICE = "driftwatch"
_KNOWN_KEYS = ["api_token"]


class SecretsScreen(ModalScreen):
    """View and update secrets stored in the OS keyring."""

    BINDINGS = [
        Binding("escape", "dismiss", "Close", show=True),
    ]

    DEFAULT_CSS = """
    SecretsScreen {
        align: center middle;
    }
    #dialog {
        width: 60;
        background: $surface;
        border: solid $primary;
        padding: 1 2;
    }
    .row {
        layout: horizontal;
        height: 3;
        margin-bottom: 1;
    }
    .key-label {
        width: 16;
        color: $text-muted;
    }
    .status-label {
        width: 10;
    }
    #value-input {
        width: 1fr;
    }
    #msg {
        color: $success;
        height: auto;
    }
    #buttons {
        layout: horizontal;
        height: auto;
        margin-top: 1;
    }
    #buttons Button { margin-right: 1; }
    """

    def __init__(self, state: "AppState", key: str = "api_token") -> None:
        super().__init__()
        self._state = state
        self._key = key

    def compose(self) -> ComposeResult:
        status = self._current_status()
        with Vertical(id="dialog"):
            yield Label("Secrets  (OS keyring)", classes="pane-title")
            yield Label(f"Key:    {_SERVICE} / {self._key}", classes="field-label")
            yield Label(f"Status: {status}", id="cur-status")
            yield Label("New value (leave blank to cancel):", classes="field-label")
            yield Input(password=True, id="value-input", placeholder="Enter secret…")
            yield Static("", id="msg")
            with Vertical(id="buttons"):
                yield Button("Set", variant="primary", id="btn-set")
                yield Button("Clear", variant="error", id="btn-clear")
                yield Button("Close  (Esc)", id="btn-close")
            yield Footer()

    def _current_status(self) -> str:
        try:
            import keyring
            val = keyring.get_password(_SERVICE, self._key)
            return "[green]✓ set[/green]" if val else "[dim]⨯ not set[/dim]"
        except Exception:
            return "[yellow]? keyring unavailable[/yellow]"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-set":
            self._set()
        elif event.button.id == "btn-clear":
            self._clear()
        elif event.button.id == "btn-close":
            self.dismiss()

    def _set(self) -> None:
        value = self.query_one("#value-input", Input).value
        if not value:
            self._msg("[yellow]Enter a value first.[/yellow]")
            return
        try:
            import keyring
            keyring.set_password(_SERVICE, self._key, value)
            self.query_one("#cur-status", Label).update("Status: [green]✓ set[/green]")
            self.query_one("#value-input", Input).value = ""
            self._msg(f"[green]Saved {self._key} to keyring.[/green]")
        except Exception as exc:
            self._msg(f"[red]Failed: {exc}[/red]")

    def _clear(self) -> None:
        try:
            import keyring
            keyring.delete_password(_SERVICE, self._key)
            self.query_one("#cur-status", Label).update("Status: [dim]⨯ not set[/dim]")
            self._msg(f"[dim]{self._key} cleared.[/dim]")
        except Exception as exc:
            self._msg(f"[red]Failed: {exc}[/red]")

    def _msg(self, text: str) -> None:
        self.query_one("#msg", Static).update(text)
