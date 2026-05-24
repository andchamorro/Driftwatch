"""Pluggable notifier system.

Usage:
    notifier = get_notifier(config)
    notifier.send("Driftwatch", "photos ready to sync")

Adding a new backend: drop a module in this package that exposes a class with
    send(title, body, *, urgency="normal") -> None
Then register it in get_notifier().  Credentials for remote backends (ntfy,
Slack, etc.) go through `drift secrets`, never into the TOML config.
"""

from __future__ import annotations

import logging

from ...config import Config

_log = logging.getLogger(__name__)


def get_notifier(config: Config):
    """Instantiate the notifier configured in [global].notifications."""
    backend = config.globals.notifications.backend
    if backend == "null":
        from .null import NullNotifier
        return NullNotifier()
    if backend == "log":
        from .log import LogNotifier
        return LogNotifier()
    # "desktop" — default
    from .desktop import DesktopNotifier
    return DesktopNotifier()
