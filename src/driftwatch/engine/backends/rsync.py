"""Rsync subprocess wrapper.

Scout uses ``rsync --dry-run --itemize-changes`` with a structured
``--out-format`` to build a ChangePlan.  Sync uses ``--info=progress2``
for live progress.

Supported modes: sync, copy (mirror/archive/versioned require rclone's
--backup-dir, which has no rsync equivalent).

SSH targets (``host:path`` or ``user@host:path``) are passed verbatim;
OpenSSH resolves them via ``~/.ssh/config``.  Keys must be available
without an interactive passphrase prompt (use ssh-agent or macOS Keychain).

Limitation: per-file size is unavailable for items that rsync considers
"deleted" during dry-run (they no longer exist on the source), so those
entries carry size=0.  The threshold_bytes approval rule is therefore
applied only on the bytes that would be *transferred*, not reclaimed.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import ClassVar

from ...config import Watch
from ..tree import ChangeEntry, ChangePlan
from .base import BackendError, BackendNotFound, Progress

# Matches rsync --out-format='%i|%l|%n' lines.
# itemize_str | byte_size | path
_RE_TRANSFER = re.compile(r"^([<>.ch\*]\S*)\|(\d+)\|(.+)$")

# rsync --info=progress2 progress lines (no-human-readable bytes).
# Example: "      1,234,567  45%    2.50MB/s    0:00:33 (xfr#3, to-chk=10/50)"
# IGNORECASE: rsync uses 'kB/s' (lowercase k) for slow transfers.
_RE_PROGRESS = re.compile(
    r"^\s*([\d,]+)\s+(\d+)%\s+([\d.]+)([KMGT]?)B/s\s+(\d+):(\d+):(\d+)",
    re.IGNORECASE,
)

_SPEED_UNITS = {"": 1, "K": 1_000, "M": 1_000_000, "G": 1_000_000_000, "T": 1_000_000_000_000}


class RsyncError(BackendError):
    def __init__(self, returncode: int):
        super().__init__(f"rsync exited {returncode}")
        self.returncode = returncode


class RsyncNotFound(BackendNotFound):
    pass


class RsyncClient:
    name: ClassVar[str] = "rsync"
    supported_modes: ClassVar[frozenset[str]] = frozenset({"sync", "copy"})

    def __init__(self, binary: str = "rsync"):
        resolved = shutil.which(binary) or binary
        self.binary = resolved

    def version(self) -> str:
        result = subprocess.run(
            [self.binary, "--version"], capture_output=True, text=True, check=False
        )
        return result.stdout.splitlines()[0] if result.stdout else ""

    # ------------------------------------------------------------------
    # Scout
    # ------------------------------------------------------------------

    def scout(self, watch: Watch, *, extra_excludes: Iterable[str] = ()) -> ChangePlan:
        args = self._base_args(watch, dry_run=True, extra_excludes=extra_excludes) + [
            "--itemize-changes",
            "--out-format=%i|%l|%n",
        ]
        plan = ChangePlan()
        for line in self._stream_lines(args):
            entry = _parse_itemize_line(line)
            if entry is not None:
                plan.entries.append(entry)
        return plan

    # ------------------------------------------------------------------
    # Sync
    # ------------------------------------------------------------------

    def sync(
        self,
        watch: Watch,
        *,
        backup_dir: str | None = None,  # not used by rsync; accepted for protocol compat
        extra_excludes: Iterable[str] = (),
        on_progress: Callable[[Progress], None] | None = None,
        on_log: Callable[[dict], None] | None = None,
        on_pid: Callable[[int], None] | None = None,
    ) -> None:
        args = self._base_args(watch, dry_run=False, extra_excludes=extra_excludes) + [
            "--info=progress2",
            "--no-human-readable",
        ]
        total_bytes = 0
        transferred_bytes = 0
        for line in self._stream_lines(args, on_pid=on_pid):
            if on_log is not None:
                on_log({"msg": line})
            m = _RE_PROGRESS.match(line)
            if m and on_progress is not None:
                transferred_bytes = int(m.group(1).replace(",", ""))
                pct = int(m.group(2))
                speed_raw = float(m.group(3))
                speed_unit = m.group(4)
                speed_bps = speed_raw * _SPEED_UNITS.get(speed_unit, 1)
                h, mn, s = int(m.group(5)), int(m.group(6)), int(m.group(7))
                eta = h * 3600 + mn * 60 + s
                if pct > 0:
                    total_bytes = int(transferred_bytes * 100 / pct)
                on_progress(Progress(
                    transferred_bytes=transferred_bytes,
                    total_bytes=total_bytes,
                    transferred_files=0,
                    total_files=0,
                    eta_seconds=float(eta),
                    speed_bps=speed_bps,
                ))

    # ------------------------------------------------------------------

    def _base_args(
        self,
        watch: Watch,
        *,
        dry_run: bool,
        extra_excludes: Iterable[str] = (),
    ) -> list[str]:
        # Trailing slash on source is intentional: rsync syncs the contents
        # of source into destination, not source as a subdirectory.
        src = str(watch.source).rstrip("/") + "/"
        dst = watch.destination if watch.mode == "copy" else watch.destination

        args = [self.binary, "-a"]
        if watch.mode != "copy":
            args.append("--delete")
        if dry_run:
            args.append("--dry-run")
        if watch.filters_file and Path(watch.filters_file).exists():
            args += ["--filter-from", str(watch.filters_file)]
        if watch.bwlimit:
            # rclone accepts "10M"; rsync expects KBps integer.
            kbps = _parse_bwlimit_to_kbps(watch.bwlimit)
            if kbps is not None:
                args += [f"--bwlimit={kbps}"]
        for pat in extra_excludes:
            args += ["--exclude", pat]
        args += [src, dst]
        return args

    def _stream_lines(
        self,
        args: list[str],
        on_pid: Callable[[int], None] | None = None,
    ) -> Iterator[str]:
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except FileNotFoundError as exc:
            raise RsyncNotFound(f"rsync binary not found: {args[0]}") from exc

        if on_pid is not None:
            on_pid(proc.pid)

        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                # rsync --info=progress2 uses \r to overwrite the progress line
                # in terminal mode; when piped it may still embed \r characters.
                # Split on \r so each progress update is processed separately.
                for segment in raw.rstrip("\n").split("\r"):
                    if segment.strip():
                        yield segment
        finally:
            proc.wait()

        if proc.returncode not in (0, 24):  # 24 = partial transfer (vanished files), often OK
            raise RsyncError(proc.returncode)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def _parse_itemize_line(line: str) -> ChangeEntry | None:
    """Parse a single line from rsync --out-format='%i|%l|%n'."""
    # Deletions come through as "*deleting   path" (not via --out-format)
    stripped = line.strip()
    if stripped.startswith("*deleting"):
        path = stripped.split(None, 1)[1] if " " in stripped else ""
        if path and not path.endswith("/"):
            return ChangeEntry(path=path.strip(), op="delete", size=0)
        return None

    m = _RE_TRANSFER.match(line)
    if not m:
        return None

    itemize, size_str, path = m.group(1), m.group(2), m.group(3)
    # Skip directories and symlinks; we track file-level ops only.
    if len(itemize) >= 2 and itemize[1] in ("d", "L", "D", "S"):
        return None

    size = int(size_str)
    op = _itemize_to_op(itemize)
    if op is None:
        return None

    return ChangeEntry(path=path.strip(), op=op, size=size)


def _itemize_to_op(itemize: str) -> str | None:
    """Map an rsync itemize string to a ChangeEntry op."""
    if not itemize:
        return None
    # New item: chars 3+ are all '+' (e.g. ">f+++++++++")
    if len(itemize) > 2 and all(c == "+" for c in itemize[2:]):
        return "add"
    # Local-only attribute change (no data transfer): '.' prefix with no size/time flags
    # We skip pure permission/ownership changes — only report data changes.
    if itemize[0] == ".":
        return None
    # Any other change (size 's', timestamp 't', checksum 'c' differ) → modify
    return "modify"


_RE_BWLIMIT = re.compile(r"^\s*(?P<num>[\d.]+)\s*(?P<unit>[KMGT]?)B?\s*$", re.I)
# Bare number = bytes/s; K/M/G/T = binary multiples (matching rclone's convention)
_BWLIMIT_UNITS = {"": 1, "K": 1024, "M": 1024 * 1024, "G": 1024 * 1024 * 1024, "T": 1024 ** 4}


def _parse_bwlimit_to_kbps(bwlimit: str) -> int | None:
    """Convert rclone-style bwlimit string (e.g. '10M') to rsync KBps integer."""
    m = _RE_BWLIMIT.match(bwlimit)
    if not m:
        return None
    num = float(m.group("num"))
    unit = m.group("unit").upper()
    bytes_per_sec = num * _BWLIMIT_UNITS.get(unit, 1024)
    return max(1, int(bytes_per_sec / 1024))
