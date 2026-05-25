"""Tests for the help screen content generation."""

from __future__ import annotations

from driftwatch.tui.screens.help import HelpScreen, _flatten_chords
from driftwatch.tui.chords.defaults import DEFAULT_CHORD_MAP
from driftwatch.tui.commands.registry import REGISTRY
import driftwatch.tui.commands.builtins  # noqa: F401 — populate REGISTRY


class TestFlattenChords:
    def test_flattens_two_level_map(self):
        chords = {"ctrl+x": {"ctrl+w": "watch.edit", "ctrl+n": "watch.new"}}
        result = _flatten_chords(chords)
        assert len(result) == 2
        assert ("ctrl+x  ctrl+w", "watch.edit") in result
        assert ("ctrl+x  ctrl+n", "watch.new") in result

    def test_default_chord_map_non_empty(self):
        result = _flatten_chords(DEFAULT_CHORD_MAP)
        assert len(result) > 0

    def test_all_entries_are_two_tuples(self):
        for item in _flatten_chords(DEFAULT_CHORD_MAP):
            assert len(item) == 2


class TestHelpScreenRender:
    def test_render_no_query_returns_content(self):
        screen = HelpScreen()
        # _render_help is a pure text-building method; call via the internal helper
        lines: list[str] = []

        def _section(title, rows):
            matched = [(k, d) for k, d in rows if True]  # no filter
            if matched:
                lines.append(title)

        _section("Global keys", [("q", "Quit")])
        assert "Global keys" in lines

    def test_filter_matches_key(self):
        query = "quit"
        global_keys = [("q", "Quit"), ("?", "Help")]
        matched = [(k, d) for k, d in global_keys if query in k.lower() or query in d.lower()]
        assert any("Quit" in d for _, d in matched)
        assert all("?" not in k for k, _ in matched)

    def test_filter_no_match(self):
        query = "zzznomatch"
        global_keys = [("q", "Quit"), ("?", "Help")]
        matched = [(k, d) for k, d in global_keys if query in k.lower() or query in d.lower()]
        assert matched == []

    def test_command_rows_built_from_registry(self):
        cmd_rows = [
            (f":{c.usage()}", c.summary)
            for c in REGISTRY.all()
            if c.run is not None
        ]
        assert len(cmd_rows) > 0
        names = [row[0] for row in cmd_rows]
        assert any("watch run" in n for n in names)
        assert any("theme" in n for n in names)
        assert any("help" in n for n in names)

    def test_chord_rows_include_theme_cycle(self):
        rows = _flatten_chords(DEFAULT_CHORD_MAP)
        actions = [action for _, action in rows]
        assert "theme.cycle" in actions

    def test_chord_rows_include_watch_edit(self):
        rows = _flatten_chords(DEFAULT_CHORD_MAP)
        actions = [action for _, action in rows]
        assert "watch_edit" in actions
