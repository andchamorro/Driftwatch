"""Project-excludes editor — edit .driftwatch.toml excludes for a chosen directory."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, ListItem, ListView, Static

from ..config_io import load_project, save_project
from ..discovery import candidate_dirs

if TYPE_CHECKING:
    from ..state import AppState

# Common pattern presets selectable as quick-adds
_PRESETS = [".DS_Store", ".venv", ".pytest_cache", ".ruff_cache",
            "__pycache__", "node_modules", ".git", "dist", "build"]


class ProjectExcludesScreen(ModalScreen):
    """Edit the excludes list in a project's .driftwatch.toml."""

    BINDINGS = [
        Binding("ctrl+s", "save", "Save", show=True),
        Binding("escape", "dismiss", "Cancel", show=True),
        Binding("ctrl+a", "add_pattern", "Add", show=True),
        Binding("ctrl+d", "remove_selected", "Remove", show=True),
    ]

    DEFAULT_CSS = """
    ProjectExcludesScreen {
        align: center middle;
    }
    #dialog {
        width: 80;
        max-height: 44;
        background: $surface;
        border: solid $primary;
        padding: 1 2;
    }
    #dir-row {
        height: 3;
        layout: horizontal;
    }
    #dir-select {
        width: 1fr;
    }
    #dir-label {
        color: $text-muted;
    }
    #excludes-list {
        height: 14;
        border: solid $primary-darken-2;
    }
    #presets-row {
        height: auto;
        layout: horizontal;
        flex-wrap: wrap;
    }
    .preset-btn {
        min-width: 0;
        height: 1;
        margin: 0 1 0 0;
    }
    #new-pattern {
        margin-top: 1;
    }
    #error-msg {
        color: $error;
        height: auto;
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

    def __init__(
        self,
        state: "AppState",
        selected_watch: str | None = None,
    ) -> None:
        super().__init__()
        self._state = state
        self._selected_watch = selected_watch
        self._candidates = candidate_dirs(state, selected_watch)
        self._current_dir: Path | None = self._candidates[0] if self._candidates else None
        self._patterns: list[str] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label("Project excludes  (.driftwatch.toml)", classes="pane-title")

            with Horizontal(id="dir-row"):
                yield Label("Directory: ", id="dir-label")
                yield Static(str(self._current_dir or "—"), id="dir-display")

            yield Label("Exclude patterns:", classes="field-label")
            yield ListView(id="excludes-list")

            yield Label("Quick-add:", classes="field-label")
            with Horizontal(id="presets-row"):
                for preset in _PRESETS:
                    yield Button(preset, classes="preset-btn", id=f"preset-{preset}")

            yield Label("Add custom pattern:", classes="field-label")
            yield Input(id="new-pattern", placeholder=".cache or path/to/ignore")
            yield Static("", id="error-msg")

            with Horizontal(id="buttons"):
                yield Button("Save  (Ctrl+S)", variant="primary", id="btn-save")
                yield Button("Cancel  (Esc)", id="btn-cancel")
            yield Footer()

    def on_mount(self) -> None:
        self._load_from_dir()

    def _load_from_dir(self) -> None:
        if self._current_dir is None:
            return
        try:
            doc = load_project(self._current_dir)
            raw = doc.get("excludes", [])
            self._patterns = list(raw)
        except Exception:
            self._patterns = []
        self._refresh_list()

    def _refresh_list(self) -> None:
        lv = self.query_one("#excludes-list", ListView)
        lv.clear()
        for pat in self._patterns:
            lv.append(ListItem(Label(pat)))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-save":
            self.action_save()
        elif bid == "btn-cancel":
            self.dismiss()
        elif bid.startswith("preset-"):
            pattern = bid.removeprefix("preset-")
            self._add_pattern(pattern)

    def action_add_pattern(self) -> None:
        inp = self.query_one("#new-pattern", Input)
        pattern = inp.value.strip()
        if pattern:
            self._add_pattern(pattern)
            inp.value = ""

    def _add_pattern(self, pattern: str) -> None:
        if pattern and pattern not in self._patterns:
            self._patterns.append(pattern)
            self._refresh_list()

    def action_remove_selected(self) -> None:
        lv = self.query_one("#excludes-list", ListView)
        if lv.highlighted_child is not None:
            idx = lv.index
            if idx is not None and 0 <= idx < len(self._patterns):
                self._patterns.pop(idx)
                self._refresh_list()

    def action_save(self) -> None:
        if self._current_dir is None:
            self.query_one("#error-msg", Static).update("[red]No directory selected.[/red]")
            return
        try:
            doc = load_project(self._current_dir)
            import tomlkit
            arr = tomlkit.array()
            for p in self._patterns:
                arr.append(p)
            doc["excludes"] = arr
            save_project(self._current_dir, doc)
        except Exception as exc:
            self.query_one("#error-msg", Static).update(f"[red]Save failed: {exc}[/red]")
            return
        self.dismiss()
