"""Auto-discover the project directory for .driftwatch.toml editing."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .state import AppState


def find_project_root(start: Path) -> Path | None:
    """Walk up from *start* looking for .driftwatch.toml or .git.

    Returns the directory that contains the marker, or None if not found.
    Stops at the filesystem root.
    """
    current = start.resolve()
    for candidate in [current, *current.parents]:
        if (candidate / ".driftwatch.toml").exists():
            return candidate
        if (candidate / ".git").exists():
            return candidate
    return None


def candidate_dirs(state: "AppState", selected_watch_name: str | None = None) -> list[Path]:
    """Return project directories to offer in the excludes editor.

    Priority:
    1. Source dir of the currently selected watch
    2. Project root found by walking up from CWD
    3. Source dirs of all other watches

    Duplicates are removed, preserving order.
    """
    seen: set[Path] = set()
    result: list[Path] = []

    def _add(p: Path | None) -> None:
        if p and p not in seen:
            seen.add(p)
            result.append(p)

    if state.config:
        # Selected watch first
        if selected_watch_name and selected_watch_name in state.config.watches:
            _add(state.config.watches[selected_watch_name].source)

        # CWD project root
        _add(find_project_root(Path.cwd()))

        # All remaining watch source dirs
        for watch in state.config.watches.values():
            _add(watch.source)

    return result
