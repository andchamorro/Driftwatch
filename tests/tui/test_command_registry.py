"""Tests for the command registry, parser, and built-in commands."""

from __future__ import annotations

import pytest

from driftwatch.tui.commands.parser import tokenize
from driftwatch.tui.commands.registry import CommandRegistry
from driftwatch.tui.commands.base import Command, CommandArg, CommandResult
from driftwatch.tui.state import AppState


# ------------------------------------------------------------------
# Parser
# ------------------------------------------------------------------

class TestTokenize:
    def test_empty_returns_empty(self):
        assert tokenize("") == []

    def test_strips_leading_colon(self):
        assert tokenize(":quit") == ["quit"]

    def test_plain_command(self):
        assert tokenize("quit") == ["quit"]

    def test_command_with_args(self):
        assert tokenize(":watch run cardea") == ["watch", "run", "cardea"]

    def test_quoted_arg(self):
        assert tokenize(':exclude add "my pattern"') == ["exclude", "add", "my pattern"]

    def test_whitespace_only_returns_empty(self):
        assert tokenize("   ") == []

    def test_unterminated_quote_does_not_raise(self):
        result = tokenize(':exclude add "unterminated')
        assert result[0] == "exclude"


# ------------------------------------------------------------------
# Registry
# ------------------------------------------------------------------

def _make_state():
    return AppState(base_url="http://localhost:7733", headers={})


def _make_registry() -> CommandRegistry:
    reg = CommandRegistry()

    async def _echo(state, args):
        return CommandResult(ok=True, message="echo:" + " ".join(args))

    async def _fail(state, args):
        return CommandResult(ok=False, message="nope")

    reg.register(Command(
        name="echo",
        summary="Echo args back",
        args=[CommandArg("text", required=False)],
        run=_echo,
    ))
    reg.register(Command(
        name="fail",
        summary="Always fails",
        run=_fail,
    ))
    reg.register(Command(
        name="norun",
        summary="No run function",
        run=None,
    ))
    return reg


class TestRegistry:
    def test_register_and_get(self):
        reg = _make_registry()
        assert reg.get("echo") is not None
        assert reg.get("missing") is None

    def test_all_sorted(self):
        reg = _make_registry()
        names = [c.name for c in reg.all()]
        assert names == sorted(names)

    @pytest.mark.asyncio
    async def test_parse_and_run_success(self):
        reg = _make_registry()
        state = _make_state()
        result = await reg.parse_and_run(":echo hello world", state)
        assert result.ok
        assert "hello" in result.message

    @pytest.mark.asyncio
    async def test_parse_and_run_failure(self):
        reg = _make_registry()
        state = _make_state()
        result = await reg.parse_and_run("fail", state)
        assert not result.ok

    @pytest.mark.asyncio
    async def test_unknown_command_returns_error(self):
        reg = _make_registry()
        state = _make_state()
        result = await reg.parse_and_run(":missing", state)
        assert not result.ok
        assert "unknown command" in result.message

    @pytest.mark.asyncio
    async def test_no_run_function_returns_error(self):
        reg = _make_registry()
        state = _make_state()
        result = await reg.parse_and_run("norun", state)
        assert not result.ok

    @pytest.mark.asyncio
    async def test_blank_line_returns_ok(self):
        reg = _make_registry()
        state = _make_state()
        result = await reg.parse_and_run("", state)
        assert result.ok

    def test_complete_command_names(self):
        reg = _make_registry()
        state = _make_state()
        matches = reg.complete("ec", state)
        assert "echo" in matches

    def test_complete_returns_all_on_empty(self):
        reg = _make_registry()
        state = _make_state()
        matches = reg.complete("", state)
        assert "echo" in matches
        assert "fail" in matches


# ------------------------------------------------------------------
# Built-in commands (smoke tests via global REGISTRY)
# ------------------------------------------------------------------

class TestBuiltins:
    def test_all_builtins_registered(self):
        from driftwatch.tui.commands import REGISTRY
        names = {c.name for c in REGISTRY.all()}
        for expected in ("quit", "q", "reload", "theme", "help",
                         "watch new", "watch run", "watch edit",
                         "run approve", "run skip", "run delete",
                         "exclude add", "exclude remove",
                         "secret set", "service"):
            assert expected in names, f"missing built-in: {expected}"

    @pytest.mark.asyncio
    async def test_quit_returns_sentinel(self):
        from driftwatch.tui.commands import REGISTRY
        state = _make_state()
        result = await REGISTRY.parse_and_run("quit", state)
        assert result.ok
        assert result.message == "__quit__"

    @pytest.mark.asyncio
    async def test_reload_returns_sentinel(self):
        from driftwatch.tui.commands import REGISTRY
        state = _make_state()
        result = await REGISTRY.parse_and_run(":reload", state)
        assert result.ok
        assert result.message == "__reload__"

    @pytest.mark.asyncio
    async def test_theme_command(self):
        from driftwatch.tui.commands import REGISTRY
        state = _make_state()
        result = await REGISTRY.parse_and_run(":theme monokai", state)
        assert result.ok
        assert "__theme__monokai" in result.message

    @pytest.mark.asyncio
    async def test_watch_run_command(self):
        from driftwatch.tui.commands import REGISTRY
        state = _make_state()
        result = await REGISTRY.parse_and_run(":watch run cardea", state)
        assert result.ok
        assert "cardea" in result.message
