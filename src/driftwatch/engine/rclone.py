"""Backward-compatibility re-exports.

The rclone implementation lives in engine/backends/rclone.py.
Importing from this module continues to work so existing code and tests
that reference ``driftwatch.engine.rclone`` do not need to change.
"""

from .backends.base import Progress
from .backends.rclone import (
    RcloneClient,
    RcloneError,
    RcloneNotFound,
    _log_to_entry,
    _stats_to_progress,
)

__all__ = [
    "Progress",
    "RcloneClient",
    "RcloneError",
    "RcloneNotFound",
    "_log_to_entry",
    "_stats_to_progress",
]
