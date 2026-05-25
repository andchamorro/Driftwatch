"""SQLModel tables for persisted state."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from sqlmodel import Field, SQLModel


class Phase(StrEnum):
    SCHEDULED = "scheduled"
    SCOUTING = "scouting"
    AWAITING_APPROVAL = "awaiting_approval"
    SYNCING = "syncing"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ABORTED = "aborted"


class Run(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    watch: str = Field(index=True)
    phase: Phase = Field(default=Phase.SCHEDULED, index=True)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC), index=True)
    ended_at: datetime | None = None

    # Planned (from scout)
    planned_bytes: int = 0
    planned_files_added: int = 0
    planned_files_modified: int = 0
    planned_files_deleted: int = 0

    # Actual (from sync) — finalized on completion
    transferred_bytes: int = 0
    transferred_files: int = 0

    # Live progress snapshot — updated on every on_progress callback; reset on terminal phase
    current_transferred_bytes: int = 0
    current_speed_bps: float | None = None
    current_eta_seconds: float | None = None

    # Serialized change plan (JSON). Stored as TEXT.
    plan_json: str | None = None

    approved: bool = False
    approval_reasons: str | None = None  # newline-joined rule triggers, if any
    approved_by: str | None = None       # "auto" | "user:<name>" | "api"

    error: str | None = None
    rclone_pid: int | None = None   # PID of the rclone process during sync


class ProgressSample(SQLModel, table=True):
    """Periodic snapshot of bytes/files transferred during a run."""

    id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="run.id", index=True)
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    transferred_bytes: int = 0
    transferred_files: int = 0
    eta_seconds: float | None = None
    speed_bps: float | None = None
