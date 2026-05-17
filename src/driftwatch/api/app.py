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

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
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
from ..state.models import ProgressSample, Run

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_app(scheduler: Scheduler, executor: Executor, config_getter) -> FastAPI:
    app = FastAPI(title="Driftwatch", version="0.1.0")

    def current_config() -> Config:
        return config_getter()

    # ---------------- Health ----------------

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    # ---------------- Watches ----------------

    @app.get("/api/watches")
    def list_watches() -> list[dict]:
        cfg = current_config()
        return [_watch_summary(cfg, name) for name in cfg.watches]

    @app.get("/api/watches/{name}")
    def get_watch(name: str) -> dict:
        cfg = current_config()
        if name not in cfg.watches:
            raise HTTPException(404, f"unknown watch: {name}")
        return _watch_summary(cfg, name, detail=True)

    class RunRequest(BaseModel):
        trigger: str = "api"

    @app.post("/api/watches/{name}/run")
    def trigger_run(name: str, body: RunRequest | None = None) -> dict:
        cfg = current_config()
        if name not in cfg.watches:
            raise HTTPException(404, f"unknown watch: {name}")
        trigger = (body.trigger if body else "api") or "api"
        scheduler.run_now_async(name, trigger=trigger)
        return {"accepted": True, "watch": name}

    # ---------------- Runs ----------------

    @app.get("/api/runs")
    def list_runs(watch: str | None = None, limit: int = 50) -> list[dict]:
        with session() as s:
            stmt = select(Run).order_by(Run.started_at.desc()).limit(limit)
            if watch:
                stmt = stmt.where(Run.watch == watch)
            rows = s.exec(stmt).all()
        return [_run_dict(r) for r in rows]

    @app.get("/api/runs/{run_id}")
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

    @app.get("/api/runs/{run_id}/tree")
    def get_run_tree(run_id: int) -> dict:
        with session() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise HTTPException(404)
            plan_json = run.plan_json
        plan = ChangePlan.from_json(plan_json)
        return plan.to_tree()

    class ApprovalRequest(BaseModel):
        by: str | None = None

    @app.post("/api/runs/{run_id}/approve")
    def approve(run_id: int, body: ApprovalRequest | None = None) -> dict:
        ok = executor.submit_approval(run_id, "approve")
        if not ok:
            raise HTTPException(409, "run is not awaiting approval")
        return {"accepted": True}

    @app.post("/api/runs/{run_id}/skip")
    def skip(run_id: int) -> dict:
        ok = executor.submit_approval(run_id, "skip")
        if not ok:
            raise HTTPException(409, "run is not awaiting approval")
        return {"accepted": True}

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
        "approved": run.approved,
        "approved_by": run.approved_by,
        "approval_reasons": run.approval_reasons,
        "error": run.error,
    }


def _json_dumps(obj) -> str:
    import json
    return json.dumps(obj, default=str)
