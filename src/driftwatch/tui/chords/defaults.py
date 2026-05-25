"""Default Emacs-style chord bindings.

Keys use Textual's key name format: ctrl+x, ctrl+c, ctrl+g, meta+x, etc.
Values are action name strings matched by the App's action dispatcher.
"""

from __future__ import annotations

DEFAULT_CHORD_MAP: dict = {
    "ctrl+x": {
        "ctrl+w": "watch.edit",
        "ctrl+n": "watch.new",
        "ctrl+d": "watch.delete",
        "ctrl+p": "exclude.edit",
        "ctrl+s": "form.save",
        "ctrl+c": "app.quit",
        "ctrl+r": "config.reload",
    },
    "ctrl+c": {
        "ctrl+r": "watch.run",
        "ctrl+a": "run.approve",
        "ctrl+k": "run.skip",
        "ctrl+d": "run.delete",
        "ctrl+t": "theme.cycle",
        "ctrl+l": "events.focus",
    },
}
