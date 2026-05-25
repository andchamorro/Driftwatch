"""Watch editor screen — add or edit a [watches.<name>] block."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import ScrollableContainer, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static

from ...config import ConfigError, validate_watch_dict
from ..config_io import load_main, save_main, upsert_watch

if TYPE_CHECKING:
    from ..state import AppState


_MODES = ["archive", "sync", "copy", "versioned"]
_BACKENDS = ["rclone", "rsync"]


class WatchEditScreen(ModalScreen):
    """Modal form for adding or editing a watch.

    Sends WatchSaved message to parent on success.
    """

    BINDINGS = [
        Binding("ctrl+s", "save", "Save", show=True),
        Binding("escape", "dismiss", "Cancel", show=True),
    ]

    DEFAULT_CSS = """
    WatchEditScreen {
        align: center middle;
    }
    #dialog {
        width: 70;
        max-height: 40;
        background: $surface;
        border: solid $primary;
        padding: 1 2;
    }
    .field-label {
        color: $text-muted;
        margin-top: 1;
    }
    #error-msg {
        color: $error;
        height: auto;
        margin-top: 1;
    }
    #buttons {
        layout: horizontal;
        height: auto;
        margin-top: 1;
    }
    #buttons Button {
        margin-right: 1;
    }
    """

    def __init__(self, state: "AppState", existing_name: str | None = None) -> None:
        super().__init__()
        self._state = state
        self._existing_name = existing_name
        # Prefill from existing watch if editing
        self._prefill: dict = {}
        if existing_name and state.config and existing_name in state.config.watches:
            w = state.config.watches[existing_name]
            self._prefill = {
                "name": existing_name,
                "source": str(w.source),
                "destination": w.destination,
                "mode": w.mode,
                "backend": w.backend,
                "interval": str(w.interval) if w.interval else "",
                "bwlimit": w.bwlimit or "",
            }

    def compose(self) -> ComposeResult:
        title = f"Edit watch: {self._existing_name}" if self._existing_name else "New watch"
        with Vertical(id="dialog"):
            yield Label(title, classes="pane-title")
            yield ScrollableContainer(
                Label("Name", classes="field-label"),
                Input(value=self._prefill.get("name", ""), id="f-name", placeholder="my-watch"),
                Label("Source directory", classes="field-label"),
                Input(value=self._prefill.get("source", ""), id="f-source", placeholder="~/Documents"),
                Label("Destination", classes="field-label"),
                Input(value=self._prefill.get("destination", ""), id="f-dest", placeholder="remote:bucket"),
                Label("Backend", classes="field-label"),
                Select(
                    [(b, b) for b in _BACKENDS],
                    value=self._prefill.get("backend", "rclone"),
                    id="f-backend",
                ),
                Label("Mode", classes="field-label"),
                Select(
                    [(m, m) for m in _MODES],
                    value=self._prefill.get("mode", "archive"),
                    id="f-mode",
                ),
                Label("Interval (e.g. 6h, 30m)", classes="field-label"),
                Input(value=self._prefill.get("interval", ""), id="f-interval", placeholder="6h"),
                Label("Bandwidth limit (e.g. 10M)", classes="field-label"),
                Input(value=self._prefill.get("bwlimit", ""), id="f-bwlimit", placeholder=""),
            )
            yield Static("", id="error-msg")
            with Vertical(id="buttons"):
                yield Button("Save  (Ctrl+S)", variant="primary", id="btn-save")
                yield Button("Cancel  (Esc)", id="btn-cancel")
            yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-save":
            self.action_save()
        elif event.button.id == "btn-cancel":
            self.dismiss()

    def action_save(self) -> None:
        self._do_save()

    def _do_save(self) -> None:
        name = self.query_one("#f-name", Input).value.strip()
        source = self.query_one("#f-source", Input).value.strip()
        destination = self.query_one("#f-dest", Input).value.strip()
        backend = str(self.query_one("#f-backend", Select).value)
        mode = str(self.query_one("#f-mode", Select).value)
        interval = self.query_one("#f-interval", Input).value.strip() or None
        bwlimit = self.query_one("#f-bwlimit", Input).value.strip() or None

        if not name:
            self._show_error("Name is required.")
            return
        if not source:
            self._show_error("Source is required.")
            return
        if not destination:
            self._show_error("Destination is required.")
            return

        fields: dict = {
            "source": source,
            "destination": destination,
            "backend": backend,
            "mode": mode,
        }
        if interval:
            fields["interval"] = interval
        if bwlimit:
            fields["bwlimit"] = bwlimit

        # Validate via config machinery before writing
        try:
            globals_ = self._state.config.globals if self._state.config else None
            # Config.load() enforces the rsync binary at the collection level;
            # validate_watch_dict only sees one watch, so we check it explicitly.
            if backend == "rsync" and (globals_ is None or globals_.rsync is None):
                raise ConfigError(
                    "backend = 'rsync' requires [global] rsync = '<path>' in your config"
                )
            validate_watch_dict(name, fields, globals_)
        except ConfigError as exc:
            self._show_error(str(exc))
            return

        # Write to config file
        try:
            doc = load_main()
            upsert_watch(doc, name, fields)
            save_main(doc)
        except Exception as exc:
            self._show_error(f"Save failed: {exc}")
            return

        self.dismiss(name)

    def _show_error(self, msg: str) -> None:
        self.query_one("#error-msg", Static).update(f"[red]{msg}[/red]")
