"""macOS device & network monitor.

Device events: IOKit IOServiceAddMatchingNotification (USB mass storage, disk
  arbitration) via PyObjC's CoreFoundation bindings.
Network events: SystemConfiguration SCDynamicStore kSCEntNetIPv4 key changes.

Both notification sources share a single CFRunLoop running in a daemon thread.
The thread is started by start() and stopped by posting a source to the loop.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from ...config import Watch
from .base import DeviceEvent, EventCallback

if TYPE_CHECKING:
    pass

_log = logging.getLogger(__name__)


class MacOSMonitorBackend:
    def __init__(self) -> None:
        self._watches: dict[str, Watch] = {}
        self._callback: EventCallback | None = None
        self._thread: threading.Thread | None = None
        self._runloop = None  # CFRunLoop reference, set inside the thread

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
            target=self._run_cfrunloop, name="driftwatch-monitor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._runloop is not None:
            try:
                from CoreFoundation import CFRunLoopStop  # type: ignore[import]
                CFRunLoopStop(self._runloop)
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self._runloop = None

    # ── CFRunLoop thread ──────────────────────────────────────────────────────

    def _run_cfrunloop(self) -> None:
        try:
            self._setup_and_run()
        except ImportError as exc:
            _log.warning(
                "PyObjC not installed; device/network monitoring disabled. "
                "pip install pyobjc-framework-SystemConfiguration pyobjc-framework-IOKit. "
                "Error: %s", exc
            )
        except Exception:
            _log.exception("macOS monitor CFRunLoop crashed")

    def _setup_and_run(self) -> None:
        from CoreFoundation import (  # type: ignore[import]
            CFRunLoopGetCurrent,
            CFRunLoopRun,
            kCFRunLoopDefaultMode,
        )

        self._runloop = CFRunLoopGetCurrent()

        device_watches = {n: w for n, w in self._watches.items() if w.triggers and w.triggers.on_device_connect}
        network_watches = {n: w for n, w in self._watches.items() if w.triggers and w.triggers.on_network}

        notifications = []  # keep strong refs so GC doesn't collect them

        if device_watches:
            notif = self._register_disk_arbitration(device_watches)
            if notif:
                notifications.append(notif)

        if network_watches:
            store = self._register_sc_dynamic_store(network_watches)
            if store:
                notifications.append(store)

        if notifications:
            CFRunLoopRun()

    # ── Disk Arbitration (USB/external drive events) ──────────────────────────

    def _register_disk_arbitration(self, watches: dict[str, Watch]):
        try:
            import DiskArbitration  # type: ignore[import]
            from CoreFoundation import CFRunLoopGetCurrent, kCFRunLoopDefaultMode  # type: ignore[import]
        except ImportError:
            _log.warning("DiskArbitration framework not available")
            return None

        def _disk_appeared(disk, info, context):  # noqa: ANN001
            try:
                desc = DiskArbitration.DADiskCopyDescription(disk)
                label = (
                    desc.get("DAVolumeName")
                    or desc.get("DAMediaName")
                    or "unknown"
                )
                detail = f"disk connected: {label}"
                for name in watches:
                    self._emit(name, "device", detail)
            except Exception:
                _log.debug("disk appeared callback error", exc_info=True)

        session = DiskArbitration.DASessionCreate(None)
        DiskArbitration.DASessionScheduleWithRunLoop(
            session, CFRunLoopGetCurrent(), kCFRunLoopDefaultMode
        )
        DiskArbitration.DARegisterDiskAppearedCallback(
            session, None, _disk_appeared, None
        )
        return session  # keep alive

    # ── SystemConfiguration (network reachability) ────────────────────────────

    def _register_sc_dynamic_store(self, watches: dict[str, Watch]):
        try:
            import SystemConfiguration  # type: ignore[import]
            from CoreFoundation import CFRunLoopGetCurrent, kCFRunLoopDefaultMode  # type: ignore[import]
        except ImportError:
            _log.warning("SystemConfiguration framework not available")
            return None

        def _sc_changed(store, changed_keys, info):  # noqa: ANN001
            for name in watches:
                self._emit(name, "network", "network reachability changed")

        store = SystemConfiguration.SCDynamicStoreCreate(
            None, "driftwatch", _sc_changed, None
        )
        keys = SystemConfiguration.SCDynamicStoreCopyKeyList(
            store, r"State:/Network/Interface/.*/IPv4"
        )
        if keys:
            SystemConfiguration.SCDynamicStoreSetNotificationKeys(store, keys, None)
        source = SystemConfiguration.SCDynamicStoreCreateRunLoopSource(None, store, 0)
        from CoreFoundation import CFRunLoopAddSource  # type: ignore[import]
        CFRunLoopAddSource(CFRunLoopGetCurrent(), source, kCFRunLoopDefaultMode)
        return (store, source)  # keep both alive

    # ─────────────────────────────────────────────────────────────────────────

    def _emit(self, watch_name: str, kind: str, detail: str) -> None:
        if self._callback is None:
            return
        try:
            self._callback(DeviceEvent(watch_name=watch_name, trigger_kind=kind, detail=detail))  # type: ignore[arg-type]
        except Exception:
            _log.debug("monitor callback raised", exc_info=True)
