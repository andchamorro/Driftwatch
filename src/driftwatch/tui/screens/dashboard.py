"""Main 3-pane dashboard screen: Watches | Runs | Events."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from typing import Any

from rich.text import Text
from textual import on, work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Label, RichLog, Static

from ..api_client import APIClient
from ..state import AppState, ProgressSnapshot

# ---------------------------------------------------------------------------
# Constants (unchanged from original app.py)
# ---------------------------------------------------------------------------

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


def _fmt_bytes(n: int | None) -> str:
    if n is None:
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
            t.append(f"  {_fmt_bytes(int(speed))}/s", style="dim")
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
# Dashboard screen
# ---------------------------------------------------------------------------

class DashboardScreen(Screen):
    """3-pane overview: watches (left), runs (right), events (bottom)."""

    BINDINGS = [
        Binding("r", "trigger_run", "Run", show=True),
        Binding("a", "approve", "Approve", show=True),
        Binding("s", "skip_run", "Skip", show=True),
        Binding("d", "delete_run", "Delete", show=True),
        Binding("R", "refresh", "Refresh", show=True),
        Binding("n", "watch_new", "New watch", show=True),
        Binding("e", "watch_edit", "Edit watch", show=True),
        Binding("p", "project_excludes", "Excludes", show=True),
    ]

    CSS = """
    DashboardScreen {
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

    def __init__(self, state: AppState, client: APIClient):
        super().__init__()
        self._state = state
        self._client = client
        self._selected_watch: str | None = None
        self._selected_run_id: int | None = None
        self._anim_frame: int = 0
        self._last_sse_at: float = 0.0  # monotonic timestamp of last SSE event received
        self._sse_started: bool = False  # start SSE exactly once, after first data load

    def compose(self):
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
        self.set_interval(0.15, self._tick_animation)
        self._poll_progress()  # belt-and-braces fallback for stale SSE

    # ------------------------------------------------------------------
    # Workers
    # ------------------------------------------------------------------

    @work(exclusive=True, group="refresh")
    async def _do_refresh(self) -> None:
        await self._load_watches()
        await self._load_runs()
        # Start SSE only after known_runs is populated to avoid dropped events.
        # Guard ensures only one SSE worker ever runs — prevents fd leak on re-refresh.
        if not self._sse_started:
            self._sse_started = True
            self._stream_events()

    async def _load_watches(self) -> None:
        try:
            data: list[dict] = await self._client.list_watches()
        except Exception as exc:
            self._set_status(f"[red]⚠ Daemon unreachable — {exc}[/red]")
            return

        table = self.query_one("#watches", DataTable)
        old_row = table.cursor_row  # preserve cursor position across rebuild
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
        if table.row_count > 0 and old_row > 0:
            table.move_cursor(row=min(old_row, table.row_count - 1))
        n = len(data)
        self._set_status(f"[green]● Connected[/green]  {n} watch{'es' if n != 1 else ''}")

    async def _load_runs(self) -> None:
        try:
            data: list[dict] = await self._client.list_runs(limit=30)
        except Exception:
            return

        table = self.query_one("#runs", DataTable)
        old_row = table.cursor_row  # preserve cursor position across rebuild
        table.clear()
        self._state.known_runs.clear()
        self._state.syncing_runs.clear()
        self._state.live_progress.clear()

        for run in data:
            self._add_run_row(table, run)
        if table.row_count > 0 and old_row > 0:
            table.move_cursor(row=min(old_row, table.row_count - 1))

    def _add_run_row(self, table: DataTable, run: dict) -> None:
        run_id: int = run["id"]
        if run_id in self._state.known_runs:
            return

        phase = run["phase"]
        # Seed live_progress from current_* fields so progress is real on open.
        current = run.get("current_transferred_bytes") or 0
        planned = run.get("planned_bytes") or 0
        speed = run.get("current_speed_bps")
        pid = run.get("rclone_pid")

        if phase == "syncing":
            self._state.syncing_runs.add(run_id)
            self._state.live_progress[run_id] = ProgressSnapshot(current, planned, speed)
            progress_cell: Text = _progress_text(current, planned, speed, self._anim_frame)
        elif phase == "completed":
            transferred = run.get("transferred_bytes") or 0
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
            key=str(run_id),
        )
        self._state.known_runs[run_id] = run

    # ------------------------------------------------------------------
    # SSE stream
    # ------------------------------------------------------------------

    @work(exclusive=True, group="sse")
    async def _stream_events(self) -> None:
        log = self.query_one("#events", RichLog)
        backoff = 1
        while True:
            try:
                self._state.sse_connected = True
                async for ev in self._client.stream_events():
                    backoff = 1  # reset on each received event
                    self._on_event(ev, log)
            except Exception:
                pass
            finally:
                # CancelledError (BaseException) also reaches here — keeps field accurate
                self._state.sse_connected = False
            self._set_status(f"[yellow]◌ Reconnecting in {backoff}s…[/yellow]")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 10)

    def _on_event(self, ev: dict, log: RichLog) -> None:
        self._last_sse_at = time.monotonic()
        kind: str = ev.get("kind", "")
        payload: dict = ev.get("data", {})
        ts = datetime.now().strftime("%H:%M:%S")

        parts = [f"{k}={v}" for k, v in payload.items() if k != "kind"]
        detail = "  ".join(parts[:4])
        log.write(f"[dim]{ts}[/dim]  [cyan]{kind:<28}[/cyan]  {detail}")

        run_id: int | None = payload.get("run_id")

        if run_id is not None and kind in _EVENT_PHASE:
            self._update_run_phase(run_id, _EVENT_PHASE[kind])

        if kind == "run.progress" and run_id is not None:
            snap = ProgressSnapshot(
                transferred=payload.get("transferred_bytes", 0),
                total=payload.get("total_bytes", 0),
                speed=payload.get("speed_bps"),
            )
            self._state.live_progress[run_id] = snap

        if kind == "run.rclone_pid" and run_id is not None:
            pid = payload.get("pid")
            if pid is not None:
                self._update_run_pid(run_id, pid)

        if kind == "run.deleted" and run_id is not None:
            if run_id in self._state.known_runs:
                table = self.query_one("#runs", DataTable)
                try:
                    table.remove_row(str(run_id))
                except Exception:
                    pass
                self._state.known_runs.pop(run_id, None)
                self._state.live_progress.pop(run_id, None)
                self._state.syncing_runs.discard(run_id)
                if self._selected_run_id == run_id:
                    self._selected_run_id = None

        if kind == "run.started" and run_id is not None:
            watch_name: str = payload.get("watch", "")
            table = self.query_one("#runs", DataTable)
            if run_id not in self._state.known_runs:
                self._add_run_row(
                    table,
                    {"id": run_id, "watch": watch_name, "phase": "scouting",
                     "planned_bytes": 0, "current_transferred_bytes": 0},
                )

        if kind == "config.applied":
            self._do_refresh()

    # ------------------------------------------------------------------
    # Progress polling fallback
    # ------------------------------------------------------------------

    @work(exclusive=True, group="progress_poll")
    async def _poll_progress(self) -> None:
        """Poll /api/runs/{id}/progress for syncing runs when SSE is quiet.

        Fires every 1.5 s but only calls the API when there are active syncing
        runs AND no SSE event has arrived in the last 3 s (SSE is quiet/stale).
        """
        while True:
            await asyncio.sleep(1.5)
            if not self._state.syncing_runs:
                continue
            sse_age = time.monotonic() - self._last_sse_at
            if sse_age < 3.0:
                continue  # SSE is delivering events fine
            for run_id in list(self._state.syncing_runs):
                try:
                    d = await self._client.run_progress(run_id)
                    snap = ProgressSnapshot(
                        transferred=d.get("current_transferred_bytes", 0),
                        total=d.get("planned_bytes", 0),
                        speed=d.get("current_speed_bps"),
                    )
                    self._state.live_progress[run_id] = snap
                    # If the run has finished (daemon restarted, etc.), close it out.
                    phase = d.get("phase", "")
                    if phase in _TERMINAL_PHASES:
                        self._update_run_phase(run_id, phase)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Run updates
    # ------------------------------------------------------------------

    def _update_run_phase(self, run_id: int, phase: str) -> None:
        if run_id not in self._state.known_runs:
            return
        table = self.query_one("#runs", DataTable)
        try:
            table.update_cell(str(run_id), "phase", _phase_text(phase), update_width=False)
        except Exception:
            pass
        if phase == "syncing":
            self._state.syncing_runs.add(run_id)
        elif phase in _TERMINAL_PHASES:
            self._state.syncing_runs.discard(run_id)
            snap = self._state.live_progress.get(run_id)
            if phase == "completed":
                transferred = snap.transferred if snap else 0
                self._set_cell(table, run_id, "progress",
                               Text(f"✓ {_fmt_bytes(transferred)}", style="green"))
            else:
                self._set_cell(table, run_id, "progress", Text("—", style="dim"))
            self._set_cell(table, run_id, "pid", Text("—", style="dim"))

    def _update_run_pid(self, run_id: int, pid: int) -> None:
        if run_id not in self._state.known_runs:
            return
        self._set_cell(self.query_one("#runs", DataTable), run_id, "pid", str(pid))

    def _set_cell(self, table: DataTable, run_id: int, column: str, value: object) -> None:
        try:
            table.update_cell(str(run_id), column, value, update_width=False)
        except Exception:
            pass

    def _tick_animation(self) -> None:
        if not self._state.syncing_runs:
            return
        self._anim_frame = (self._anim_frame + 1) % len(_SPINNER)
        table = self.query_one("#runs", DataTable)
        for run_id in list(self._state.syncing_runs):
            snap = self._state.live_progress.get(run_id)
            cell = _progress_text(
                snap.transferred if snap else 0,
                snap.total if snap else 0,
                snap.speed if snap else None,
                self._anim_frame,
            )
            self._set_cell(table, run_id, "progress", cell)

    # ------------------------------------------------------------------
    # Row selection
    # ------------------------------------------------------------------

    @on(DataTable.RowHighlighted, "#watches")
    def _watch_selected(self, event: DataTable.RowHighlighted) -> None:
        self._selected_watch = str(event.row_key.value) if event.row_key else None

    @on(DataTable.RowHighlighted, "#runs")
    def _run_selected(self, event: DataTable.RowHighlighted) -> None:
        try:
            self._selected_run_id = int(str(event.row_key.value)) if event.row_key else None
        except (ValueError, TypeError):
            self._selected_run_id = None

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    async def action_trigger_run(self) -> None:
        name = self._selected_watch
        if name is None:
            self._set_status("[yellow]Select a watch first (Tab to focus Watches panel)[/yellow]")
            return
        try:
            await self._client.trigger_run(name)
            self._set_status(f"[green]Triggered run for [bold]{name}[/bold][/green]")
        except Exception as exc:
            self._set_status(f"[red]Error: {exc}[/red]")

    async def action_approve(self) -> None:
        run_id = self._selected_run_id
        if run_id is None:
            self._set_status("[yellow]Select a run first (Tab to focus Runs panel)[/yellow]")
            return
        try:
            await self._client.approve_run(run_id)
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
            await self._client.skip_run(run_id)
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
            await self._client.delete_run(run_id)
            table = self.query_one("#runs", DataTable)
            try:
                table.remove_row(str(run_id))
            except Exception:
                pass
            self._state.known_runs.pop(run_id, None)
            self._state.live_progress.pop(run_id, None)
            self._state.syncing_runs.discard(run_id)
            self._selected_run_id = None
            self._set_status(f"[dim]Run {run_id} deleted[/dim]")
        except Exception as exc:
            self._set_status(f"[red]Cannot delete: {exc}[/red]")

    async def action_refresh(self) -> None:
        self._set_status("Refreshing…")
        self._do_refresh()

    async def action_watch_new(self) -> None:
        from ..screens.watch_edit import WatchEditScreen
        await self.app.push_screen(WatchEditScreen(self._state))

    async def action_watch_edit(self) -> None:
        from ..screens.watch_edit import WatchEditScreen
        await self.app.push_screen(WatchEditScreen(self._state, self._selected_watch))

    async def action_project_excludes(self) -> None:
        from ..screens.project_excludes import ProjectExcludesScreen
        await self.app.push_screen(ProjectExcludesScreen(self._state, self._selected_watch))

    def action_watch_delete(self) -> None:
        name = self._selected_watch or "<name>"
        self._set_status(f"[yellow]Use  :watch delete {name}  to confirm deletion[/yellow]")

    def action_events_focus(self) -> None:
        try:
            self.query_one("#events").focus()
        except Exception:
            pass

    # ------------------------------------------------------------------

    def _set_status(self, msg: str) -> None:
        self.query_one("#status", Static).update(msg)

    def _set_chord_hint(self, prefix: str) -> None:
        """Display or clear the pending chord prefix in the status bar."""
        if prefix:
            self._set_status(f"[cyan]chord: {prefix} …[/cyan]")
        else:
            # Restore connected status
            n = len(self._state.known_runs)
            watches_n = self.query_one("#watches", DataTable).row_count
            self._set_status(
                f"[green]● Connected[/green]  {watches_n} watch{'es' if watches_n != 1 else ''}"
                f"  {n} run{'s' if n != 1 else ''}"
            )
