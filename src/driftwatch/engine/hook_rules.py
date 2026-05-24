"""Declarative hook rules loaded from ~/.config/driftwatch/hooks.toml.

File format (lefthook-style)
-----------------------------

    [pre_sync]
    parallel = false          # run commands sequentially (default)

      [pre_sync.commands.compress-projects]
      watches = ["documents"]               # omit = applies to all watches
      targets = [                           # omit = run once with no {target}
          "~/Documents/Projects",
          "~/Documents/Work",
      ]
      # Alternatively, read targets from a per-project config file:
      project_config = "{source}/.driftwatch.toml"
      targets_key    = "compress.targets"   # dotted TOML key; default "compress.targets"
      run     = "tar -czf {target}.tar.gz.tmp -C {source} {target_name} && mv -f {target}.tar.gz.tmp {target}.tar.gz"
      shell   = true                        # enable &&, pipes, redirects (default: false)
      wait    = true                        # block until done (default)
      timeout = 120                         # seconds; omit = no timeout

    [post_sync]
      [post_sync.commands.notify]
      run  = "terminal-notifier -message '{watch} synced'"
      wait = false                          # fire-and-forget

Supported events:  pre_scout  pre_sync  post_sync  on_error

Per-project config (.driftwatch.toml)
--------------------------------------
Any watch's source directory can contain a `.driftwatch.toml` that holds
project-specific settings.  Hook commands reference it via `project_config`
and `targets_key`.  The file is designed to grow — sections beyond `compress`
can be added freely and are ignored by rules that don't reference them.

    # ~/Development/MyProject/.driftwatch.toml
    [compress]
    targets = ["results", "data/outputs"]

Template variables available in `run` and `project_config`:
  {target}       resolved target path (one per glob match)
  {target_name}  basename of {target}
  {watch}        watch name
  {source}       watch source path
  {destination}  watch destination remote
  {event}        lifecycle event name
  {run_id}       run ID (as string)

Unknown variables are left as-is (e.g. {my_custom_var} → {my_custom_var}).

Legacy behaviour
----------------
Simple hooks defined in [watches.<name>.hooks] inside driftwatch.toml are
still executed first, unchanged.  hooks.toml rules are additive.
"""

from __future__ import annotations

import glob
import logging
import os
import shlex
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Watch, get_nested, load_project_config

log = logging.getLogger(__name__)

VALID_EVENTS = frozenset({"pre_scout", "pre_sync", "post_sync", "on_error"})


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class HookCommand:
    name: str
    run: str
    watches: list[str] = field(default_factory=list)    # empty = all watches
    targets: list[str] = field(default_factory=list)    # inline glob patterns
    project_config: str | None = None                   # path template to per-project .driftwatch.toml
    targets_key: str = "compress.targets"               # dotted TOML key to read from project_config
    wait: bool = True
    timeout: int | None = None
    shell: bool = False                                  # run via shell=True (enables &&, pipes, etc.)


@dataclass
class HookEvent:
    parallel: bool = False
    commands: list[HookCommand] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load(path: Path) -> dict[str, HookEvent]:
    """Parse hooks.toml. Returns an empty dict if the file does not exist."""
    if not path.exists():
        return {}
    with path.open("rb") as f:
        raw = tomllib.load(f)

    result: dict[str, HookEvent] = {}
    for event_name, event_data in raw.items():
        if event_name not in VALID_EVENTS:
            log.warning("hooks.toml: unknown event %r — skipping", event_name)
            continue
        if not isinstance(event_data, dict):
            continue
        parallel = bool(event_data.get("parallel", False))
        commands_data = event_data.get("commands", {})
        commands: list[HookCommand] = []
        for cmd_name, cmd_data in commands_data.items():
            if not isinstance(cmd_data, dict) or "run" not in cmd_data:
                log.warning("hooks.toml: command %r missing 'run' key — skipping", cmd_name)
                continue
            commands.append(HookCommand(
                name=cmd_name,
                run=cmd_data["run"],
                watches=list(cmd_data.get("watches", [])),
                targets=list(cmd_data.get("targets", [])),
                project_config=cmd_data.get("project_config") or None,
                targets_key=cmd_data.get("targets_key", "compress.targets"),
                wait=bool(cmd_data.get("wait", True)),
                timeout=cmd_data.get("timeout"),
                shell=bool(cmd_data.get("shell", False)),
            ))
        result[event_name] = HookEvent(parallel=parallel, commands=commands)
    return result


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def run_event(
    hooks: dict[str, HookEvent],
    watch: Watch,
    event: str,
    run_id: int,
) -> None:
    """Run all hook commands matching *event* and *watch*."""
    hook_event = hooks.get(event)
    if hook_event is None:
        return

    matching = [
        cmd for cmd in hook_event.commands
        if not cmd.watches or watch.name in cmd.watches
    ]
    if not matching:
        return

    if hook_event.parallel:
        _run_parallel(matching, watch, event, run_id)
    else:
        for cmd in matching:
            _run_command(cmd, watch, event, run_id)


def _run_parallel(
    commands: list[HookCommand],
    watch: Watch,
    event: str,
    run_id: int,
) -> None:
    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        futures = {
            pool.submit(_run_command, cmd, watch, event, run_id): cmd.name
            for cmd in commands
        }
        for future in as_completed(futures):
            name = futures[future]
            exc = future.exception()
            if exc:
                log.error("hook command %r raised: %s", name, exc)


def _run_command(
    cmd: HookCommand,
    watch: Watch,
    event: str,
    run_id: int,
) -> None:
    base_vars = {
        "watch": watch.name,
        "source": str(watch.source),
        "destination": watch.destination,
        "event": event,
        "run_id": str(run_id),
        "target": "",
        "target_name": "",
    }

    all_target_patterns = list(cmd.targets)
    if cmd.project_config:
        rendered_cfg_path = _render(cmd.project_config, base_vars)
        all_target_patterns.extend(
            _load_project_targets(rendered_cfg_path, cmd.targets_key)
        )

    targets = _resolve_targets(all_target_patterns, watch)

    if not targets:
        # No targets — run once without {target} substitution.
        _exec(cmd, _render(cmd.run, base_vars), watch, event)
        return

    for target in targets:
        vars_ = {
            **base_vars,
            "target": target,
            "target_name": Path(target).name,
        }
        _exec(cmd, _render(cmd.run, vars_), watch, event)


def _exec(cmd: HookCommand, rendered: str, watch: Watch, event: str) -> None:
    log.info("hook [%s] %r: %s", event, cmd.name, rendered)
    env = _make_env(watch, event)

    if cmd.shell:
        # Run via the shell so &&, pipes, and redirects work.
        args: str | list[str] = rendered
    else:
        try:
            args = shlex.split(rendered)
        except ValueError as exc:
            log.error("hook [%s] %r: cannot parse command: %s", event, cmd.name, exc)
            return

    try:
        if cmd.wait:
            result = subprocess.run(
                args,
                shell=cmd.shell,
                env=env,
                timeout=cmd.timeout,
                check=False,
            )
            if result.returncode != 0:
                log.warning(
                    "hook [%s] %r exited %d", event, cmd.name, result.returncode
                )
        else:
            subprocess.Popen(args, shell=cmd.shell, env=env)
    except subprocess.TimeoutExpired:
        log.error("hook [%s] %r timed out after %ds", event, cmd.name, cmd.timeout)
    except FileNotFoundError:
        log.error("hook [%s] %r: command not found: %s", event, cmd.name, rendered if cmd.shell else args[0])  # type: ignore[index]
    except Exception:
        log.exception("hook [%s] %r failed", event, cmd.name)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_project_targets(config_path: str, dotted_key: str) -> list[str]:
    """Read a list of target paths from *dotted_key* inside a per-project TOML file.

    The dotted key is walked segment by segment (e.g. "compress.targets" →
    data["compress"]["targets"]).  Returns an empty list if the file is missing,
    the key doesn't exist, or the value isn't a list.
    """
    p = Path(os.path.expanduser(config_path))
    data = load_project_config(p.parent) if p.name == ".driftwatch.toml" else _read_toml(p)
    if not data:
        log.debug("project config %s not found or empty; skipping project targets", p)
        return []

    value = get_nested(data, dotted_key)
    if value is None:
        log.debug("project config %s: key %r not present", p, dotted_key)
        return []
    if not isinstance(value, list):
        log.warning(
            "project config %s: key %r is %s, expected list", p, dotted_key, type(value).__name__
        )
        return []
    return [str(t) for t in value if t]


def _read_toml(path: Path) -> dict:
    """Read an arbitrary TOML file; returns {} on any error."""
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except Exception as exc:
        log.warning("failed to read %s: %s", path, exc)
        return {}


def _resolve_targets(patterns: list[str], watch: Watch) -> list[str]:
    """Expand glob patterns. Relative paths are anchored to watch.source."""
    resolved: list[str] = []
    for pat in patterns:
        expanded = os.path.expanduser(pat)
        if not os.path.isabs(expanded):
            expanded = str(watch.source / expanded)
        matches = sorted(glob.glob(expanded, recursive=True))
        if matches:
            resolved.extend(matches)
        else:
            # Pattern produced no matches — include the literal path.
            # The command will handle the missing-file error itself.
            log.debug("hook target pattern %r matched nothing; passing as-is", pat)
            resolved.append(expanded)
    return resolved


class _SafeFormatMap(dict):
    """Leave unknown {placeholders} untouched rather than raising KeyError."""
    def __missing__(self, key: str) -> str:
        return f"{{{key}}}"


def _render(template: str, vars_: dict) -> str:
    return template.format_map(_SafeFormatMap(vars_))


def _make_env(watch: Watch, event: str) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", ""),
        "USER": os.environ.get("USER", ""),
        "LANG": os.environ.get("LANG", ""),
        "DRIFTWATCH_EVENT": event,
        "DRIFTWATCH_WATCH": watch.name,
        "DRIFTWATCH_SOURCE": str(watch.source),
        "DRIFTWATCH_DESTINATION": watch.destination,
    }
