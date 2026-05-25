"""Built-in TUI commands registered into REGISTRY.

Import this module to populate the registry.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import Command, CommandArg, CommandResult
from .registry import REGISTRY

if TYPE_CHECKING:
    from ..state import AppState

# Textual built-in themes available in the picker
BUILTIN_THEMES = [
    "textual-dark", "textual-light", "monokai", "dracula",
    "nord", "gruvbox", "solarized-light", "tokyo-night",
]


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _watch_names(state: "AppState") -> list[str]:
    return list(state.config.watches) if state.config else []


def _run_ids(state: "AppState") -> list[str]:
    return [str(r) for r in state.known_runs]


# ------------------------------------------------------------------
# Command implementations
# ------------------------------------------------------------------

async def _quit(state: "AppState", args: list[str]) -> CommandResult:
    from textual.app import App
    # Signal the app to quit via a deferred callback — state carries no App ref,
    # so commands post a special sentinel result that the CommandBar handles.
    return CommandResult(ok=True, message="__quit__")


async def _reload(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message="__reload__")


async def _goto(state: "AppState", args: list[str]) -> CommandResult:
    dest = args[0] if args else ""
    return CommandResult(ok=True, message=f"__goto__{dest}")


async def _watch_run(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__watch_run__{args[0] if args else ''}")


async def _watch_new(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message="__watch_new__")


async def _watch_edit(state: "AppState", args: list[str]) -> CommandResult:
    name = args[0] if args else ""
    return CommandResult(ok=True, message=f"__watch_edit__{name}")


async def _watch_delete(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__watch_delete__{args[0] if args else ''}")


async def _run_approve(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__run_approve__{args[0] if args else ''}")


async def _run_skip(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__run_skip__{args[0] if args else ''}")


async def _run_delete(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__run_delete__{args[0] if args else ''}")


async def _run_open(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__run_open__{args[0] if args else ''}")


async def _exclude_add(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__exclude_add__{args[0] if args else ''}")


async def _exclude_remove(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__exclude_remove__{args[0] if args else ''}")


async def _exclude_edit(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message="__exclude_edit__")


async def _theme(state: "AppState", args: list[str]) -> CommandResult:
    name = args[0] if args else ""
    return CommandResult(ok=True, message=f"__theme__{name}")


async def _accent(state: "AppState", args: list[str]) -> CommandResult:
    color = args[0] if args else ""
    return CommandResult(ok=True, message=f"__accent__{color}")


async def _secret_set(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__secret_set__{args[0] if args else ''}")


async def _secret_clear(state: "AppState", args: list[str]) -> CommandResult:
    return CommandResult(ok=True, message=f"__secret_clear__{args[0] if args else ''}")


async def _service(state: "AppState", args: list[str]) -> CommandResult:
    sub = args[0] if args else ""
    return CommandResult(ok=True, message=f"__service__{sub}")


async def _set_key(state: "AppState", args: list[str]) -> CommandResult:
    if len(args) < 2:
        return CommandResult(ok=False, message="usage: set <key> <value>")
    return CommandResult(ok=True, message=f"__set__{args[0]}={args[1]}")


async def _help(state: "AppState", args: list[str]) -> CommandResult:
    topic = args[0] if args else ""
    return CommandResult(ok=True, message=f"__help__{topic}")


# ------------------------------------------------------------------
# Registration
# ------------------------------------------------------------------

_SERVICE_SUBS = ["install", "uninstall", "enable", "disable", "start", "stop", "restart", "status"]

REGISTRY.register(Command(
    name="quit", summary="Exit the TUI",
    args=[],
    run=_quit,
))
REGISTRY.register(Command(
    name="q", summary="Exit the TUI (short alias)",
    args=[],
    run=_quit,
))
REGISTRY.register(Command(
    name="reload", summary="Re-fetch watches and runs from the daemon",
    args=[],
    run=_reload,
))
REGISTRY.register(Command(
    name="goto", summary="Navigate to a screen",
    args=[CommandArg("screen", choices=["dashboard", "settings", "triggers", "service"])],
    run=_goto,
))
REGISTRY.register(Command(
    name="theme", summary="Apply a built-in Textual theme",
    args=[CommandArg("name", choices=BUILTIN_THEMES)],
    run=_theme,
))
REGISTRY.register(Command(
    name="accent", summary="Set accent color (named color or #hex)",
    args=[CommandArg("color")],
    run=_accent,
))
REGISTRY.register(Command(
    name="watch", summary="Watch sub-commands: new / edit / delete / run / list",
    args=[CommandArg("sub-command", choices=["new", "edit", "delete", "run", "list"])],
    run=None,  # dispatcher only; real commands below
))
REGISTRY.register(Command(
    name="watch new", summary="Open the watch editor with an empty form",
    run=_watch_new,
))
REGISTRY.register(Command(
    name="watch edit", summary="Edit a watch",
    args=[CommandArg("name", required=False)],
    run=_watch_edit,
    complete=lambda state, prefix: [n for n in _watch_names(state) if n.startswith(prefix)],
))
REGISTRY.register(Command(
    name="watch delete", summary="Delete a watch (with confirmation)",
    args=[CommandArg("name")],
    run=_watch_delete,
    complete=lambda state, prefix: [n for n in _watch_names(state) if n.startswith(prefix)],
))
REGISTRY.register(Command(
    name="watch run", summary="Trigger a run for a watch",
    args=[CommandArg("name")],
    run=_watch_run,
    complete=lambda state, prefix: [n for n in _watch_names(state) if n.startswith(prefix)],
))
REGISTRY.register(Command(
    name="run approve", summary="Approve a run awaiting approval",
    args=[CommandArg("id")],
    run=_run_approve,
    complete=lambda state, prefix: [i for i in _run_ids(state) if i.startswith(prefix)],
))
REGISTRY.register(Command(
    name="run skip", summary="Skip a run awaiting approval",
    args=[CommandArg("id")],
    run=_run_skip,
    complete=lambda state, prefix: [i for i in _run_ids(state) if i.startswith(prefix)],
))
REGISTRY.register(Command(
    name="run delete", summary="Delete a run",
    args=[CommandArg("id")],
    run=_run_delete,
    complete=lambda state, prefix: [i for i in _run_ids(state) if i.startswith(prefix)],
))
REGISTRY.register(Command(
    name="run open", summary="Open the run detail screen",
    args=[CommandArg("id")],
    run=_run_open,
    complete=lambda state, prefix: [i for i in _run_ids(state) if i.startswith(prefix)],
))
REGISTRY.register(Command(
    name="exclude add", summary="Add a pattern to project excludes for the selected watch",
    args=[CommandArg("pattern")],
    run=_exclude_add,
))
REGISTRY.register(Command(
    name="exclude remove", summary="Remove a pattern from project excludes",
    args=[CommandArg("pattern")],
    run=_exclude_remove,
))
REGISTRY.register(Command(
    name="exclude edit", summary="Open the project-excludes editor",
    run=_exclude_edit,
))
REGISTRY.register(Command(
    name="secret set", summary="Store a secret in the OS keyring",
    args=[CommandArg("key", choices=["api_token"])],
    run=_secret_set,
))
REGISTRY.register(Command(
    name="secret clear", summary="Remove a secret from the OS keyring",
    args=[CommandArg("key", choices=["api_token"])],
    run=_secret_clear,
))
REGISTRY.register(Command(
    name="service", summary="Control the daemon service",
    args=[CommandArg("action", choices=_SERVICE_SUBS)],
    run=_service,
))
REGISTRY.register(Command(
    name="set", summary="Set a [tui.*] config value",
    args=[CommandArg("key"), CommandArg("value")],
    run=_set_key,
))
REGISTRY.register(Command(
    name="help", summary="Open help, optionally at a topic",
    args=[CommandArg("topic", required=False)],
    run=_help,
))
