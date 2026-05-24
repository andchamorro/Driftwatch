"""Tests for DeviceMonitor debounce and idle-guard logic."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from driftwatch.config import TriggerConfig
from driftwatch.engine.monitor import DeviceMonitor
from driftwatch.engine.monitor.base import DeviceEvent
from driftwatch.engine.monitor.null import NullMonitorBackend


def _make_config(watch_name: str, debounce: float = 0.0, require_idle: bool = False, notify: bool = True):
    """Build a minimal Config-like object."""
    triggers = TriggerConfig(
        on_device_connect=True,
        on_network=False,
        debounce_seconds=debounce,
        require_idle=require_idle,
        notify=notify,
    )
    watch = MagicMock()
    watch.name = watch_name
    watch.triggers = triggers

    cfg = MagicMock()
    cfg.watches = {watch_name: watch}
    return cfg


def _make_event(watch_name: str, kind: str = "device") -> DeviceEvent:
    return DeviceEvent(watch_name=watch_name, trigger_kind=kind, detail="test")


def test_event_reaches_callback():
    cfg = _make_config("photos")
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)
    monitor._on_raw_event(_make_event("photos"))
    assert len(received) == 1
    assert received[0].watch_name == "photos"


def test_debounce_suppresses_rapid_events():
    cfg = _make_config("photos", debounce=5.0)
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)

    monitor._on_raw_event(_make_event("photos"))
    monitor._on_raw_event(_make_event("photos"))  # too soon
    monitor._on_raw_event(_make_event("photos"))  # too soon

    assert len(received) == 1


def test_debounce_allows_after_window():
    cfg = _make_config("photos", debounce=0.05)
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)

    monitor._on_raw_event(_make_event("photos"))
    time.sleep(0.1)
    monitor._on_raw_event(_make_event("photos"))

    assert len(received) == 2


def test_idle_guard_drops_when_running():
    cfg = _make_config("photos", require_idle=True)
    monitor = DeviceMonitor(cfg, is_running=lambda _: True, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)
    monitor._on_raw_event(_make_event("photos"))
    assert received == []


def test_idle_guard_passes_when_not_running():
    cfg = _make_config("photos", require_idle=True)
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)
    monitor._on_raw_event(_make_event("photos"))
    assert len(received) == 1


def test_unknown_watch_dropped():
    cfg = _make_config("photos")
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=NullMonitorBackend())
    received = []
    monitor.start(received.append)
    monitor._on_raw_event(_make_event("other_watch"))
    assert received == []


def test_stop_delegates_to_backend():
    backend = MagicMock()
    cfg = _make_config("photos")
    monitor = DeviceMonitor(cfg, is_running=lambda _: False, backend=backend)
    monitor.start(lambda e: None)
    monitor.stop()
    backend.stop.assert_called_once()
