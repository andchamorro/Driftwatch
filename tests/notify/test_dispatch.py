"""Tests for the pluggable notifier dispatch."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from driftwatch.engine.notify import get_notifier
from driftwatch.engine.notify.log import LogNotifier
from driftwatch.engine.notify.null import NullNotifier


def _cfg(backend: str):
    cfg = MagicMock()
    cfg.globals.notifications.backend = backend
    return cfg


def test_null_notifier_selected():
    n = get_notifier(_cfg("null"))
    assert isinstance(n, NullNotifier)


def test_log_notifier_selected():
    n = get_notifier(_cfg("log"))
    assert isinstance(n, LogNotifier)


def test_null_notifier_send_is_noop():
    n = NullNotifier()
    n.send("title", "body")  # must not raise


def test_log_notifier_send_logs(caplog):
    import logging
    n = LogNotifier()
    with caplog.at_level(logging.INFO):
        n.send("Driftwatch", "photos ready")
    assert "photos ready" in caplog.text


def test_desktop_notifier_selected():
    from driftwatch.engine.notify.desktop import DesktopNotifier
    n = get_notifier(_cfg("desktop"))
    assert isinstance(n, DesktopNotifier)


def test_desktop_notifier_swallows_exceptions():
    from driftwatch.engine.notify.desktop import DesktopNotifier

    n = DesktopNotifier.__new__(DesktopNotifier)
    n._impl = MagicMock(side_effect=RuntimeError("tool missing"))
    n.send("t", "b")  # must not raise
