"""Default Emacs-style chord bindings.

Keys use Textual's key name format: ctrl+x, ctrl+c, ctrl+g, meta+x, etc.
Values are action name strings matched by the App's action dispatcher.
"""

from __future__ import annotations

DEFAULT_CHORD_MAP: dict = {
    "ctrl+x": {
        "ctrl+w": "watch_edit",       # → DashboardScreen.action_watch_edit
        "ctrl+n": "watch_new",        # → DashboardScreen.action_watch_new
        "ctrl+d": "watch_delete",     # → DashboardScreen.action_watch_delete
        "ctrl+p": "project_excludes", # → DashboardScreen.action_project_excludes
        "ctrl+s": "save",             # → SettingsScreen/WatchEditScreen.action_save
        "ctrl+c": "app.quit",         # → App._APP_ACTIONS direct
        "ctrl+r": "refresh",          # → DashboardScreen.action_refresh
    },
    "ctrl+c": {
        "ctrl+r": "trigger_run",  # → DashboardScreen.action_trigger_run
        "ctrl+a": "approve",      # → DashboardScreen.action_approve
        "ctrl+k": "skip_run",     # → DashboardScreen.action_skip_run
        "ctrl+d": "delete_run",   # → DashboardScreen.action_delete_run
        "ctrl+t": "theme.cycle",  # → App._APP_ACTIONS direct
        "ctrl+l": "events_focus", # → DashboardScreen.action_events_focus
    },
}
