"""Textual TUI for Driftwatch.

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

Key bindings
------------
r  trigger run for the focused watch
a  approve the focused run
s  skip the focused run
R  manual refresh
q  quit
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import httpx
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive
from textual.widgets import DataTable, Footer, Header, Label, RichLog, Static

from .. import CONFIG_PATH
from ..config import Config


def _raise_for_status(r: httpx.Response) -> None:
    """Raise RuntimeError with the API's detail message, not the raw HTTP line."""
    if r.is_success:
        return
    try:
        detail = r.json().get("detail") or r.text
    except Exception:
        detail = r.text or r.reason_phrase
    raise RuntimeError(detail)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# (rich style, icon) per phase
_PHASE = {
    "scheduled":         ("dim",         "·"),
    "scouting":          ("yellow",      "⌕"),
    "awaiting_approval": ("bold yellow", "⏳"),
    "syncing":           ("cyan",        "↑"),
    "completed":         ("green",       "✓"),
    "failed":            ("bold red",    "✗"),
    "skipped":           ("dim",         "–"),
    "aborted":           ("red",         "✗"),
}

_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_TERMINAL_PHASES = {"completed", "failed", "skipped", "aborted"}

# Events that carry a run phase update
_EVENT_PHASE: dict[str, str] = {
    "run.started":           "scouting",
    "run.scouting":          "scouting",
    "run.scouted":           "scouting",
    "run.awaiting_approval": "awaiting_approval",
    "run.syncing":           "syncing",
    "run.completed":         "completed",
    "run.failed":            "failed",
    "run.skipped":           "skipped",
    "run.aborted":           "aborted",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_bytes(n: int | None) -> str:
    if not n:
        return "—"
    for unit in ("B", "K", "M", "G", "T"):
        if abs(n) < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n:.1f} P"


def _phase_text(phase: str) -> Text:
    style, icon = _PHASE.get(phase, ("", "?"))
    return Text(f"{icon} {phase}", style=style)


def _progress_text(
    transferred: int,
    total: int,
    speed: float | None = None,
    frame: int = 0,
) -> Text:
    spinner = _SPINNER[frame % len(_SPINNER)]
    t = Text()
    t.append(spinner + " ", style="cyan")
    if total > 0:
        pct = min(100.0, transferred / total * 100)
        filled = round(pct / 100 * 10)
        t.append("█" * filled, style="cyan")
        t.append("░" * (10 - filled), style="dim")
        t.append(f" {pct:.0f}%", style="bold cyan")
        if speed and speed > 0:
            t.append(f"  {_fmt_bytes(speed)}/s", style="dim")
    else:
        t.append("░░░░░░░░░░", style="dim")
        t.append(" starting…", style="dim italic")
    return t


def _interval_label(seconds: float | None) -> str:
    if seconds is None:
        return "manual"
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h}h"
    return f"{m}m"


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

class DriftwatchTUI(App[None]):
    """Driftwatch interactive terminal dashboard."""

    TITLE = "Driftwatch"
    SUB_TITLE = "plan-then-apply sync"

    CSS = """
    Screen {
        layout: vertical;
    }

    #top {
        height: 1fr;
        layout: horizontal;
    }

    #watches-pane {
        width: 40%;
        border: solid $primary-darken-2;
        padding: 0 1;
        min-width: 32;
    }

    #runs-pane {
        width: 1fr;
        border: solid $primary-darken-2;
        padding: 0 1;
    }

    #events-pane {
        height: 9;
        border: solid $secondary-darken-2;
        padding: 0 1;
    }

    .pane-title {
        color: $text-muted;
        text-style: bold;
        margin-bottom: 1;
    }

    #status {
        height: 1;
        background: $panel;
        color: $text-muted;
        padding: 0 1;
    }

    DataTable {
        height: 1fr;
    }
    """

    BINDINGS = [
        Binding("r", "trigger_run", "Run", show=True),
        Binding("a", "approve", "Approve", show=True),
        Binding("s", "skip_run", "Skip", show=True),
        Binding("d", "delete_run", "Delete", show=True),
        Binding("R", "refresh", "Refresh", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    # ---------------------------------------------------------------------------
    # State
    # ---------------------------------------------------------------------------

    _selected_watch: reactive[str | None] = reactive(None)
    _selected_run_id: reactive[int | None] = reactive(None)
    _known_runs: dict[int, str]                              # run_id -> row key
    _last_progress: dict[int, tuple[int, int, float | None]] # run_id -> (transferred, total, speed)
    _syncing_runs: set[int]                                  # run_ids currently in syncing phase
    _anim_frame: int                                         # spinner frame counter

    # ---------------------------------------------------------------------------
    # Init
    # ---------------------------------------------------------------------------

    def __init__(self, host: str | None = None, port: int | None = None) -> None:
        super().__init__()
        self._known_runs = {}
        self._last_progress = {}
        self._syncing_runs = set()
        self._anim_frame = 0
        try:
            cfg = Config.load(CONFIG_PATH)
            self._base = f"http://{cfg.globals.api_host}:{cfg.globals.api_port}"
            self._headers: dict[str, str] = (
                {"Authorization": f"Bearer {cfg.globals.api_token}"}
                if cfg.globals.api_token
                else {}
            )
        except Exception:
            self._base = f"http://{host or '127.0.0.1'}:{port or 7733}"
            self._headers = {}

    # ---------------------------------------------------------------------------
    # Compose
    # ---------------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="top"):
            with Vertical(id="watches-pane"):
                yield Label("WATCHES", classes="pane-title")
                yield DataTable(id="watches", cursor_type="row", zebra_stripes=True)
            with Vertical(id="runs-pane"):
                yield Label("RECENT RUNS", classes="pane-title")
                yield DataTable(id="runs", cursor_type="row", zebra_stripes=True)
        with Vertical(id="events-pane"):
            yield Label("LIVE EVENTS", classes="pane-title")
            yield RichLog(id="events", highlight=True, markup=True, auto_scroll=True, max_lines=200)
        yield Static("Connecting…", id="status")
        yield Footer()

    # ---------------------------------------------------------------------------
    # Startup
    # ---------------------------------------------------------------------------

    def on_mount(self) -> None:
        w = self.query_one("#watches", DataTable)
        w.add_column("Name",     key="name")
        w.add_column("Mode",     key="mode")
        w.add_column("Interval", key="interval")
        w.add_column("Last run", key="phase")

        r = self.query_one("#runs", DataTable)
        r.add_column("ID",       key="id",       width=6)
        r.add_column("Watch",    key="watch")
        r.add_column("Phase",    key="phase")
        r.add_column("Progress", key="progress", width=24)
        r.add_column("PID",      key="pid",      width=7)

        self._do_refresh()
        self._stream_events()
        self.set_interval(0.15, self._tick_animation)

    # ---------------------------------------------------------------------------
    # HTTP helpers
    # ---------------------------------------------------------------------------

    async def _get(self, path: str) -> Any:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.get(self._base + path, headers=self._headers)
            _raise_for_status(r)
            return r.json()

    async def _post(self, path: str) -> None:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.post(self._base + path, headers=self._headers, json={})
            _raise_for_status(r)

    async def _delete(self, path: str) -> None:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.delete(
                self._base + path,
                headers={**self._headers, "content-type": "application/json"},
            )
            _raise_for_status(r)

    # ---------------------------------------------------------------------------
    # Workers
    # ---------------------------------------------------------------------------

    @work(exclusive=True, group="refresh")
    async def _do_refresh(self) -> None:
        await self._load_watches()
        await self._load_runs()

    async def _load_watches(self) -> None:
        try:
            data: list[dict] = await self._get("/api/watches")
        except Exception as exc:
            self._set_status(f"[red]⚠ Daemon unreachable — {exc}[/red]")
            return

        table = self.query_one("#watches", DataTable)
        table.clear()
        for w in data:
            last = w.get("last_run")
            phase = last["phase"] if last else None
            table.add_row(
                w["name"],
                w["mode"],
                _interval_label(w.get("interval_seconds")),
                _phase_text(phase) if phase else Text("—", style="dim"),
                key=w["name"],
            )
        n = len(data)
        self._set_status(f"[green]● Connected[/green]  {n} watch{'es' if n != 1 else ''}")

    async def _load_runs(self) -> None:
        try:
            data: list[dict] = await self._get("/api/runs?limit=30")
        except Exception:
            return

        table = self.query_one("#runs", DataTable)
        table.clear()
        self._known_runs.clear()
        for run in data:
            self._add_run_row(table, run)

    def _add_run_row(self, table: DataTable, run: dict) -> None:
        run_id: int = run["id"]
        key = str(run_id)
        if key in {str(k) for k in self._known_runs}:
            return

        phase = run["phase"]
        transferred = run.get("transferred_bytes") or 0
        planned = run.get("planned_bytes") or 0
        pid = run.get("rclone_pid")

        if phase == "syncing":
            self._syncing_runs.add(run_id)
            progress_cell: Text = _progress_text(transferred, planned, None, self._anim_frame)
        elif phase == "completed" and transferred:
            progress_cell = Text(f"✓ {_fmt_bytes(transferred)}", style="green")
        elif phase in ("failed", "skipped", "aborted"):
            progress_cell = Text("—", style="dim")
        elif planned:
            progress_cell = Text(_fmt_bytes(planned), style="dim")
        else:
            progress_cell = Text("—", style="dim")

        table.add_row(
            str(run_id),
            run["watch"],
            _phase_text(phase),
            progress_cell,
            str(pid) if pid else "—",
            key=key,
        )
        self._known_runs[run_id] = key

    def _update_run_phase(self, run_id: int, phase: str) -> None:
        if run_id not in self._known_runs:
            return
        table = self.query_one("#runs", DataTable)
        try:
            table.update_cell(str(run_id), "phase", _phase_text(phase), update_width=False)
        except Exception:
            pass
        # Track which runs are animating
        if phase == "syncing":
            self._syncing_runs.add(run_id)
        elif phase in _TERMINAL_PHASES:
            self._syncing_runs.discard(run_id)
            # Finalize progress cell and clear PID
            if phase == "completed":
                prog = self._last_progress.get(run_id)
                transferred = prog[0] if prog else 0
                self._set_cell(table, run_id, "progress",
                               Text(f"✓ {_fmt_bytes(transferred)}", style="green"))
            else:
                self._set_cell(table, run_id, "progress", Text("—", style="dim"))
            self._set_cell(table, run_id, "pid", Text("—", style="dim"))

    def _set_cell(self, table: DataTable, run_id: int, column: str, value: object) -> None:
        try:
            table.update_cell(str(run_id), column, value, update_width=False)
        except Exception:
            pass

    def _update_run_progress(self, run_id: int, transferred: int, total: int, speed: float | None) -> None:
        # Store latest data; _tick_animation owns rendering for syncing runs.
        self._last_progress[run_id] = (transferred, total, speed)

    def _tick_animation(self) -> None:
        if not self._syncing_runs:
            return
        self._anim_frame = (self._anim_frame + 1) % len(_SPINNER)
        table = self.query_one("#runs", DataTable)
        for run_id in list(self._syncing_runs):
            prog = self._last_progress.get(run_id)
            cell = _progress_text(*(prog or (0, 0, None)), self._anim_frame)
            self._set_cell(table, run_id, "progress", cell)

    def _update_run_pid(self, run_id: int, pid: int) -> None:
        if run_id not in self._known_runs:
            return
        table = self.query_one("#runs", DataTable)
        self._set_cell(table, run_id, "pid", str(pid))

    # ---------------------------------------------------------------------------
    # SSE event stream
    # ---------------------------------------------------------------------------

    @work(exclusive=False)
    async def _stream_events(self) -> None:
        log = self.query_one("#events", RichLog)
        while True:
            try:
                async with httpx.AsyncClient(timeout=None) as c:
                    async with c.stream(
                        "GET", self._base + "/api/events", headers=self._headers
                    ) as resp:
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            try:
                                ev = json.loads(line[5:].strip())
                            except json.JSONDecodeError:
                                continue
                            self._on_event(ev, log)
            except Exception:
                await asyncio.sleep(3)

    def _on_event(self, ev: dict, log: RichLog) -> None:
        kind: str = ev.get("kind", "")
        payload: dict = ev.get("data", {})
        ts = datetime.now().strftime("%H:%M:%S")

        # Format the event log line
        parts = [f"{k}={v}" for k, v in payload.items() if k not in ("kind",)]
        detail = "  ".join(parts[:4])  # cap width
        log.write(f"[dim]{ts}[/dim]  [cyan]{kind:<28}[/cyan]  {detail}")

        run_id: int | None = payload.get("run_id")

        # Live phase update
        if run_id is not None and kind in _EVENT_PHASE:
            self._update_run_phase(run_id, _EVENT_PHASE[kind])

        # In-place progress bar update (avoids full table reload)
        if kind == "run.progress" and run_id is not None:
            self._update_run_progress(
                run_id,
                payload.get("transferred_bytes", 0),
                payload.get("total_bytes", 0),
                payload.get("speed_bps"),
            )

        # rclone PID received
        if kind == "run.rclone_pid" and run_id is not None:
            pid = payload.get("pid")
            if pid is not None:
                self._update_run_pid(run_id, pid)

        # Run deleted from another client — remove row
        if kind == "run.deleted" and run_id is not None:
            if run_id in self._known_runs:
                table = self.query_one("#runs", DataTable)
                try:
                    table.remove_row(str(run_id))
                except Exception:
                    pass
                self._known_runs.pop(run_id, None)
                self._last_progress.pop(run_id, None)
                self._syncing_runs.discard(run_id)
                if self._selected_run_id == run_id:
                    self._selected_run_id = None

        # A new run appeared — prepend it
        if kind == "run.started" and run_id is not None:
            watch_name: str = payload.get("watch", "")
            table = self.query_one("#runs", DataTable)
            if run_id not in self._known_runs:
                self._add_run_row(
                    table,
                    {"id": run_id, "watch": watch_name, "phase": "scouting", "planned_bytes": 0},
                )

        # Config reload — refresh watches and runs
        if kind == "config.applied":
            self._do_refresh()

    # ---------------------------------------------------------------------------
    # Row selection tracking
    # ---------------------------------------------------------------------------

    @on(DataTable.RowHighlighted, "#watches")
    def _watch_selected(self, event: DataTable.RowHighlighted) -> None:
        self._selected_watch = str(event.row_key.value) if event.row_key else None

    @on(DataTable.RowHighlighted, "#runs")
    def _run_selected(self, event: DataTable.RowHighlighted) -> None:
        try:
            self._selected_run_id = int(str(event.row_key.value)) if event.row_key else None
        except (ValueError, TypeError):
            self._selected_run_id = None

    # ---------------------------------------------------------------------------
    # Actions
    # ---------------------------------------------------------------------------

    async def action_trigger_run(self) -> None:
        name = self._selected_watch
        if name is None:
            self._set_status("[yellow]Select a watch first (Tab to focus Watches panel)[/yellow]")
            return
        try:
            await self._post(f"/api/watches/{name}/run")
            self._set_status(f"[green]Triggered run for [bold]{name}[/bold][/green]")
        except Exception as exc:
            self._set_status(f"[red]Error: {exc}[/red]")

    async def action_approve(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self._set_status("[yellow]Select a run first (Tab to focus Runs panel)[/yellow]")
            return
        try:
            await self._post(f"/api/runs/{run_id}/approve")
            self._set_status(f"[green]Approved run {run_id}[/green]")
            self._update_run_phase(run_id, "syncing")
        except Exception as exc:
            self._set_status(f"[red]Error: {exc}[/red]")

    async def action_skip_run(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self._set_status("[yellow]Select a run first (Tab to focus Runs panel)[/yellow]")
            return
        try:
            await self._post(f"/api/runs/{run_id}/skip")
            self._set_status(f"[yellow]Skipped run {run_id}[/yellow]")
            self._update_run_phase(run_id, "skipped")
        except Exception as exc:
            self._set_status(f"[red]Error: {exc}[/red]")

    async def action_delete_run(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self._set_status("[yellow]Select a run first (Tab to focus Runs panel)[/yellow]")
            return
        try:
            await self._delete(f"/api/runs/{run_id}")
            table = self.query_one("#runs", DataTable)
            try:
                table.remove_row(str(run_id))
            except Exception:
                pass
            self._known_runs.pop(run_id, None)
            self._last_progress.pop(run_id, None)
            self._syncing_runs.discard(run_id)
            self._selected_run_id = None
            self._set_status(f"[dim]Run {run_id} deleted[/dim]")
        except Exception as exc:
            self._set_status(f"[red]Cannot delete: {exc}[/red]")

    async def action_refresh(self) -> None:
        self._set_status("Refreshing…")
        self._do_refresh()

    # ---------------------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------------------

    def _set_status(self, msg: str) -> None:
        self.query_one("#status", Static).update(msg)
