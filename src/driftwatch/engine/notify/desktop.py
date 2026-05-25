"""Desktop notifier — uses OS-native notification tools.

macOS: osascript display notification (built-in); terminal-notifier if installed.
Linux: notify-send (libnotify).

Failures are logged and swallowed — a missing notification tool must never
crash the daemon.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys

from .base import Urgency

_log = logging.getLogger(__name__)


class DesktopNotifier:
    def __init__(self) -> None:
        self._impl = _pick_impl()

    def send(self, title: str, body: str, *, urgency: Urgency = "normal") -> None:
        try:
            self._impl(title, body, urgency)
        except Exception:
            _log.debug("desktop notification failed", exc_info=True)


# ── Platform implementations ───────────────────────────────────────────────

def _pick_impl():
    if sys.platform == "darwin":
        if shutil.which("terminal-notifier"):
            return _macos_terminal_notifier
        return _macos_osascript
    # Linux / other POSIX
    if shutil.which("notify-send"):
        return _linux_notify_send
    _log.warning(
        "No desktop notification tool found (install libnotify-bin / terminal-notifier). "
        "Falling back to log notifier."
    )
    from .log import LogNotifier
    _fallback = LogNotifier()
    return _fallback.send


def _macos_osascript(title: str, body: str, urgency: Urgency) -> None:
    script = (
        f'display notification "{_esc(body)}" '
        f'with title "{_esc(title)}"'
    )
    subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def _macos_terminal_notifier(title: str, body: str, urgency: Urgency) -> None:
    subprocess.run(
        ["terminal-notifier", "-title", title, "-message", body],
        check=False,
        capture_output=True,
    )


_URGENCY_MAP = {"low": "low", "normal": "normal", "critical": "critical"}


def _linux_notify_send(title: str, body: str, urgency: Urgency) -> None:
    subprocess.run(
        ["notify-send", "-u", _URGENCY_MAP.get(urgency, "normal"), title, body],
        check=False,
        capture_output=True,
    )


def _esc(s: str) -> str:
    return s.replace('"', '\\"')
