"""Theme management for the TUI.

Reads [tui] from config, applies the built-in Textual theme and accent,
and saves theme changes back to driftwatch.toml via tomlkit.
"""

from __future__ import annotations

from pathlib import Path

from ..config import VALID_THEMES, TuiConfig
from .config_io import load_main, save_main

BUILTIN_THEMES = sorted(VALID_THEMES)


def apply(app, tui_cfg: TuiConfig) -> None:
    """Apply *tui_cfg* to the running *app*.

    Sets the Textual theme name; accent is wired via TCSS variable override.
    Call once on mount, and again whenever the user changes the theme.
    """
    theme = tui_cfg.theme if tui_cfg.theme in VALID_THEMES else "textual-dark"
    app.theme = theme


def save_tui(tui_cfg: TuiConfig) -> None:
    """Persist *tui_cfg* to the [tui] section of driftwatch.toml."""
    import tomlkit
    doc = load_main()
    if "global" not in doc:
        doc.add("global", tomlkit.table())
    g = doc["global"]
    if "tui" not in g:
        g.add("tui", tomlkit.table())
    t = g["tui"]
    t["theme"] = tui_cfg.theme
    t["accent"] = tui_cfg.accent
    save_main(doc)


def cycle_theme(current: str) -> str:
    """Return the next theme in the rotation after *current*."""
    themes = BUILTIN_THEMES
    try:
        idx = themes.index(current)
        return themes[(idx + 1) % len(themes)]
    except ValueError:
        return themes[0]
