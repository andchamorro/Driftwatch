"""Help screen — auto-generated from the live command and chord registries."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import ScrollableContainer, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Label, Static

from ..chords.defaults import DEFAULT_CHORD_MAP
from ..commands.registry import REGISTRY

_GLOBAL_KEYS = [
    ("?  /  F1",   "Open this help screen"),
    ("q",          "Quit the TUI"),
    (":",          "Open the colon-command bar"),
    ("M-x",        "Open the command bar (Emacs style)"),
    ("C-g / Esc",  "Cancel pending chord or dismiss command bar"),
    ("2",          "Go to Settings screen"),
    ("4",          "Go to Service screen"),
]

_DASHBOARD_KEYS = [
    ("r", "Trigger a run for the selected watch"),
    ("a", "Approve the selected run"),
    ("s", "Skip the selected run"),
    ("d", "Delete the selected run"),
    ("R", "Refresh watch and run lists"),
    ("n", "Open the new-watch editor"),
    ("e", "Edit the selected watch"),
    ("p", "Open the project-excludes editor"),
]

_WORKFLOWS = """\
[bold]Workflow: run a one-off backup[/bold]
  1. Highlight a watch in the left pane (arrow keys or mouse)
  2. Press [bold]r[/bold]  — or  :watch run <name>
  3. Watch the run appear in the Runs pane; progress updates live

[bold]Workflow: approve a pending plan[/bold]
  1. Select the run row showing ⏳ awaiting_approval
  2. Press [bold]a[/bold]  — or  :run approve <id>

[bold]Workflow: add a new watch[/bold]
  1. Press [bold]n[/bold]  — or  :watch new
  2. Fill in source, destination, mode, interval; press Ctrl+S

[bold]Workflow: change the theme[/bold]
  • Press C-c C-t to cycle through all built-in themes
  • Or  :theme <name>  (Tab-complete the name)
  • Or open Settings (2) and pick from the dropdown

[bold]Workflow: add project-local exclude patterns[/bold]
  1. Select a watch, press [bold]p[/bold]  — or  :exclude edit
  2. Pick from presets or type a pattern, Ctrl+S to save

[bold]Workflow: store the API token[/bold]
  :secret set api_token  — then paste the token at the prompt\
"""


# ---------------------------------------------------------------------------
# Chord map → flat list of (display, action) rows
# ---------------------------------------------------------------------------

def _flatten_chords(chord_map: dict) -> list[tuple[str, str]]:
    rows = []
    for prefix, inner in chord_map.items():
        for key, action in inner.items():
            rows.append((f"{prefix}  {key}", action))
    return rows


# ---------------------------------------------------------------------------
# Screen
# ---------------------------------------------------------------------------

class HelpScreen(Screen):
    """Full-screen help with live-generated command and chord tables."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Close", show=True),
        Binding("q",      "app.pop_screen", "Close", show=False),
        Binding("f1",     "app.pop_screen", "Close", show=False),
        Binding("question_mark", "app.pop_screen", "Close", show=False),
    ]

    DEFAULT_CSS = """
    HelpScreen { layout: vertical; }

    #search-row {
        height: 3;
        padding: 0 2;
        layout: horizontal;
    }
    #search-row Label {
        width: auto;
        padding: 1 1 0 0;
        color: $text-muted;
    }
    #search-input { width: 1fr; }

    #content {
        height: 1fr;
        padding: 0 2 1 2;
    }
    .section-title {
        text-style: bold;
        color: $accent;
        margin-top: 1;
        margin-bottom: 0;
    }
    .row-key {
        color: $text;
        text-style: bold;
        width: 28;
    }
    .row-desc { color: $text-muted; }
    .row-pair {
        height: 1;
        layout: horizontal;
    }
    .workflow-block {
        margin-top: 1;
        color: $text;
    }
    """

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="search-row"):
            yield Label("/")
            yield Input(id="search-input", placeholder="filter…")
        with ScrollableContainer(id="content"):
            yield Static(id="help-body")
        yield Footer()

    def on_mount(self) -> None:
        self._render_help("")

    def on_input_changed(self, event: Input.Changed) -> None:
        self._render_help(event.value.strip().lower())

    def _render_help(self, query: str) -> None:
        lines: list[str] = []

        def _section(title: str, rows: list[tuple[str, str]]) -> None:
            matched = [(k, d) for k, d in rows if not query or query in k.lower() or query in d.lower()]
            if not matched:
                return
            lines.append(f"[bold $accent]{title}[/bold $accent]")
            for key, desc in matched:
                lines.append(f"  [bold]{key:<26}[/bold]  [dim]{desc}[/dim]")
            lines.append("")

        _section("Global keys", _GLOBAL_KEYS)
        _section("Dashboard keys", _DASHBOARD_KEYS)

        # Auto-generate from chord map
        chord_rows = _flatten_chords(DEFAULT_CHORD_MAP)
        _section("Chord bindings (Emacs-style)", chord_rows)

        # Auto-generate from command registry
        cmd_rows = [
            (f":{c.usage()}", c.summary)
            for c in REGISTRY.all()
            if c.run is not None  # skip dispatcher-only entries
        ]
        _section("Colon commands", cmd_rows)

        # Workflows — simple text filter on the whole block
        if not query or query in _WORKFLOWS.lower():
            lines.append("[bold $accent]Workflows[/bold $accent]")
            lines.append("")
            lines.append(_WORKFLOWS)

        body = self.query_one("#help-body", Static)
        body.update("\n".join(lines) if lines else "[dim]No matches[/dim]")
