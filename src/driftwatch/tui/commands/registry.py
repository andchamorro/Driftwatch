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
        trailing_space = line.endswith(" ")

        # No tokens → complete all command names
        if not tokens:
            return list(self._commands)

        # Find the longest matching command name prefix (same as parse_and_run)
        cmd = None
        name_len = 0
        for length in range(min(3, len(tokens)), 0, -1):
            candidate_name = " ".join(tokens[:length])
            candidate = self._commands.get(candidate_name)
            if candidate is not None:
                cmd = candidate
                name_len = length
                break

        # Still typing the command name itself → complete command names
        if cmd is None or (not trailing_space and name_len == len(tokens)):
            prefix = " ".join(tokens)
            return [n for n in self._commands if n.startswith(prefix)]

        # Past the command name — completing an argument
        arg_tokens = tokens[name_len:]
        partial = "" if trailing_space else (arg_tokens[-1] if arg_tokens else "")
        arg_index = (len(arg_tokens) - (0 if trailing_space else 1))

        # Custom completer takes priority
        if cmd.complete is not None:
            return [c for c in cmd.complete(state, partial) if c.startswith(partial)]

        # Choices-based completion
        if 0 <= arg_index < len(cmd.args):
            choices = cmd.args[arg_index].choices or []
            return [c for c in choices if c.startswith(partial)]

        return []


# Global singleton — modules register commands at import time
REGISTRY = CommandRegistry()
