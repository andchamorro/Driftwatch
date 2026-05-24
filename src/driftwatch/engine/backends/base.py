"""Shared types and the SyncBackend protocol every backend must satisfy."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import ClassVar, Protocol

from ...config import Watch
from ..tree import ChangePlan


@dataclass
class Progress:
    transferred_bytes: int
    total_bytes: int
    transferred_files: int
    total_files: int
    eta_seconds: float | None = None
    speed_bps: float | None = None


class BackendError(RuntimeError):
    """Raised when a sync backend exits with an error."""


class BackendNotFound(BackendError):
    """Raised when the backend binary is not found on PATH."""


class SyncBackend(Protocol):
    name: ClassVar[str]
    supported_modes: ClassVar[frozenset[str]]

    def version(self) -> str: ...

    def scout(self, watch: Watch, *, extra_excludes: Iterable[str] = ()) -> ChangePlan: ...

    def sync(
        self,
        watch: Watch,
        *,
        backup_dir: str | None = None,
        extra_excludes: Iterable[str] = (),
        on_progress: Callable[[Progress], None] | None = None,
        on_log: Callable[[dict], None] | None = None,
        on_pid: Callable[[int], None] | None = None,
    ) -> None: ...
