"""Central registry of all TUI commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import Command, CommandResult
from .parser import tokenize

if TYPE_CHECKING:
    from ..state import AppState


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def register(self, cmd: Command) -> None:
        self._commands[cmd.name] = cmd

    def get(self, name: str) -> Command | None:
        return self._commands.get(name)

    def all(self) -> list[Command]:
        return sorted(self._commands.values(), key=lambda c: c.name)

    # ------------------------------------------------------------------
    # Parsing & execution
    # ------------------------------------------------------------------

    async def parse_and_run(self, line: str, state: "AppState") -> CommandResult:
        tokens = tokenize(line)
        if not tokens:
            return CommandResult(ok=True)

        # Try longest multi-word command name first (e.g. "watch run" before "watch")
        cmd = None
        name_len = 0
        for length in range(min(3, len(tokens)), 0, -1):
            candidate_name = " ".join(tokens[:length])
            candidate = self._commands.get(candidate_name)
            if candidate is not None and candidate.run is not None:
                cmd = candidate
                name_len = length
                break

        if cmd is None:
            # Fall back to first-token lookup (dispatcher commands with run=None)
            first = tokens[0]
            dispatcher = self._commands.get(first)
            if dispatcher is None:
                return CommandResult(ok=False, message=f"unknown command: {first!r}  (type :help)")
            return CommandResult(ok=False, message=f"{first}: not implemented — try '{first} <sub-command>'")

        # Check required args
        provided = tokens[name_len:]
        required = [a for a in cmd.args if a.required]
        if len(provided) < len(required):
            return CommandResult(ok=False, message=f"usage: {cmd.usage()}")

        return await cmd.run(state, provided)

    # ------------------------------------------------------------------
    # Tab completion
    # ------------------------------------------------------------------

    def complete(self, line: str, state: "AppState") -> list[str]:
        """Return completion candidates for the current partial input."""
        tokens = tokenize(line)

        # No tokens or completing the first token → complete command names
        if not tokens or (len(tokens) == 1 and not line.rstrip().endswith(" ")):
            prefix = tokens[0] if tokens else ""
            return [n for n in self._commands if n.startswith(prefix)]

        # Command found — delegate to command's custom completer or choices
        cmd = self._commands.get(tokens[0])
        if cmd is None:
            return []

        arg_index = len(tokens) - 2  # index into cmd.args for the last token
        partial = tokens[-1] if not line.rstrip().endswith(" ") else ""

        # Custom completer takes priority
        if cmd.complete is not None and arg_index >= len(cmd.args) - 1:
            return [c for c in cmd.complete(state, partial) if c.startswith(partial)]

        # Choices-based completion
        if arg_index < len(cmd.args):
            choices = cmd.args[arg_index].choices or []
            return [c for c in choices if c.startswith(partial)]

        return []


# Global singleton — modules register commands at import time
REGISTRY = CommandRegistry()
