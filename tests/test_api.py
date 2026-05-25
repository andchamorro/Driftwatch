"""FastAPI route integration tests using TestClient."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from driftwatch.api.app import create_app
from driftwatch.config import Config, GlobalConfig, Rules, Watch
from driftwatch.engine.executor import Executor
from driftwatch.engine.scheduler import Scheduler
from driftwatch.state.db import reset_engine_for_tests, session
from driftwatch.state.models import Phase, Run


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    reset_engine_for_tests(tmp_path / "test.db")


def _make_watch(name: str = "docs") -> Watch:
    return Watch(
        name=name,
        source=Path("/tmp/src"),
        destination="remote:dst",
        mode="sync",
        rules=Rules(),
    )


def _make_config(*watches: Watch) -> Config:
    return Config(
        path=Path("/fake/driftwatch.toml"),
        globals=GlobalConfig(),
        watches={w.name: w for w in watches},
    )


@pytest.fixture()
def client(tmp_path: Path):
    backends = {"rclone": MagicMock()}
    executor = Executor(backends)
    scheduler = MagicMock(spec=Scheduler)
    cfg = _make_config(_make_watch("docs"), _make_watch("photos"))
    app = create_app(scheduler, executor, lambda: cfg)
    return TestClient(app), executor, scheduler, cfg


class TestHealth:
    def test_ok(self, client):
        c, *_ = client
        r = c.get("/api/health")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}


class TestWatches:
    def test_list_returns_all_watches(self, client):
        c, *_ = client
        r = c.get("/api/watches")
        assert r.status_code == 200
        names = [w["name"] for w in r.json()]
        assert "docs" in names
        assert "photos" in names

    def test_get_known_watch(self, client):
        c, *_ = client
        r = c.get("/api/watches/docs")
        assert r.status_code == 200
        assert r.json()["name"] == "docs"
        assert "rules" in r.json()

    def test_get_unknown_watch_returns_404(self, client):
        c, *_ = client
        r = c.get("/api/watches/missing")
        assert r.status_code == 404

    def test_trigger_run_accepted(self, client):
        c, executor, scheduler, cfg = client
        r = c.post("/api/watches/docs/run", json={})
        assert r.status_code == 200
        assert r.json()["accepted"] is True
        scheduler.run_now_async.assert_called_once()
        assert scheduler.run_now_async.call_args[0][0] == "docs"

    def test_trigger_run_unknown_watch(self, client):
        c, *_ = client
        r = c.post("/api/watches/ghost/run", json={})
        assert r.status_code == 404


class TestRuns:
    def _insert_run(self, watch: str = "docs", phase: Phase = Phase.COMPLETED) -> int:
        with session() as s:
            run = Run(watch=watch, phase=phase)
            s.add(run)
            s.commit()
            s.refresh(run)
            assert run.id is not None
            return run.id

    def test_list_runs_empty(self, client):
        c, *_ = client
        r = c.get("/api/runs")
        assert r.status_code == 200
        assert r.json() == []

    def test_list_runs_returns_entries(self, client):
        c, *_ = client
        self._insert_run("docs")
        r = c.get("/api/runs")
        assert r.status_code == 200
        assert len(r.json()) == 1
        assert r.json()[0]["watch"] == "docs"

    def test_list_runs_filter_by_watch(self, client):
        c, *_ = client
        self._insert_run("docs")
        self._insert_run("photos")
        r = c.get("/api/runs?watch=docs")
        assert r.status_code == 200
        assert all(row["watch"] == "docs" for row in r.json())

    def test_get_run(self, client):
        c, *_ = client
        run_id = self._insert_run()
        r = c.get(f"/api/runs/{run_id}")
        assert r.status_code == 200
        assert r.json()["id"] == run_id
        assert "progress_samples" in r.json()

    def test_get_run_missing(self, client):
        c, *_ = client
        r = c.get("/api/runs/9999")
        assert r.status_code == 404

    def test_get_run_tree(self, client):
        c, *_ = client
        run_id = self._insert_run()
        r = c.get(f"/api/runs/{run_id}/tree")
        assert r.status_code == 200
        assert "children" in r.json()

    def test_list_runs_includes_current_progress_fields(self, client):
        c, *_ = client
        with session() as s:
            run = Run(
                watch="docs",
                phase=Phase.SYNCING,
                current_transferred_bytes=1024,
                current_speed_bps=512.0,
                current_eta_seconds=30.0,
            )
            s.add(run)
            s.commit()
            s.refresh(run)
        r = c.get("/api/runs")
        assert r.status_code == 200
        row = r.json()[0]
        assert row["current_transferred_bytes"] == 1024
        assert row["current_speed_bps"] == 512.0
        assert row["current_eta_seconds"] == 30.0

    def test_get_run_progress_syncing(self, client):
        c, *_ = client
        with session() as s:
            run = Run(
                watch="docs",
                phase=Phase.SYNCING,
                planned_bytes=4096,
                current_transferred_bytes=2048,
                current_speed_bps=1000.0,
                current_eta_seconds=2.0,
            )
            s.add(run)
            s.commit()
            s.refresh(run)
            run_id = run.id
        r = c.get(f"/api/runs/{run_id}/progress")
        assert r.status_code == 200
        d = r.json()
        assert d["run_id"] == run_id
        assert d["phase"] == "syncing"
        assert d["current_transferred_bytes"] == 2048
        assert d["planned_bytes"] == 4096
        assert d["current_speed_bps"] == 1000.0
        assert d["current_eta_seconds"] == 2.0
        assert d["sample_at"] is None  # no ProgressSample rows

    def test_get_run_progress_missing_returns_404(self, client):
        c, *_ = client
        r = c.get("/api/runs/9999/progress")
        assert r.status_code == 404


class TestDeleteRun:
    def _insert_run(self, phase: Phase, rclone_pid: int | None = None) -> int:
        with session() as s:
            run = Run(watch="docs", phase=phase, rclone_pid=rclone_pid)
            s.add(run)
            s.commit()
            s.refresh(run)
            assert run.id is not None
            return run.id

    _JSON = {"content-type": "application/json"}

    def test_delete_completed_run(self, client):
        c, *_ = client
        run_id = self._insert_run(Phase.COMPLETED)
        r = c.delete(f"/api/runs/{run_id}", headers=self._JSON)
        assert r.status_code == 200
        assert r.json()["deleted"] is True

    def test_delete_missing_run_returns_404(self, client):
        c, *_ = client
        r = c.delete("/api/runs/9999", headers=self._JSON)
        assert r.status_code == 404

    def test_delete_syncing_with_live_pid_returns_409(self, client):
        import os
        c, *_ = client
        # Use our own PID — it's definitely alive
        run_id = self._insert_run(Phase.SYNCING, rclone_pid=os.getpid())
        r = c.delete(f"/api/runs/{run_id}", headers=self._JSON)
        assert r.status_code == 409

    def test_delete_syncing_with_dead_pid_succeeds(self, client):
        c, *_ = client
        from unittest.mock import patch
        run_id = self._insert_run(Phase.SYNCING, rclone_pid=99999)
        with patch("driftwatch.api.app._pid_alive", return_value=False):
            r = c.delete(f"/api/runs/{run_id}", headers=self._JSON)
        assert r.status_code == 200
        assert r.json()["deleted"] is True

    def test_delete_syncing_with_no_pid_succeeds(self, client):
        """Orphaned syncing run with no rclone_pid (e.g. daemon killed during scout→sync)."""
        c, *_ = client
        run_id = self._insert_run(Phase.SYNCING, rclone_pid=None)
        r = c.delete(f"/api/runs/{run_id}", headers=self._JSON)
        assert r.status_code == 200

    def test_delete_awaiting_approval_succeeds(self, client):
        c, *_ = client
        run_id = self._insert_run(Phase.AWAITING_APPROVAL)
        r = c.delete(f"/api/runs/{run_id}", headers=self._JSON)
        assert r.status_code == 200


class TestApproval:
    def _awaiting_run(self) -> int:
        with session() as s:
            run = Run(watch="docs", phase=Phase.AWAITING_APPROVAL)
            s.add(run)
            s.commit()
            s.refresh(run)
            assert run.id is not None
            return run.id

    def test_approve_not_awaiting_returns_409(self, client):
        c, *_ = client
        with session() as s:
            run = Run(watch="docs", phase=Phase.COMPLETED)
            s.add(run)
            s.commit()
            s.refresh(run)
            run_id = run.id
        r = c.post(f"/api/runs/{run_id}/approve", json={})
        assert r.status_code == 409

    def test_skip_not_awaiting_returns_409(self, client):
        c, *_ = client
        with session() as s:
            run = Run(watch="docs", phase=Phase.COMPLETED)
            s.add(run)
            s.commit()
            s.refresh(run)
            run_id = run.id
        r = c.post(f"/api/runs/{run_id}/skip", json={})
        assert r.status_code == 409

    def test_approve_queued_run(self, client):
        c, executor, *_ = client
        run_id = self._awaiting_run()
        # Pre-register a queue so submit_approval succeeds
        from queue import Queue
        q: Queue = Queue(maxsize=1)
        executor._approvals[run_id] = q

        r = c.post(f"/api/runs/{run_id}/approve", json={})
        assert r.status_code == 200
        assert q.get_nowait() == "approve"

    def test_skip_queued_run(self, client):
        c, executor, *_ = client
        run_id = self._awaiting_run()
        from queue import Queue
        q: Queue = Queue(maxsize=1)
        executor._approvals[run_id] = q

        r = c.post(f"/api/runs/{run_id}/skip", json={})
        assert r.status_code == 200
        assert q.get_nowait() == "skip"


class TestAuth:
    def _make_cfg_with_token(self, token: str) -> Config:
        cfg = _make_config(_make_watch("docs"))
        cfg.globals.api_token = token
        return cfg

    def test_protected_route_no_token_returns_401(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = self._make_cfg_with_token("secret123")
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/watches")
        assert r.status_code == 401

    def test_protected_route_wrong_token_returns_401(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = self._make_cfg_with_token("secret123")
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/watches", headers={"Authorization": "Bearer wrongtoken"})
        assert r.status_code == 401

    def test_protected_route_correct_bearer_token(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = self._make_cfg_with_token("secret123")
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/watches", headers={"Authorization": "Bearer secret123"})
        assert r.status_code == 200

    def test_protected_route_x_api_token_header(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = self._make_cfg_with_token("secret123")
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/watches", headers={"X-API-Token": "secret123"})
        assert r.status_code == 200

    def test_health_exempt_from_auth(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = self._make_cfg_with_token("secret123")
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/health")
        assert r.status_code == 200

    def test_no_token_configured_allows_all(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = _make_config(_make_watch("docs"))
        # api_token is None by default
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.get("/api/watches")
        assert r.status_code == 200


class TestCSRF:
    def test_post_without_json_content_type_rejected(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = _make_config(_make_watch("docs"))
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=False)
        # Send a form-encoded POST (simulating CSRF)
        r = c.post("/api/watches/docs/run", content="watch=docs", headers={"content-type": "application/x-www-form-urlencoded"})
        assert r.status_code == 415

    def test_post_with_json_content_type_allowed(self):
        executor = Executor({"rclone": MagicMock()})
        scheduler = MagicMock(spec=Scheduler)
        cfg = _make_config(_make_watch("docs"))
        app = create_app(scheduler, executor, lambda: cfg)
        c = TestClient(app, raise_server_exceptions=True)
        r = c.post("/api/watches/docs/run", json={})
        assert r.status_code == 200
