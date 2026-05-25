"""Tests for the theme system."""

from __future__ import annotations

from driftwatch.config import Config, GlobalConfig, TuiConfig, VALID_THEMES
from driftwatch.tui.theme import cycle_theme, BUILTIN_THEMES


class TestTuiConfig:
    def test_defaults(self):
        t = TuiConfig()
        assert t.theme == "textual-dark"
        assert t.accent == "cyan"
        assert t.chord_timeout_ms == 1500

    def test_valid_themes_set(self):
        assert "textual-dark" in VALID_THEMES
        assert "monokai" in VALID_THEMES
        assert len(VALID_THEMES) == 8


class TestCycleTheme:
    def test_cycles_forward(self):
        themes = BUILTIN_THEMES
        first = themes[0]
        second = cycle_theme(first)
        assert second == themes[1]

    def test_wraps_around(self):
        last = BUILTIN_THEMES[-1]
        result = cycle_theme(last)
        assert result == BUILTIN_THEMES[0]

    def test_unknown_theme_returns_first(self):
        result = cycle_theme("bogus-theme")
        assert result == BUILTIN_THEMES[0]


class TestConfigLoadTui:
    def test_tui_defaults_when_no_section(self, tmp_path):
        p = tmp_path / "driftwatch.toml"
        p.write_text("[global]\nrclone = 'rclone'\n")
        cfg = Config.load(p)
        assert cfg.globals.tui.theme == "textual-dark"
        assert cfg.globals.tui.accent == "cyan"

    def test_tui_section_parsed(self, tmp_path):
        p = tmp_path / "driftwatch.toml"
        p.write_text(
            "[global]\nrclone = 'rclone'\n"
            "[global.tui]\ntheme = 'monokai'\naccent = '#FF6188'\n"
        )
        cfg = Config.load(p)
        assert cfg.globals.tui.theme == "monokai"
        assert cfg.globals.tui.accent == "#FF6188"

    def test_unknown_theme_falls_back_to_default(self, tmp_path):
        p = tmp_path / "driftwatch.toml"
        p.write_text("[global]\n[global.tui]\ntheme = 'no-such-theme'\n")
        cfg = Config.load(p)
        assert cfg.globals.tui.theme == "textual-dark"
