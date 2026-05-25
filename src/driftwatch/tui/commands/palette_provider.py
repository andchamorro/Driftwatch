"""Textual CommandPalette provider — exposes REGISTRY commands as fuzzy-search hits."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from rich.text import Text
from textual.command import Hit, Hits, Provider

from .registry import REGISTRY
import driftwatch.tui.commands.builtins  # noqa: F401 — populate REGISTRY

if TYPE_CHECKING:
    pass


class DriftwatchCommandProvider(Provider):
    """Populate ctrl+p palette with all registered :commands."""

    async def search(self, query: str) -> Hits:
        q = query.strip().lower()
        matcher = self.matcher(query)

        for cmd in REGISTRY.all():
            if cmd.run is None:
                continue

            usage = cmd.usage()
            score = matcher.match(usage)

            # When no query, show every command with equal score.
            if not q:
                score = 1.0

            if score <= 0:
                continue

            display = Text.from_markup(f"[bold]:{usage}[/bold]")
            if q:
                # Highlight matched characters (Textual handles this internally
                # when match_display is a plain str; supply Rich Text for styling)
                display = matcher.highlight(f":{usage}")

            yield Hit(
                score=score,
                match_display=display,
                command=partial(self._run_command, usage),
                text=f":{usage}",
                help=cmd.summary,
            )

    async def _run_command(self, usage: str) -> None:
        """Execute the chosen command through the app's existing sentinel pipeline."""
        app = self.app
        # Usage may include arg placeholders like "watch run <name>" — strip them.
        name_tokens = [t for t in usage.split() if not t.startswith("<")]
        line = " ".join(name_tokens)
        from ..state import AppState
        state: AppState = app._state  # type: ignore[attr-defined]
        result = await REGISTRY.parse_and_run(line, state)
        if not result.ok:
            app.notify(result.message, severity="warning", timeout=3)
        else:
            await app._handle_command_sentinel(result.message)  # type: ignore[attr-defined]
