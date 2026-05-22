"""Rclone subprocess wrapper + JSON-log parser.

We shell out to `rclone` and read its JSON log stream (--use-json-log).
The dry-run pass classifies every pending operation into a ChangeEntry.
During the real sync, log events are transformed into progress events
that the executor fans out on the event bus.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ..config import Watch, get_nested, load_project_config
from .tree import ChangeEntry, ChangePlan

# rclone dry-run messages we care about. Patterns match rclone >= 1.60.
# The JSON log payload includes: msg, object, objectType, level, source, size
RE_DRYRUN = re.compile(
    r"^Skipped (?P<op>copy|update|delete|move) as --dry-run is set"
    r"(?:\s*\(size\s*(?P<size>[\d.]+)\s*(?P<unit>[KMGT]?i?)?\))?",
    re.I,
)
RE_SIZE_UNITS = {
    "": 1, "B": 1,
    "K": 1 << 10, "KI": 1 << 10,
    "M": 1 << 20, "MI": 1 << 20,
    "G": 1 << 30, "GI": 1 << 30,
    "T": 1 << 40, "TI": 1 << 40,
}

_OP_MAP = {
    "copy": "add",     # upgraded to "modify" if destination already has it (rclone distinguishes via "update")
    "update": "modify",
    "delete": "delete",
    "move": "rename",
}


@dataclass
class Progress:
    transferred_bytes: int
    total_bytes: int
    transferred_files: int
    total_files: int
    eta_seconds: float | None = None
    speed_bps: float | None = None


class RcloneNotFound(RuntimeError):
    pass


class RcloneError(RuntimeError):
    def __init__(self, returncode: int, last_error: str | None):
        super().__init__(f"rclone exited {returncode}: {last_error or '(no message)'}")
        self.returncode = returncode
        self.last_error = last_error


class RcloneClient:
    def __init__(self, binary: str = "rclone"):
        resolved = shutil.which(binary) or binary
        self.binary = resolved

    def version(self) -> str:
        result = subprocess.run(
            [self.binary, "version"], capture_output=True, text=True, check=False
        )
        return result.stdout.splitlines()[0] if result.stdout else ""

    # ------------------------------------------------------------------
    # Scout (dry-run) — produce a ChangePlan
    # ------------------------------------------------------------------

    def scout(self, watch: Watch, backup_dir: str | None = None) -> ChangePlan:
        args = self._sync_args(watch, backup_dir=backup_dir, dry_run=True)
        plan = ChangePlan()
        for log in self._stream_json(args):
            entry = _log_to_entry(log)
            if entry is not None:
                plan.entries.append(entry)
        return plan

    # ------------------------------------------------------------------
    # Sync (real) — stream progress events
    # ------------------------------------------------------------------

    def sync(
        self,
        watch: Watch,
        *,
        backup_dir: str | None = None,
        extra_excludes: Iterable[str] = (),
        on_progress: Callable[[Progress], None] | None = None,
        on_log: Callable[[dict], None] | None = None,
        on_pid: Callable[[int], None] | None = None,
    ) -> None:
        args = self._sync_args(
            watch,
            backup_dir=backup_dir,
            dry_run=False,
            extra_excludes=extra_excludes,
        )
        last_error: str | None = None
        for log in self._stream_json(args, include_stderr=True, on_pid=on_pid):
            if on_log is not None:
                on_log(log)
            level = log.get("level")
            if level == "error":
                last_error = log.get("msg")
            if (stats := log.get("stats")) and on_progress is not None:
                on_progress(_stats_to_progress(stats))
        # Check return code via final poll in _stream_json, which raises on error
        # (raises before loop exits if process failed)
        _ = last_error  # kept for potential future use

    # ------------------------------------------------------------------

    def _sync_args(
        self,
        watch: Watch,
        *,
        backup_dir: str | None,
        dry_run: bool,
        extra_excludes: Iterable[str] = (),
    ) -> list[str]:
        # copy mode uses rclone copy (never deletes); all other modes use rclone sync.
        rclone_cmd = "copy" if watch.mode == "copy" else "sync"
        destination = watch.destination + ("/latest" if watch.mode == "archive" else "")
        args = [
            self.binary,
            rclone_cmd,
            str(watch.source),
            destination,
            "--use-json-log",
            "--log-level", "INFO",
            "--stats", "2s",
            "--stats-one-line",
        ]
        if dry_run:
            args.append("--dry-run")
        if backup_dir and watch.mode == "archive":
            args += ["--backup-dir", backup_dir]
        if watch.mode == "versioned" and backup_dir:
            # move superseded files into a single dated dir with suffix
            args += ["--backup-dir", backup_dir, "--suffix", "_" + _timestamp_suffix(backup_dir)]
        if watch.filters_file and Path(watch.filters_file).exists():
            args += ["--filter-from", str(watch.filters_file)]
        # Per-project excludes from {source}/.driftwatch.toml [sync] exclude
        project_cfg = load_project_config(watch.source)
        project_excludes = get_nested(project_cfg, "sync.exclude")
        if isinstance(project_excludes, list):
            for pat in project_excludes:
                args += ["--exclude", str(pat)]
        for pat in extra_excludes:
            args += ["--exclude", pat]
        if watch.bwlimit:
            args += ["--bwlimit", watch.bwlimit]
        return args

    def _stream_json(
        self,
        args: list[str],
        include_stderr: bool = True,
        on_pid: Callable[[int], None] | None = None,
    ) -> Iterator[dict]:
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if include_stderr else subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except FileNotFoundError as exc:
            raise RcloneNotFound(f"rclone binary not found: {args[0]}") from exc

        if on_pid is not None:
            on_pid(proc.pid)

        assert proc.stdout is not None
        last_error: str | None = None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    log = json.loads(line)
                except json.JSONDecodeError:
                    # Non-JSON noise (e.g., a stats one-liner) — skip quietly.
                    continue
                if log.get("level") == "error":
                    last_error = log.get("msg")
                yield log
        finally:
            proc.wait()

        if proc.returncode != 0:
            raise RcloneError(proc.returncode, last_error)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def _log_to_entry(log: dict) -> ChangeEntry | None:
    msg = log.get("msg", "")
    m = RE_DRYRUN.match(msg)
    if not m:
        return None
    op_raw = m.group("op").lower()
    op = _OP_MAP.get(op_raw)
    if op is None:
        return None
    path = log.get("object") or ""
    size = 0
    if (size_num := m.group("size")) and (unit := m.group("unit")):
        size = int(float(size_num) * RE_SIZE_UNITS.get(unit.upper(), 1))
    elif size_num := m.group("size"):
        size = int(float(size_num))
    # Fallback: some rclone builds include size as a top-level numeric field
    if size == 0 and isinstance(log.get("size"), (int, float)):
        size = int(log["size"])
    return ChangeEntry(path=path, op=op, size=size)


def _stats_to_progress(stats: dict) -> Progress:
    return Progress(
        transferred_bytes=int(stats.get("bytes", 0) or 0),
        total_bytes=int(stats.get("totalBytes", 0) or 0),
        transferred_files=int(stats.get("transfers", 0) or 0),
        total_files=int(stats.get("totalTransfers", 0) or 0),
        eta_seconds=stats.get("eta"),
        speed_bps=stats.get("speed"),
    )


def _timestamp_suffix(backup_dir: str) -> str:
    # backup_dir like "remote:archive/2026-04-23_12-34-56" -> return the tail.
    tail = backup_dir.rsplit("/", 1)[-1]
    return tail or "backup"
