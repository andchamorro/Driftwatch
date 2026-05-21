"""Tests for daemon lifecycle commands: daemon, stop, reset."""

from __future__ import annotations

import os
import signal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from driftwatch.cli import app
from driftwatch.config import (
    ConfigError,
    backup_config,
    latest_backup,
)
from driftwatch.daemon import is_running, read_pid, remove_pid, write_pid

runner = CliRunner()

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_valid_config(tmp_path: Path) -> Path:
    p = tmp_path / "driftwatch.toml"
    p.write_text(
        "[global]\n"
        "[watches.docs]\n"
        f'source = "{tmp_path / "src"}"\n'
        'destination = "remote:dst"\n'
        'mode = "mirror"\n'
    )
    return p


def _make_invalid_config(tmp_path: Path) -> Path:
    p = tmp_path / "bad.toml"
    p.write_text("[watches.docs]\n# missing source and destination\n")
    return p


# ---------------------------------------------------------------------------
# PID helpers
# ---------------------------------------------------------------------------


class TestPidHelpers:
    def test_write_and_read(self, tmp_path: Path):
        pid_path = tmp_path / "test.pid"
        with patch("driftwatch.daemon.PID_PATH", pid_path):
            write_pid(pid_path)
            assert read_pid(pid_path) == os.getpid()

    def test_read_missing_returns_none(self, tmp_path: Path):
        assert read_pid(tmp_path / "nonexistent.pid") is None

    def test_read_corrupt_returns_none(self, tmp_path: Path):
        p = tmp_path / "bad.pid"
        p.write_text("not-a-number")
        assert read_pid(p) is None

    def test_remove_missing_is_safe(self, tmp_path: Path):
        remove_pid(tmp_path / "no.pid")  # must not raise

    def test_is_running_current_process(self):
        assert is_running(os.getpid()) is True

    def test_is_running_nonexistent(self):
        with patch("os.kill", side_effect=ProcessLookupError):
            assert is_running(999999) is False


# ---------------------------------------------------------------------------
# backup_config / latest_backup
# ---------------------------------------------------------------------------


class TestBackupConfig:
    def test_creates_backup_file(self, tmp_path: Path):
        cfg = _make_valid_config(tmp_path)
        backup_dir = tmp_path / "backups"
        dest = backup_config(cfg, backup_dir)
        assert dest.exists()
        assert dest.read_text() == cfg.read_text()

    def test_missing_config_raises(self, tmp_path: Path):
        with pytest.raises(ConfigError):
            backup_config(tmp_path / "missing.toml", tmp_path / "backups")

    def test_creates_backup_dir(self, tmp_path: Path):
        cfg = _make_valid_config(tmp_path)
        backup_dir = tmp_path / "deep" / "backups"
        assert not backup_dir.exists()
        backup_config(cfg, backup_dir)
        assert backup_dir.exists()

    def test_multiple_backups_latest_is_newest(self, tmp_path: Path):
        cfg = _make_valid_config(tmp_path)
        backup_dir = tmp_path / "backups"
        backup_config(cfg, backup_dir)
        # Force a different mtime by touching the file after a small delay
        import time
        time.sleep(0.05)
        second = backup_config(cfg, backup_dir)
        assert latest_backup(backup_dir) == second

    def test_latest_backup_empty_dir(self, tmp_path: Path):
        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()
        assert latest_backup(backup_dir) is None

    def test_latest_backup_nonexistent_dir(self, tmp_path: Path):
        assert latest_backup(tmp_path / "no-such-dir") is None


# ---------------------------------------------------------------------------
# drift daemon
# ---------------------------------------------------------------------------


class TestDaemonCommand:
    def test_no_config_exits_with_error(self, tmp_path: Path):
        nonexistent = tmp_path / "no.toml"
        with (
            patch("driftwatch.cli.PID_PATH", tmp_path / "d.pid"),
            patch("driftwatch.cli.LOG_PATH", tmp_path / "d.log"),
        ):
            result = runner.invoke(app, ["daemon", "--config", str(nonexistent)])
        assert result.exit_code != 0
        assert "drift init" in result.output

    def test_already_running_exits_with_error(self, tmp_path: Path):
        pid_path = tmp_path / "d.pid"
        pid_path.write_text(str(os.getpid()))  # current process is "the daemon"
        cfg = _make_valid_config(tmp_path)
        with (
            patch("driftwatch.cli.CONFIG_PATH", cfg),
            patch("driftwatch.cli.PID_PATH", pid_path),
            patch("driftwatch.cli.LOG_PATH", tmp_path / "d.log"),
        ):
            result = runner.invoke(app, ["daemon"])
        assert result.exit_code != 0
        assert "already running" in result.output.lower()


# ---------------------------------------------------------------------------
# drift stop
# ---------------------------------------------------------------------------


class TestStopCommand:
    def test_no_pid_file_exits_with_error(self, tmp_path: Path):
        with patch("driftwatch.cli.PID_PATH", tmp_path / "no.pid"):
            result = runner.invoke(app, ["stop"])
        assert result.exit_code != 0
        assert "PID file" in result.output

    def test_stale_pid_cleans_up(self, tmp_path: Path):
        pid_path = tmp_path / "d.pid"
        pid_path.write_text("99999999")  # almost certainly not a running process
        with patch("driftwatch.cli.PID_PATH", pid_path):
            result = runner.invoke(app, ["stop"])
        assert result.exit_code != 0
        assert "Stale" in result.output
        assert not pid_path.exists()

    def test_sends_sigterm_and_removes_pid(self, tmp_path: Path):
        pid_path = tmp_path / "d.pid"
        pid_path.write_text(str(os.getpid()))
        with (
            patch("driftwatch.cli.PID_PATH", pid_path),
            patch("os.kill") as mock_kill,
            patch("driftwatch.cli._is_running", side_effect=[True, True, False]),
            patch("driftwatch.cli.time") as mock_time,
        ):
            mock_time.monotonic.side_effect = [0.0, 0.0, 1.0, 2.0]
            mock_time.sleep = MagicMock()
            result = runner.invoke(app, ["stop"])

        # SIGTERM was sent
        calls = [c for c in mock_kill.call_args_list if c.args[1] == signal.SIGTERM]
        assert len(calls) == 1
        assert result.exit_code == 0
        assert not pid_path.exists()


# ---------------------------------------------------------------------------
# drift reset
# ---------------------------------------------------------------------------


class TestResetCommand:
    def test_invalid_new_config_rejected(self, tmp_path: Path):
        bad = _make_invalid_config(tmp_path)
        with (
            patch("driftwatch.cli.CONFIG_PATH", tmp_path / "driftwatch.toml"),
            patch("driftwatch.cli.BACKUP_DIR", tmp_path / "backups"),
        ):
            result = runner.invoke(app, ["reset", "--config", str(bad)])
        assert result.exit_code != 0
        assert "Error" in result.output

    def test_valid_new_config_installed(self, tmp_path: Path):
        current = _make_valid_config(tmp_path)
        # New config (also valid)
        new_cfg = tmp_path / "new.toml"
        new_cfg.write_text(current.read_text())

        backup_dir = tmp_path / "backups"

        with (
            patch("driftwatch.cli.CONFIG_PATH", current),
            patch("driftwatch.cli.CONFIG_DIR", tmp_path),
            patch("driftwatch.cli.BACKUP_DIR", backup_dir),
            patch("driftwatch.config.BACKUP_DIR", backup_dir),
        ):
            result = runner.invoke(app, ["reset", "--config", str(new_cfg)])

        assert result.exit_code == 0
        assert "Installed" in result.output

    def test_rollback_no_backups(self, tmp_path: Path):
        backup_dir = tmp_path / "backups"
        with (
            patch("driftwatch.cli.BACKUP_DIR", backup_dir),
            patch("driftwatch.config.BACKUP_DIR", backup_dir),
        ):
            result = runner.invoke(app, ["reset", "--rollback"])
        assert result.exit_code != 0
        assert "No config backups" in result.output

    def test_rollback_restores_latest(self, tmp_path: Path):
        current = _make_valid_config(tmp_path)
        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()
        backup_config(current, backup_dir)

        with (
            patch("driftwatch.cli.CONFIG_PATH", current),
            patch("driftwatch.cli.BACKUP_DIR", backup_dir),
            patch("driftwatch.config.BACKUP_DIR", backup_dir),
        ):
            result = runner.invoke(app, ["reset", "--rollback"])

        assert result.exit_code == 0
        assert "Rolled back" in result.output

    def test_rollback_and_config_mutually_exclusive(self, tmp_path: Path):
        result = runner.invoke(
            app, ["reset", "--rollback", "--config", str(tmp_path / "x.toml")]
        )
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_no_args_signals_daemon(self, tmp_path: Path):
        pid_path = tmp_path / "d.pid"
        pid_path.write_text(str(os.getpid()))
        with (
            patch("driftwatch.cli.PID_PATH", pid_path),
            patch("os.kill") as mock_kill,
        ):
            result = runner.invoke(app, ["reset"])

        if hasattr(signal, "SIGHUP"):
            sighup_calls = [c for c in mock_kill.call_args_list if c.args[1] == signal.SIGHUP]
            assert len(sighup_calls) == 1
            assert result.exit_code == 0

    def test_no_args_no_daemon_running(self, tmp_path: Path):
        with patch("driftwatch.cli.PID_PATH", tmp_path / "no.pid"):
            result = runner.invoke(app, ["reset"])
        if hasattr(signal, "SIGHUP"):
            assert result.exit_code != 0
