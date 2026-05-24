"""Linux device & network monitor.

Device events: pyudev over NETLINK_KOBJECT_UEVENT (kernel udev events).
Network events: NetworkManager via D-Bus (dbus-next, asyncio).

Both run in a single daemon thread that owns a private asyncio event loop so
the main thread is never blocked.  The thread is started by MonitorBackend.start()
and torn down cleanly by MonitorBackend.stop().
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import TYPE_CHECKING

from ...config import Watch
from .base import DeviceEvent, EventCallback

if TYPE_CHECKING:
    pass

_log = logging.getLogger(__name__)

# D-Bus object paths / interfaces for NetworkManager
_NM_BUS_NAME = "org.freedesktop.NetworkManager"
_NM_PATH = "/org/freedesktop/NetworkManager"
_NM_IFACE = "org.freedesktop.NetworkManager"
_NM_PROPS_IFACE = "org.freedesktop.DBus.Properties"
_NM_STATE_CONNECTED_GLOBAL = 70


class LinuxMonitorBackend:
    def __init__(self) -> None:
        self._watches: dict[str, Watch] = {}
        self._callback: EventCallback | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None

    def apply(self, watches: dict[str, Watch]) -> None:
        self._watches = {
            name: w
            for name, w in watches.items()
            if w.triggers is not None and (
                w.triggers.on_device_connect or w.triggers.on_network
            )
        }

    def start(self, callback: EventCallback) -> None:
        self._callback = callback
        self._thread = threading.Thread(
            target=self._run_loop, name="driftwatch-monitor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self._loop = None

    # ── Background thread ─────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._monitor())
        except Exception:
            _log.exception("Linux monitor loop crashed")
        finally:
            loop.close()

    async def _monitor(self) -> None:
        self._stop_event = asyncio.Event()
        tasks = []

        device_watches = {n: w for n, w in self._watches.items() if w.triggers and w.triggers.on_device_connect}
        network_watches = {n: w for n, w in self._watches.items() if w.triggers and w.triggers.on_network}

        if device_watches:
            tasks.append(asyncio.create_task(self._watch_udev(device_watches)))
        if network_watches:
            tasks.append(asyncio.create_task(self._watch_nm(network_watches)))

        if not tasks:
            return

        stop_task = asyncio.create_task(self._stop_event.wait())
        done, pending = await asyncio.wait(
            [stop_task, *tasks], return_when=asyncio.FIRST_COMPLETED
        )
        for t in pending:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    # ── udev (device) ─────────────────────────────────────────────────────────

    async def _watch_udev(self, watches: dict[str, Watch]) -> None:
        try:
            import pyudev  # type: ignore[import]
        except ImportError:
            _log.warning("pyudev not installed; device monitoring disabled. pip install pyudev")
            return

        ctx = pyudev.Context()
        monitor = pyudev.Monitor.from_netlink(ctx)
        monitor.filter_by(subsystem="block")  # USB mass storage, SD cards, etc.
        monitor.start()

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[pyudev.Device] = asyncio.Queue()

        def _on_device(device: pyudev.Device) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, device)

        observer = pyudev.MonitorObserver(monitor, callback=_on_device, name="pyudev-obs")
        observer.daemon = True
        observer.start()
        try:
            while True:
                device = await queue.get()
                if device.action not in ("add", "change"):
                    continue
                label = device.get("ID_LABEL") or device.get("ID_FS_LABEL") or device.sys_name
                detail = f"device connected: {label}"
                for name in watches:
                    self._emit(name, "device", detail)
        finally:
            observer.stop()

    # ── NetworkManager D-Bus ──────────────────────────────────────────────────

    async def _watch_nm(self, watches: dict[str, Watch]) -> None:
        try:
            from dbus_next.aio import MessageBus  # type: ignore[import]
            from dbus_next import BusType  # type: ignore[import]
        except ImportError:
            _log.warning("dbus-next not installed; network monitoring disabled. pip install dbus-next")
            return

        try:
            bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        except Exception as exc:
            _log.warning("Cannot connect to system D-Bus: %s", exc)
            return

        try:
            introspection = await bus.introspect(_NM_BUS_NAME, _NM_PATH)
            proxy = bus.get_proxy_object(_NM_BUS_NAME, _NM_PATH, introspection)
            props_iface = proxy.get_interface(_NM_PROPS_IFACE)

            queue: asyncio.Queue[str] = asyncio.Queue()

            def _on_props_changed(iface: str, changed: dict, invalidated: list) -> None:  # noqa: ANN001
                if iface == _NM_IFACE and "State" in changed:
                    state = changed["State"].value
                    if state == _NM_STATE_CONNECTED_GLOBAL:
                        queue.put_nowait("connected")

            props_iface.on_properties_changed(_on_props_changed)

            while True:
                await queue.get()
                for name in watches:
                    self._emit(name, "network", "network connected")
        finally:
            bus.disconnect()

    # ─────────────────────────────────────────────────────────────────────────

    def _emit(self, watch_name: str, kind: str, detail: str) -> None:
        if self._callback is None:
            return
        try:
            self._callback(DeviceEvent(watch_name=watch_name, trigger_kind=kind, detail=detail))  # type: ignore[arg-type]
        except Exception:
            _log.debug("monitor callback raised", exc_info=True)
