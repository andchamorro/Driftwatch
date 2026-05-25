"""Run a single backup end-to-end: scout → rule → (wait) → sync."""

from __future__ import annotations

import logging
import shlex
import subprocess
import threading
from datetime import UTC, datetime
from queue import Empty, Queue
from typing import Literal

from .. import HOOKS_PATH
from ..config import Watch
from ..state.db import session
from ..state.models import Phase, ProgressSample, Run
from . import rules as rules_engine
from .backends.base import BackendError, Progress, SyncBackend
from .events import BUS
from .hook_rules import HookEvent
from .hook_rules import load as load_hook_rules
from .hook_rules import run_event as run_hook_event
from .tree import ChangePlan

log = logging.getLogger(__name__)

APPROVAL_TIMEOUT_SECONDS = 24 * 60 * 60  # 24 hours; auto-skip if nobody responds

ApprovalDecision = Literal["approve", "skip"]


class Executor:
    """One Executor per daemon. Handles serialized runs per watch."""

    def __init__(self, backends: dict[str, SyncBackend]):
        self.backends = backends
        # per-watch locks prevent concurrent runs on the same watch
        self._locks: dict[str, threading.Lock] = {}
        # per-run approval channels for awaiting user input
        self._approvals: dict[int, Queue[ApprovalDecision]] = {}
        # declarative hook rules from hooks.toml (reloaded on demand)
        self._hook_rules: dict[str, HookEvent] = _reload_hook_rules()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def submit_approval(self, run_id: int, decision: ApprovalDecision) -> bool:
        q = self._approvals.get(run_id)
        if q is None:
            return False
        try:
            q.put_nowait(decision)
            return True
        except Exception:
            return False

    def is_running(self, watch_name: str) -> bool:
        """Return True if a sync run for *watch_name* is currently in progress."""
        lock = self._locks.get(watch_name)
        if lock is None:
            return False
        acquired = lock.acquire(blocking=False)
        if acquired:
            lock.release()
            return False
        return True

    def run(self, watch: Watch, *, trigger: str = "scheduled") -> int:
        lock = self._locks.setdefault(watch.name, threading.Lock())
        if not lock.acquire(blocking=False):
            log.info("watch %s already running, skipping", watch.name)
            return -1
        try:
            return self._run_locked(watch, trigger)
        finally:
            lock.release()

    # ------------------------------------------------------------------

    def _run_locked(self, watch: Watch, trigger: str) -> int:
        with session() as s:
            run = Run(watch=watch.name, phase=Phase.SCOUTING)
            s.add(run)
            s.commit()
            s.refresh(run)
            assert run.id is not None
            run_id = run.id

        BUS.publish("run.started", run_id=run_id, watch=watch.name, trigger=trigger)

        try:
            plan = self._scout_phase(watch, run_id)
            decision = self._rule_phase(watch, plan, run_id)
            if decision == "skip":
                self._finalize(run_id, Phase.SKIPPED)
                return run_id
            if plan.transfer_bytes == 0 and plan.files_deleted == 0:
                self._finalize(run_id, Phase.COMPLETED)
                return run_id
            self._sync_phase(watch, plan, run_id)
            self._finalize(run_id, Phase.COMPLETED)
            self._run_hook(watch, "post_sync", run_id)
            return run_id
        except BackendError as exc:
            self._finalize(run_id, Phase.FAILED, error=str(exc))
            self._run_hook(watch, "on_error", run_id)
            return run_id
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("run failed")
            self._finalize(run_id, Phase.FAILED, error=repr(exc))
            self._run_hook(watch, "on_error", run_id)
            return run_id

    # ------------------------------------------------------------------
    # Phases
    # ------------------------------------------------------------------

    def _get_backend(self, watch: Watch) -> SyncBackend:
        backend = self.backends.get(watch.backend)
        if backend is None:
            raise BackendError(
                f"watch {watch.name!r}: backend {watch.backend!r} is not registered; "
                f"check [global] {watch.backend} setting"
            )
        return backend

    def _scout_phase(self, watch: Watch, run_id: int) -> ChangePlan:
        self._run_hook(watch, "pre_scout", run_id)
        BUS.publish("run.scouting", run_id=run_id, watch=watch.name)
        plan = self._get_backend(watch).scout(watch, extra_excludes=watch.extra_excludes)
        with session() as s:
            run = s.get(Run, run_id)
            assert run is not None
            run.planned_bytes = plan.transfer_bytes
            run.planned_files_added = plan.files_added
            run.planned_files_modified = plan.files_modified
            run.planned_files_deleted = plan.files_deleted
            run.plan_json = plan.to_json()
            s.add(run)
            s.commit()
        BUS.publish(
            "run.scouted",
            run_id=run_id,
            watch=watch.name,
            bytes=plan.transfer_bytes,
            added=plan.files_added,
            modified=plan.files_modified,
            deleted=plan.files_deleted,
        )
        return plan

    def _rule_phase(
        self, watch: Watch, plan: ChangePlan, run_id: int
    ) -> ApprovalDecision:
        decision = rules_engine.evaluate(plan, watch.rules)
        if decision.auto_approve:
            self._mark_approved(run_id, "auto", reasons=None)
            return "approve"

        reasons = "\n".join(decision.reasons)
        with session() as s:
            run = s.get(Run, run_id)
            assert run is not None
            run.phase = Phase.AWAITING_APPROVAL
            run.approval_reasons = reasons
            s.add(run)
            s.commit()

        BUS.publish(
            "run.awaiting_approval",
            run_id=run_id,
            watch=watch.name,
            reasons=decision.reasons,
            bytes=plan.transfer_bytes,
        )

        q: Queue[ApprovalDecision] = Queue(maxsize=1)
        self._approvals[run_id] = q
        try:
            user_decision = q.get(timeout=APPROVAL_TIMEOUT_SECONDS)
        except Empty:
            log.warning("run %d timed out waiting for approval; auto-skipping", run_id)
            user_decision = "skip"
        finally:
            self._approvals.pop(run_id, None)

        if user_decision == "approve":
            self._mark_approved(run_id, "api", reasons=reasons)
        return user_decision

    def _sync_phase(self, watch: Watch, plan: ChangePlan, run_id: int) -> None:
        self._run_hook(watch, "pre_sync", run_id)
        backup_dir = _archive_backup_dir(watch) if watch.mode in ("archive", "versioned") else None
        with session() as s:
            run = s.get(Run, run_id)
            assert run is not None
            run.phase = Phase.SYNCING
            s.add(run)
            s.commit()

        BUS.publish("run.syncing", run_id=run_id, watch=watch.name,
                    total_bytes=plan.transfer_bytes)

        def on_progress(p: Progress) -> None:
            with session() as s:
                s.add(ProgressSample(
                    run_id=run_id,
                    transferred_bytes=p.transferred_bytes,
                    transferred_files=p.transferred_files,
                    eta_seconds=p.eta_seconds,
                    speed_bps=p.speed_bps,
                ))
                run_row = s.get(Run, run_id)
                if run_row is not None:
                    run_row.current_transferred_bytes = p.transferred_bytes
                    run_row.current_speed_bps = p.speed_bps
                    run_row.current_eta_seconds = p.eta_seconds
                    s.add(run_row)
                s.commit()
            BUS.publish(
                "run.progress",
                run_id=run_id,
                watch=watch.name,
                transferred_bytes=p.transferred_bytes,
                total_bytes=p.total_bytes,
                eta_seconds=p.eta_seconds,
                speed_bps=p.speed_bps,
            )

        def on_pid(pid: int) -> None:
            with session() as s:
                run = s.get(Run, run_id)
                if run is not None:
                    run.rclone_pid = pid
                    s.add(run)
                    s.commit()
            BUS.publish("run.rclone_pid", run_id=run_id, watch=watch.name, pid=pid)

        self._get_backend(watch).sync(
            watch,
            backup_dir=backup_dir,
            extra_excludes=watch.extra_excludes,
            on_progress=on_progress,
            on_pid=on_pid,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _mark_approved(
        self, run_id: int, approved_by: str, reasons: str | None
    ) -> None:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                log.warning("run %d not found when marking approved (deleted?)", run_id)
                return
            run.approved = True
            run.approved_by = approved_by
            run.approval_reasons = reasons
            s.add(run)
            s.commit()

    def _finalize(
        self, run_id: int, phase: Phase, error: str | None = None
    ) -> None:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                log.warning("run %d not found when finalizing to %s (deleted?)", run_id, phase)
                return
            run.phase = phase
            run.ended_at = datetime.now(UTC)
            if error:
                run.error = error
            # Promote live snapshot to final totals on success; clear on terminal phase.
            if phase == Phase.COMPLETED:
                if run.current_transferred_bytes > 0:
                    run.transferred_bytes = run.current_transferred_bytes
                elif run.planned_bytes:
                    # No live progress captured (sync completed before first progress
                    # callback — common for small/fast local rsync transfers).
                    run.transferred_bytes = run.planned_bytes
            run.current_transferred_bytes = 0
            run.current_speed_bps = None
            run.current_eta_seconds = None
            run.rclone_pid = None
            s.add(run)
            s.commit()
        BUS.publish(
            f"run.{phase.value}",
            run_id=run_id,
            error=error,
        )

    def reload_hook_rules(self) -> None:
        """Re-read hooks.toml from disk. Called by the daemon on config reload."""
        self._hook_rules = _reload_hook_rules()

    def _run_hook(self, watch: Watch, event: str, run_id: int) -> None:
        # 1. Legacy inline hook from driftwatch.toml (fire-and-forget, unchanged).
        cmd = watch.hooks.get(event)
        if cmd:
            log.info("running inline hook %s for %s (run %d)", event, watch.name, run_id)
            try:
                subprocess.Popen(shlex.split(cmd), env=_hook_env(watch, event, run_id))
            except Exception:
                log.exception("inline hook %s failed", event)

        # 2. Declarative rules from hooks.toml (blocking by default).
        run_hook_event(self._hook_rules, watch, event, run_id)


def _reload_hook_rules() -> dict[str, HookEvent]:
    try:
        return load_hook_rules(HOOKS_PATH)
    except Exception:
        log.exception("failed to load %s; hook rules disabled", HOOKS_PATH)
        return {}


def _hook_env(watch: Watch, event: str, run_id: int) -> dict[str, str]:
    import os
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", ""),
        "USER": os.environ.get("USER", ""),
        "LANG": os.environ.get("LANG", ""),
        "DRIFTWATCH_EVENT": event,
        "DRIFTWATCH_WATCH": watch.name,
        "DRIFTWATCH_RUN_ID": str(run_id),
        "DRIFTWATCH_SOURCE": str(watch.source),
        "DRIFTWATCH_DESTINATION": watch.destination,
    }


def _archive_backup_dir(watch: Watch) -> str:
    """rclone remote path used as --backup-dir for archive/versioned modes."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d_%H-%M-%S")
    return f"{watch.destination}/archive/{stamp}"
