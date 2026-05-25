"""TOML read/write helpers for the TUI.

Uses tomlkit so round-trips preserve comments and table ordering.
All writes back up the file first via config.backup_config().
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import tomlkit

from .. import CONFIG_DIR, CONFIG_PATH
from ..config import backup_config


def load_main(path: Path = CONFIG_PATH) -> tomlkit.TOMLDocument:
    """Load the main config preserving comments."""
    if not path.exists():
        return tomlkit.document()
    return tomlkit.parse(path.read_text())


def save_main(doc: tomlkit.TOMLDocument, path: Path = CONFIG_PATH) -> None:
    """Backup then write *doc* to *path* atomically.

    Atomic write via a temp file + os.replace ensures the file watcher
    in daemon.py sees a single complete change rather than a partial write.
    """
    if path.exists():
        backup_config(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(tomlkit.dumps(doc))
    os.replace(tmp, path)


def load_project(source_dir: Path) -> tomlkit.TOMLDocument:
    """Load (or create blank) a .driftwatch.toml from *source_dir*."""
    path = source_dir / ".driftwatch.toml"
    if not path.exists():
        doc = tomlkit.document()
        doc.add("excludes", tomlkit.array())
        return doc
    return tomlkit.parse(path.read_text())


def save_project(source_dir: Path, doc: tomlkit.TOMLDocument) -> None:
    """Write *doc* to *source_dir*/.driftwatch.toml atomically."""
    path = source_dir / ".driftwatch.toml"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(tomlkit.dumps(doc))
    os.replace(tmp, path)


# ------------------------------------------------------------------
# Watch CRUD helpers
# ------------------------------------------------------------------

def upsert_watch(doc: tomlkit.TOMLDocument, name: str, fields: dict[str, Any]) -> None:
    """Create or update a [watches.<name>] block in *doc*.

    *fields* is a plain dict of watch keys (source, destination, mode, …).
    Sub-tables (rules, triggers, hooks) may be passed as nested dicts.
    """
    if "watches" not in doc:
        doc.add("watches", tomlkit.table())

    watches = doc["watches"]
    if name not in watches:
        watches.add(name, tomlkit.table())

    tbl = watches[name]
    _SUB_TABLES = {"rules", "triggers", "hooks"}
    for key, value in fields.items():
        if key in _SUB_TABLES and isinstance(value, dict):
            if key not in tbl:
                tbl.add(key, tomlkit.table())
            for k, v in value.items():
                tbl[key][k] = v
        else:
            tbl[key] = value


def remove_watch(doc: tomlkit.TOMLDocument, name: str) -> bool:
    """Remove *name* from the [watches] table. Returns True if it existed."""
    watches = doc.get("watches", {})
    if name not in watches:
        return False
    del watches[name]
    return True
