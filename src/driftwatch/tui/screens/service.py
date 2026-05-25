"""Service control screen — install/enable/start/stop/restart the daemon."""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, RichLog, Static

if TYPE_CHECKING:
    from ..state import AppState

_ACTIONS = ["install", "uninstall", "enable", "disable", "start", "stop", "restart", "status"]


class ServiceScreen(Screen):
    """Daemon service control (systemd / launchd)."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back", show=True),
        Binding("R", "refresh_status", "Refresh", show=True),
    ]

    DEFAULT_CSS = """
    ServiceScreen {
        layout: vertical;
    }
    #buttons-row {
        height: auto;
        layout: horizontal;
        flex-wrap: wrap;
        padding: 1;
    }
    #buttons-row Button {
        margin: 0 1 1 0;
    }
    #log {
        height: 1fr;
        border: solid $primary-darken-2;
        padding: 0 1;
    }
    #status-line {
        height: 1;
        background: $panel;
        color: $text-muted;
        padding: 0 1;
    }
    """

    def __init__(self, state: "AppState") -> None:
        super().__init__()
        self._state = state

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="buttons-row"):
            for action in _ACTIONS:
                yield Button(action.capitalize(), id=f"btn-{action}")
        yield RichLog(id="log", markup=True, auto_scroll=True, max_lines=500)
        yield Static("", id="status-line")
        yield Footer()

    def on_mount(self) -> None:
        self._run_service_action("status")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("btn-"):
            self._run_service_action(bid.removeprefix("btn-"))

    def action_refresh_status(self) -> None:
        self._run_service_action("status")

    @work(thread=True)
    def _run_service_action(self, action: str) -> None:
        log = self.query_one("#log", RichLog)
        try:
            from driftwatch.service import get_service_manager
            svc = get_service_manager()
            method = getattr(svc, action, None)
            if method is None:
                self.call_from_thread(log.write, f"[red]{action} not supported on this OS[/red]")
                return
            self.call_from_thread(log.write, f"[dim]Running: {action}…[/dim]")
            result = method()
            output = str(result) if result else "(no output)"
            self.call_from_thread(log.write, output)
            self.call_from_thread(
                self.query_one("#status-line", Static).update,
                f"[green]Last: {action}[/green]"
            )
        except Exception as exc:
            self.call_from_thread(log.write, f"[red]Error: {exc}[/red]")
