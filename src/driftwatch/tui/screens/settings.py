"""Global settings screen — edit [global] and [global.notifications] in driftwatch.toml."""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import ScrollableContainer, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static

from ..config_io import load_main, save_main
from ..theme import BUILTIN_THEMES

if TYPE_CHECKING:
    from ..state import AppState

_NOTIFY_BACKENDS = ["desktop", "log", "null"]


class SettingsScreen(Screen):
    """Global daemon settings editor."""

    BINDINGS = [
        Binding("ctrl+s", "save", "Save", show=True),
        Binding("escape", "app.pop_screen", "Back", show=True),
    ]

    DEFAULT_CSS = """
    SettingsScreen {
        layout: vertical;
    }
    #form {
        height: 1fr;
        padding: 1 2;
    }
    .section-title {
        text-style: bold;
        color: $accent;
        margin-top: 1;
        margin-bottom: 0;
    }
    .field-label {
        color: $text-muted;
        margin-top: 1;
    }
    #status-line {
        height: 1;
        background: $panel;
        color: $text-muted;
        padding: 0 1;
    }
    #btn-row {
        height: auto;
        layout: horizontal;
        padding: 0 2 1 2;
    }
    #btn-row Button { margin-right: 1; }
    """

    def __init__(self, state: "AppState") -> None:
        super().__init__()
        self._state = state
        self._current: dict = {}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with ScrollableContainer(id="form"):
            yield Label("Global", classes="section-title")
            yield Label("rclone binary", classes="field-label")
            yield Input(id="f-rclone", placeholder="rclone")
            yield Label("rsync binary", classes="field-label")
            yield Input(id="f-rsync", placeholder="rsync")
            yield Label("Bandwidth limit (e.g. 10M)", classes="field-label")
            yield Input(id="f-bwlimit", placeholder="")
            yield Label("API host", classes="field-label")
            yield Input(id="f-apihost", placeholder="127.0.0.1")
            yield Label("API port", classes="field-label")
            yield Input(id="f-apiport", placeholder="7733")
            yield Label("Keep all days (archive/versioned)", classes="field-label")
            yield Input(id="f-keep-all", placeholder="7")
            yield Label("Keep daily snapshots", classes="field-label")
            yield Input(id="f-keep-daily", placeholder="31")

            yield Label("Notifications", classes="section-title")
            yield Label("Notification backend", classes="field-label")
            yield Select(
                [(b, b) for b in _NOTIFY_BACKENDS],
                id="f-notify",
                value="desktop",
            )

            yield Label("Theme", classes="section-title")
            yield Label("Built-in theme", classes="field-label")
            yield Select(
                [(t, t) for t in BUILTIN_THEMES],
                id="f-theme",
                value="textual-dark",
            )
            yield Label("Accent color (named or #hex)", classes="field-label")
            yield Input(id="f-accent", placeholder="cyan")
            yield Label("Note: theme changes apply live; accent persists to config.", classes="field-label")

            yield Label("API token", classes="section-title")
            yield Label("(stored in OS keyring — use the Secrets screen)", classes="field-label")
            yield Button("Open secrets…", id="btn-secrets")

        with Vertical(id="btn-row"):
            yield Button("Save  (Ctrl+S)", variant="primary", id="btn-save")
            yield Button("Cancel  (Esc)", id="btn-cancel")
        yield Static("", id="status-line")
        yield Footer()

    def on_mount(self) -> None:
        self._load_fields()

    def _load_fields(self) -> None:
        try:
            doc = load_main()
        except Exception:
            return
        g = doc.get("global", {})
        notif = g.get("notifications", {})

        def _set(field_id: str, value) -> None:
            try:
                self.query_one(f"#{field_id}", Input).value = str(value) if value else ""
            except Exception:
                pass

        _set("f-rclone", g.get("rclone", ""))
        _set("f-rsync", g.get("rsync", ""))
        _set("f-bwlimit", g.get("bwlimit", ""))
        _set("f-apihost", g.get("api_host", ""))
        _set("f-apiport", g.get("api_port", ""))
        _set("f-keep-all", g.get("keep_all_days", ""))
        _set("f-keep-daily", g.get("keep_daily", ""))
        try:
            self.query_one("#f-notify", Select).value = notif.get("backend", "desktop")
        except Exception:
            pass
        tui = g.get("tui", {})
        try:
            self.query_one("#f-theme", Select).value = tui.get("theme", "textual-dark")
        except Exception:
            pass
        _set("f-accent", tui.get("accent", ""))

    def _read_field(self, field_id: str) -> str:
        try:
            return self.query_one(f"#{field_id}", Input).value.strip()
        except Exception:
            return ""

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-save":
            self.action_save()
        elif event.button.id == "btn-cancel":
            self.app.pop_screen()
        elif event.button.id == "btn-secrets":
            from .secrets import SecretsScreen
            self.app.push_screen(SecretsScreen(self._state))

    def action_save(self) -> None:
        try:
            doc = load_main()
            if "global" not in doc:
                import tomlkit
                doc.add("global", tomlkit.table())
            g = doc["global"]

            def _write(key, value, cast=str):
                if value:
                    g[key] = cast(value)
                elif key in g:
                    del g[key]

            _write("rclone", self._read_field("f-rclone"))
            _write("rsync", self._read_field("f-rsync"))
            _write("bwlimit", self._read_field("f-bwlimit"))
            _write("api_host", self._read_field("f-apihost"))
            _write("api_port", self._read_field("f-apiport"), int)
            _write("keep_all_days", self._read_field("f-keep-all"), int)
            _write("keep_daily", self._read_field("f-keep-daily"), int)

            notify_backend = str(self.query_one("#f-notify", Select).value)
            if "notifications" not in g:
                import tomlkit
                g.add("notifications", tomlkit.table())
            g["notifications"]["backend"] = notify_backend

            # Theme
            theme = str(self.query_one("#f-theme", Select).value)
            accent = self._read_field("f-accent")
            if "tui" not in g:
                import tomlkit as tk
                g.add("tui", tk.table())
            g["tui"]["theme"] = theme
            if accent:
                g["tui"]["accent"] = accent

            save_main(doc)
            # Apply theme live
            try:
                self.app.theme = theme
            except Exception:
                pass
            self.query_one("#status-line", Static).update("[green]Saved — daemon will reload.[/green]")
        except Exception as exc:
            self.query_one("#status-line", Static).update(f"[red]Save failed: {exc}[/red]")
