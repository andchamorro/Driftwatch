"""Tests that Executor dispatches to the correct backend per watch."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from driftwatch.config import Rules, Watch
from driftwatch.engine.backends.base import BackendError
from driftwatch.engine.executor import Executor
from driftwatch.engine.tree import ChangePlan
from driftwatch.state.db import reset_engine_for_tests


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    reset_engine_for_tests(tmp_path / "test.db")


def _make_watch(name: str, backend: str = "rclone", mode: str = "sync") -> Watch:
    return Watch(
        name=name,
        source=Path("/tmp/src"),
        destination="/tmp/dst" if backend == "rsync" else "remote:dst",
        mode=mode,
        backend=backend,
        rules=Rules(),
    )


def _mock_backend(name: str) -> MagicMock:
    b = MagicMock()
    b.name = name
    b.scout.return_value = ChangePlan()  # empty plan → run completes immediately
    return b


class TestBackendDispatch:
    def test_rclone_watch_uses_rclone_backend(self, tmp_path):
        rclone = _mock_backend("rclone")
        rsync = _mock_backend("rsync")
        executor = Executor({"rclone": rclone, "rsync": rsync})
        watch = _make_watch("docs", backend="rclone")

        with patch("driftwatch.engine.executor._reload_hook_rules", return_value={}):
            executor.run(watch, trigger="test")

        rclone.scout.assert_called_once()
        rsync.scout.assert_not_called()

    def test_rsync_watch_uses_rsync_backend(self, tmp_path):
        rclone = _mock_backend("rclone")
        rsync = _mock_backend("rsync")
        executor = Executor({"rclone": rclone, "rsync": rsync})
        watch = _make_watch("local", backend="rsync")

        with patch("driftwatch.engine.executor._reload_hook_rules", return_value={}):
            executor.run(watch, trigger="test")

        rsync.scout.assert_called_once()
        rclone.scout.assert_not_called()

    def test_missing_backend_raises_backend_error(self, tmp_path):
        executor = Executor({"rclone": _mock_backend("rclone")})
        watch = _make_watch("local", backend="rsync")

        with patch("driftwatch.engine.executor._reload_hook_rules", return_value={}):
            # The error is caught internally and stored as a FAILED run; run() returns the run_id
            run_id = executor.run(watch, trigger="test")
        assert run_id > 0  # run was created and failed cleanly

        from driftwatch.state.db import session
        from driftwatch.state.models import Phase, Run
        from sqlmodel import select
        with session() as s:
            run = s.get(Run, run_id)
            assert run is not None
            assert run.phase == Phase.FAILED
            assert "rsync" in (run.error or "")


class TestBackendRegistry:
    def test_backends_dict_is_stored(self):
        rclone = _mock_backend("rclone")
        executor = Executor({"rclone": rclone})
        assert executor.backends["rclone"] is rclone

    def test_get_backend_returns_correct_instance(self):
        rclone = _mock_backend("rclone")
        rsync = _mock_backend("rsync")
        executor = Executor({"rclone": rclone, "rsync": rsync})
        watch = _make_watch("w", backend="rsync")
        assert executor._get_backend(watch) is rsync
