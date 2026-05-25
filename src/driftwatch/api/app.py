"""FastAPI app — the programmatic surface.

Routes:
  GET  /api/health
  GET  /api/watches
  GET  /api/watches/{name}
  POST /api/watches/{name}/run
  GET  /api/runs?watch=&limit=
  GET  /api/runs/{id}
  GET  /api/runs/{id}/tree
  POST /api/runs/{id}/approve
  POST /api/runs/{id}/skip
  GET  /api/events              (Server-Sent Events)

Static dashboard served from /.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import select
from sse_starlette.sse import EventSourceResponse

from ..config import Config
from ..engine.events import BUS
from ..engine.executor import Executor
from ..engine.scheduler import Scheduler
from ..engine.tree import ChangePlan
from ..state.db import session
from ..state.models import Phase, ProgressSample, Run

_TERMINAL_PHASES = {Phase.COMPLETED, Phase.FAILED, Phase.SKIPPED, Phase.ABORTED}

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_app(
    scheduler: Scheduler,
    executor: Executor,
    config_getter,
    *,
    pending_triggers: dict | None = None,
) -> FastAPI:
    app = FastAPI(title="Driftwatch", version="0.1.0")

    def current_config() -> Config:
        return config_getter()

    _bearer = HTTPBearer(auto_error=False)

    def _require_auth(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
    ) -> None:
        token = config_getter().globals.api_token
        if not token:
            return  # auth not configured, allow all
        # Accept token from Authorization: Bearer header OR X-API-Token header
        provided = None
        if credentials is not None:
            provided = credentials.credentials
        if provided is None:
            provided = request.headers.get("X-API-Token")
        if provided != token:
            raise HTTPException(status_code=401, detail="invalid or missing API token")

    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            token = config_getter().globals.api_token
            # If auth is configured, a valid token implies the caller is trusted.
            # If auth is not configured, require JSON content-type to block simple form posts.
            if not token:
                ct = request.headers.get("content-type", "")
                if not ct.startswith("application/json"):
                    from fastapi.responses import JSONResponse
                    return JSONResponse(
                        {"detail": "Content-Type must be application/json"},
                        status_code=415,
                    )
        return await call_next(request)

    # ---------------- Health ----------------

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    # ---------------- Watches ----------------

    @app.get("/api/watches", dependencies=[Depends(_require_auth)])
    def list_watches() -> list[dict]:
        cfg = current_config()
        return [_watch_summary(cfg, name) for name in cfg.watches]

    @app.get("/api/watches/{name}", dependencies=[Depends(_require_auth)])
    def get_watch(name: str) -> dict:
        cfg = current_config()
        if name not in cfg.watches:
            raise HTTPException(404, f"unknown watch: {name}")
        return _watch_summary(cfg, name, detail=True)

    class RunRequest(BaseModel):
        trigger: str = "api"

    @app.post("/api/watches/{name}/run", dependencies=[Depends(_require_auth)])
    def trigger_run(name: str, body: RunRequest | None = None) -> dict:
        cfg = current_config()
        if name not in cfg.watches:
            raise HTTPException(404, f"unknown watch: {name}")
        trigger = (body.trigger if body else "api") or "api"
        scheduler.run_now_async(name, trigger=trigger)
        return {"accepted": True, "watch": name}

    # ---------------- Runs ----------------

    @app.get("/api/runs", dependencies=[Depends(_require_auth)])
    def list_runs(watch: str | None = None, limit: int = 50) -> list[dict]:
        limit = min(max(limit, 1), 500)
        with session() as s:
            stmt = select(Run).order_by(Run.started_at.desc()).limit(limit)
            if watch:
                stmt = stmt.where(Run.watch == watch)
            rows = s.exec(stmt).all()
        return [_run_dict(r) for r in rows]

    @app.get("/api/runs/{run_id}", dependencies=[Depends(_require_auth)])
    def get_run(run_id: int) -> dict:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise HTTPException(404)
            samples = s.exec(
                select(ProgressSample)
                .where(ProgressSample.run_id == run_id)
                .order_by(ProgressSample.at.asc())
            ).all()
        d = _run_dict(run)
        d["progress_samples"] = [
            {
                "at": p.at.isoformat(),
                "transferred_bytes": p.transferred_bytes,
                "transferred_files": p.transferred_files,
                "speed_bps": p.speed_bps,
                "eta_seconds": p.eta_seconds,
            }
            for p in samples
        ]
        return d

    @app.get("/api/runs/{run_id}/tree", dependencies=[Depends(_require_auth)])
    def get_run_tree(run_id: int) -> dict:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise HTTPException(404)
            plan_json = run.plan_json
        plan = ChangePlan.from_json(plan_json)
        return plan.to_tree()

    @app.get("/api/runs/{run_id}/progress", dependencies=[Depends(_require_auth)])
    def get_run_progress(run_id: int) -> dict:
        """Latest live progress snapshot for a running sync (poll fallback for the TUI)."""
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise HTTPException(404)
            last_sample = s.exec(
                select(ProgressSample)
                .where(ProgressSample.run_id == run_id)
                .order_by(ProgressSample.at.desc())
                .limit(1)
            ).first()
        return {
            "run_id": run_id,
            "phase": run.phase.value,
            "current_transferred_bytes": run.current_transferred_bytes,
            "planned_bytes": run.planned_bytes,
            "current_speed_bps": run.current_speed_bps,
            "current_eta_seconds": run.current_eta_seconds,
            "sample_at": last_sample.at.isoformat() if last_sample else None,
        }

    class ApprovalRequest(BaseModel):
        by: str | None = None

    @app.delete("/api/runs/{run_id}", dependencies=[Depends(_require_auth)])
    def delete_run(run_id: int) -> dict:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise HTTPException(404)
            if run.phase in (Phase.SCOUTING, Phase.SYNCING):
                # Allow deletion of orphaned runs (daemon restart, etc.) by checking
                # whether the rclone process is still alive. If it's gone, the run
                # can never complete on its own and it's safe to remove.
                if _pid_alive(run.rclone_pid):
                    raise HTTPException(
                        409,
                        f"cannot delete a run that is actively {run.phase.value} "
                        f"(rclone pid {run.rclone_pid} is still running); "
                        "stop the daemon first or wait for rclone to finish",
                    )
            if run.phase == Phase.AWAITING_APPROVAL:
                # Best-effort: unblock the executor's waiting thread before deleting
                # the record.  If the queue is gone (e.g. daemon restart) this is a
                # no-op; _finalize handles a missing record gracefully.
                executor.submit_approval(run_id, "skip")
            samples = s.exec(
                select(ProgressSample).where(ProgressSample.run_id == run_id)
            ).all()
            for sample in samples:
                s.delete(sample)
            s.delete(run)
            s.commit()
        BUS.publish("run.deleted", run_id=run_id)
        return {"deleted": True, "run_id": run_id}

    @app.post("/api/runs/{run_id}/approve", dependencies=[Depends(_require_auth)])
    def approve(run_id: int, body: ApprovalRequest | None = None) -> dict:
        ok = executor.submit_approval(run_id, "approve")
        if not ok:
            raise HTTPException(409, "run is not awaiting approval")
        return {"accepted": True}

    @app.post("/api/runs/{run_id}/skip", dependencies=[Depends(_require_auth)])
    def skip(run_id: int) -> dict:
        ok = executor.submit_approval(run_id, "skip")
        if not ok:
            raise HTTPException(409, "run is not awaiting approval")
        return {"accepted": True}

    # ---------------- Triggers ----------------

    _pending = pending_triggers if pending_triggers is not None else {}

    @app.get("/api/triggers", dependencies=[Depends(_require_auth)])
    def list_triggers() -> list[dict]:
        out = []
        for watch_name, events in _pending.items():
            for ev in events:
                out.append({
                    "watch": watch_name,
                    "trigger_kind": ev.trigger_kind,
                    "detail": ev.detail,
                    "fired_at": ev.fired_at.isoformat(),
                })
        return out

    @app.delete("/api/triggers/{watch_name}", dependencies=[Depends(_require_auth)])
    def dismiss_triggers(watch_name: str) -> dict:
        cfg = current_config()
        if watch_name not in cfg.watches:
            raise HTTPException(404, f"unknown watch: {watch_name}")
        removed = len(_pending.pop(watch_name, []))
        return {"dismissed": removed, "watch": watch_name}

    # ---------------- Events (SSE) ----------------

    @app.get("/api/events")
    async def events():
        async def gen():
            async for ev in BUS.subscribe():
                yield {"event": ev.kind, "data": _json_dumps(ev.to_dict())}
        return EventSourceResponse(gen())

    # ---------------- Static ----------------

    if WEB_DIR.exists():
        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

        app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")

    return app


# ----------------------------------------------------------------------

def _watch_summary(cfg: Config, name: str, detail: bool = False) -> dict:
    w = cfg.watches[name]
    with session() as s:
        last = s.exec(
            select(Run).where(Run.watch == name).order_by(Run.started_at.desc()).limit(1)
        ).first()
    out: dict[str, Any] = {
        "name": w.name,
        "source": str(w.source),
        "destination": w.destination,
        "mode": w.mode,
        "interval_seconds": w.interval.total_seconds() if w.interval else None,
        "last_run": _run_dict(last) if last else None,
    }
    if detail:
        out["rules"] = asdict(w.rules)
        out["filters_file"] = str(w.filters_file) if w.filters_file else None
        out["bwlimit"] = w.bwlimit
        out["hooks"] = w.hooks
    return out


def _run_dict(run: Run) -> dict:
    return {
        "id": run.id,
        "watch": run.watch,
        "phase": run.phase.value,
        "started_at": run.started_at.isoformat(),
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
        "planned_bytes": run.planned_bytes,
        "planned_files_added": run.planned_files_added,
        "planned_files_modified": run.planned_files_modified,
        "planned_files_deleted": run.planned_files_deleted,
        "transferred_bytes": run.transferred_bytes,
        "current_transferred_bytes": run.current_transferred_bytes,
        "current_speed_bps": run.current_speed_bps,
        "current_eta_seconds": run.current_eta_seconds,
        "approved": run.approved,
        "approved_by": run.approved_by,
        "approval_reasons": run.approval_reasons,
        "error": run.error,
        "rclone_pid": run.rclone_pid,
    }


def _json_dumps(obj) -> str:
    import json
    return json.dumps(obj, default=str)


def _pid_alive(pid: int | None) -> bool:
    """Return True only if *pid* refers to a currently-running process."""
    if pid is None:
        return False
    import os
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # process exists; we just lack permission to signal it
