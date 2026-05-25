"""Command primitives for the Driftwatch TUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Coroutine, Any

if TYPE_CHECKING:
    from ..state import AppState


@dataclass
class CommandArg:
    name: str
    required: bool = True
    choices: list[str] | None = None
    description: str = ""


@dataclass
class CommandResult:
    ok: bool
    message: str = ""


# Type alias for a command coroutine
CommandFn = Callable[["AppState", list[str]], Coroutine[Any, Any, CommandResult]]


@dataclass
class Command:
    name: str
    summary: str
    args: list[CommandArg] = field(default_factory=list)
    run: CommandFn | None = None
    # Optional custom completer for the last argument
    complete: Callable[["AppState", str], list[str]] | None = None

    def usage(self) -> str:
        parts = [self.name]
        for arg in self.args:
            if arg.required:
                parts.append(f"<{arg.name}>")
            else:
                parts.append(f"[{arg.name}]")
        return " ".join(parts)
