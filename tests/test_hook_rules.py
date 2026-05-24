"""Tests for the declarative hook rules (hooks.toml)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from driftwatch.config import Rules, Watch
from driftwatch.engine.hook_rules import (
    HookCommand,
    HookEvent,
    _load_project_targets,
    _render,
    _resolve_targets,
    load,
    run_event,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _watch(name: str = "docs", source: Path | None = None, tmp_path: Path | None = None) -> Watch:
    src = source or (tmp_path / "src" if tmp_path else Path("/tmp/src"))
    return Watch(
        name=name,
        source=src,
        destination="remote:dst",
        mode="sync",
        rules=Rules(),
    )


def _write_hooks(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "hooks.toml"
    p.write_text(content)
    return p


# ---------------------------------------------------------------------------
# load()
# ---------------------------------------------------------------------------

class TestLoad:
    def test_missing_file_returns_empty(self, tmp_path: Path):
        assert load(tmp_path / "hooks.toml") == {}

    def test_parses_single_command(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.compress]
run = "tar -czf {target}.tar.gz {target}"
targets = ["/tmp/dir"]
""")
        hooks = load(p)
        assert "pre_sync" in hooks
        assert len(hooks["pre_sync"].commands) == 1
        cmd = hooks["pre_sync"].commands[0]
        assert cmd.name == "compress"
        assert cmd.run == "tar -czf {target}.tar.gz {target}"
        assert cmd.targets == ["/tmp/dir"]
        assert cmd.wait is True
        assert cmd.watches == []

    def test_parallel_flag(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[post_sync]
parallel = true
[post_sync.commands.notify]
run = "echo done"
""")
        hooks = load(p)
        assert hooks["post_sync"].parallel is True

    def test_watch_filter(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.selective]
watches = ["photos"]
run = "echo {watch}"
""")
        hooks = load(p)
        cmd = hooks["pre_sync"].commands[0]
        assert cmd.watches == ["photos"]

    def test_wait_false(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[post_sync]
[post_sync.commands.bg]
run = "notify-send done"
wait = false
""")
        hooks = load(p)
        assert hooks["post_sync"].commands[0].wait is False

    def test_timeout_parsed(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.slow]
run = "sleep 10"
timeout = 30
""")
        hooks = load(p)
        assert hooks["pre_sync"].commands[0].timeout == 30

    def test_unknown_event_skipped(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[bogus_event]
[bogus_event.commands.x]
run = "echo hi"
""")
        hooks = load(p)
        assert "bogus_event" not in hooks

    def test_command_missing_run_skipped(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.bad]
targets = ["/tmp"]
""")
        hooks = load(p)
        assert hooks["pre_sync"].commands == []

    def test_project_config_parsed(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.compress]
run = "tar -czf {target}.tar.gz {target}"
project_config = "{source}/.driftwatch.toml"
targets_key = "compress.targets"
""")
        hooks = load(p)
        cmd = hooks["pre_sync"].commands[0]
        assert cmd.project_config == "{source}/.driftwatch.toml"
        assert cmd.targets_key == "compress.targets"

    def test_targets_key_default(self, tmp_path: Path):
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.compress]
run = "echo hi"
project_config = "{source}/.driftwatch.toml"
""")
        hooks = load(p)
        assert hooks["pre_sync"].commands[0].targets_key == "compress.targets"


# ---------------------------------------------------------------------------
# _load_project_targets()
# ---------------------------------------------------------------------------

class TestLoadProjectTargets:
    def _write_project_cfg(self, tmp_path: Path, content: str) -> Path:
        p = tmp_path / ".driftwatch.toml"
        p.write_text(content)
        return p

    def test_reads_targets(self, tmp_path: Path):
        self._write_project_cfg(tmp_path, """
[compress]
targets = ["results", "data/outputs"]
""")
        result = _load_project_targets(str(tmp_path / ".driftwatch.toml"), "compress.targets")
        assert result == ["results", "data/outputs"]

    def test_missing_file_returns_empty(self, tmp_path: Path):
        result = _load_project_targets(str(tmp_path / "nonexistent.toml"), "compress.targets")
        assert result == []

    def test_missing_key_returns_empty(self, tmp_path: Path):
        self._write_project_cfg(tmp_path, "[compress]\n")
        result = _load_project_targets(str(tmp_path / ".driftwatch.toml"), "compress.targets")
        assert result == []

    def test_wrong_type_returns_empty(self, tmp_path: Path):
        self._write_project_cfg(tmp_path, '[compress]\ntargets = "not-a-list"\n')
        result = _load_project_targets(str(tmp_path / ".driftwatch.toml"), "compress.targets")
        assert result == []

    def test_nested_key_navigation(self, tmp_path: Path):
        self._write_project_cfg(tmp_path, """
[a.b]
c = ["x", "y"]
""")
        result = _load_project_targets(str(tmp_path / ".driftwatch.toml"), "a.b.c")
        assert result == ["x", "y"]

    def test_intermediate_key_not_dict(self, tmp_path: Path):
        self._write_project_cfg(tmp_path, '[compress]\ntargets = ["results"]\n')
        # "compress.targets.extra" — targets is a list, not a dict
        result = _load_project_targets(str(tmp_path / ".driftwatch.toml"), "compress.targets.extra")
        assert result == []


# ---------------------------------------------------------------------------
# _render()
# ---------------------------------------------------------------------------

class TestRender:
    def test_basic_substitution(self):
        assert _render("tar -czf {target}.tar.gz {target}", {"target": "/tmp/dir"}) == \
               "tar -czf /tmp/dir.tar.gz /tmp/dir"

    def test_unknown_var_left_as_is(self):
        assert _render("echo {unknown}", {}) == "echo {unknown}"

    def test_all_vars(self):
        result = _render(
            "{watch} {source} {destination} {event} {run_id}",
            {"watch": "w", "source": "/s", "destination": "r:d", "event": "pre_sync", "run_id": "1"},
        )
        assert result == "w /s r:d pre_sync 1"


# ---------------------------------------------------------------------------
# _resolve_targets()
# ---------------------------------------------------------------------------

class TestResolveTargets:
    def test_absolute_existing_path(self, tmp_path: Path):
        d = tmp_path / "mydir"
        d.mkdir()
        watch = _watch(source=tmp_path)
        result = _resolve_targets([str(d)], watch)
        assert str(d) in result

    def test_relative_path_anchored_to_source(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "subdir").mkdir()
        watch = _watch(source=src)
        result = _resolve_targets(["subdir"], watch)
        assert str(src / "subdir") in result

    def test_glob_expansion(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "a").mkdir()
        (src / "b").mkdir()
        watch = _watch(source=src)
        result = _resolve_targets(["*"], watch)
        assert len(result) == 2

    def test_no_match_returns_literal(self, tmp_path: Path):
        watch = _watch(source=tmp_path)
        result = _resolve_targets(["/nonexistent/path"], watch)
        assert result == ["/nonexistent/path"]

    def test_tilde_expanded(self, tmp_path: Path):
        watch = _watch(source=tmp_path)
        with patch("os.path.expanduser", return_value=str(tmp_path)):
            result = _resolve_targets(["~"], watch)
        assert str(tmp_path) in result


# ---------------------------------------------------------------------------
# run_event()
# ---------------------------------------------------------------------------

class TestRunEvent:
    def test_no_matching_event(self, tmp_path: Path):
        watch = _watch(tmp_path=tmp_path)
        hooks: dict = {}
        # Should not raise
        run_event(hooks, watch, "pre_sync", 1)

    def test_watch_filter_excludes_other_watch(self, tmp_path: Path):
        watch = _watch(name="docs", tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="x", run="echo hi", watches=["photos"]),
            ])
        }
        with patch("subprocess.run") as mock_run:
            run_event(hooks, watch, "pre_sync", 1)
        mock_run.assert_not_called()

    def test_watch_filter_empty_applies_to_all(self, tmp_path: Path):
        watch = _watch(name="docs", tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="x", run="echo {watch}", watches=[]),
            ])
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "pre_sync", 1)
        mock_run.assert_called_once()

    def test_command_runs_for_each_target(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "a").mkdir()
        (src / "b").mkdir()
        watch = _watch(name="docs", source=src)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="tar", run="tar -czf {target}.tar.gz {target}", targets=["*"]),
            ])
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "pre_sync", 42)
        assert mock_run.call_count == 2

    def test_wait_false_uses_popen(self, tmp_path: Path):
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "post_sync": HookEvent(commands=[
                HookCommand(name="bg", run="notify-send done", wait=False),
            ])
        }
        with patch("subprocess.run") as mock_run, patch("subprocess.Popen") as mock_popen:
            run_event(hooks, watch, "post_sync", 1)
        mock_run.assert_not_called()
        mock_popen.assert_called_once()

    def test_parallel_runs_all_commands(self, tmp_path: Path):
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "post_sync": HookEvent(
                parallel=True,
                commands=[
                    HookCommand(name="a", run="echo a"),
                    HookCommand(name="b", run="echo b"),
                ],
            )
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "post_sync", 1)
        assert mock_run.call_count == 2

    def test_nonzero_exit_logs_warning(self, tmp_path: Path):
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="fails", run="false"),
            ])
        }
        with patch("subprocess.run") as mock_run, patch("driftwatch.engine.hook_rules.log") as mock_log:
            mock_run.return_value = MagicMock(returncode=1)
            run_event(hooks, watch, "pre_sync", 1)
        mock_log.warning.assert_called()

    def test_project_config_targets_used(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "results").mkdir()
        # Write a per-project config inside the source dir
        (src / ".driftwatch.toml").write_text('[compress]\ntargets = ["results"]\n')
        watch = _watch(name="docs", source=src)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(
                    name="compress",
                    run="tar -czf {target}.tar.gz {target}",
                    project_config="{source}/.driftwatch.toml",
                    targets_key="compress.targets",
                ),
            ])
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "pre_sync", 1)
        # One invocation for the single "results" target
        assert mock_run.call_count == 1

    def test_timeout_triggers_error_log(self, tmp_path: Path):
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="slow", run="sleep 60", timeout=1),
            ])
        }
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("sleep", 1)), \
             patch("driftwatch.engine.hook_rules.log") as mock_log:
            run_event(hooks, watch, "pre_sync", 1)
        mock_log.error.assert_called()


# ---------------------------------------------------------------------------
# shell = true
# ---------------------------------------------------------------------------

class TestShellMode:
    def test_shell_true_passes_string_not_list(self, tmp_path: Path):
        """With shell=True, subprocess.run receives a plain string, not a split list."""
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="chain", run="echo a && echo b", shell=True),
            ])
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "pre_sync", 1)
        call_args = mock_run.call_args
        # First positional arg should be the raw string, not a list
        assert call_args[0][0] == "echo a && echo b"
        assert call_args[1]["shell"] is True

    def test_shell_false_passes_list(self, tmp_path: Path):
        """With shell=False (default), subprocess.run receives a split list."""
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="simple", run="echo hello", shell=False),
            ])
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            run_event(hooks, watch, "pre_sync", 1)
        call_args = mock_run.call_args
        assert call_args[0][0] == ["echo", "hello"]
        assert call_args[1]["shell"] is False

    def test_shell_parsed_from_toml(self, tmp_path: Path):
        """shell = true in hooks.toml is parsed into HookCommand.shell."""
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.chain]
run   = "echo a && echo b"
shell = true
""")
        hooks = load(p)
        cmd = hooks["pre_sync"].commands[0]
        assert cmd.shell is True

    def test_shell_default_false_from_toml(self, tmp_path: Path):
        """shell defaults to False when not specified in hooks.toml."""
        p = _write_hooks(tmp_path, """
[pre_sync]
[pre_sync.commands.simple]
run = "echo hello"
""")
        hooks = load(p)
        cmd = hooks["pre_sync"].commands[0]
        assert cmd.shell is False

    def test_shell_popen_passes_string(self, tmp_path: Path):
        """fire-and-forget (wait=false) with shell=True passes string to Popen."""
        watch = _watch(tmp_path=tmp_path)
        hooks = {
            "pre_sync": HookEvent(commands=[
                HookCommand(name="notify", run="echo done && beep", shell=True, wait=False),
            ])
        }
        with patch("subprocess.Popen") as mock_popen:
            run_event(hooks, watch, "pre_sync", 1)
        call_args = mock_popen.call_args
        assert call_args[0][0] == "echo done && beep"
        assert call_args[1]["shell"] is True
