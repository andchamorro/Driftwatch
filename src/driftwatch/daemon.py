"""Daemon lifecycle: wire scheduler + executor + API and run uvicorn."""

from __future__ import annotations

import logging
import os
import signal
import threading
from pathlib import Path

import uvicorn
from watchfiles import watch

from . import CONFIG_PATH, PID_PATH
from .api.app import create_app
from .config import Config
from .engine.events import BUS
from .engine.executor import Executor
from .engine.backends.rclone import RcloneClient
from .engine.backends.rsync import RsyncClient
from .engine.monitor import DeviceMonitor
from .engine.notify import get_notifier
from .engine.scheduler import Scheduler
from .state.db import engine as db_engine
from .state.db import session
from .state.models import Phase, Run

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def setup_logging(log_path: Path | None = None, *, level: int = logging.INFO) -> None:
    """Configure root-level logging.

    When *log_path* is provided (daemon mode) output goes to the file AND stderr.
    When omitted (serve mode) output goes to stderr only.
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path))
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(name)-24s %(levelname)s %(message)s",
        handlers=handlers,
        force=True,
    )


# ---------------------------------------------------------------------------
# PID file helpers
# ---------------------------------------------------------------------------

def _resolve_api_token(cfg: Config) -> None:
    """If api_token is absent from the config, fall back to the OS keyring."""
    if cfg.globals.api_token is not None:
        return
    try:
        import keyring
        token = keyring.get_password("driftwatch", "api_token")
        if token:
            cfg.globals.api_token = token
            log.debug("api_token loaded from OS keyring")
    except Exception:
        pass  # keyring not installed or unavailable — no auth configured


def write_pid(path: Path = PID_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()))


def remove_pid(path: Path = PID_PATH) -> None:
    path.unlink(missing_ok=True)


def read_pid(path: Path = PID_PATH) -> int | None:
    try:
        return int(path.read_text().strip())
    except Exception:
        return None


def is_running(pid: int) -> bool:
    """Return True if a process with *pid* exists (signal 0 probe)."""
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Startup helpers
# ---------------------------------------------------------------------------

def _abort_orphaned_runs() -> None:
    """On startup, abort any run left stuck in AWAITING_APPROVAL from a prior session."""
    from sqlmodel import select
    with session() as s:
        orphans = s.exec(
            select(Run).where(Run.phase == Phase.AWAITING_APPROVAL)
        ).all()
        for run in orphans:
            run.phase = Phase.ABORTED
            run.error = "daemon restarted while awaiting approval"
            s.add(run)
        if orphans:
            s.commit()
            log.warning("aborted %d orphaned run(s) left awaiting approval", len(orphans))


# ---------------------------------------------------------------------------
# Daemon
# ---------------------------------------------------------------------------

class Daemon:
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config_path = config_path
        self._config: Config = Config.load(config_path)
        db_engine()  # create tables
        _abort_orphaned_runs()
        _resolve_api_token(self._config)
        backends = self._build_backends(self._config)
        self.executor = Executor(backends)
        self.scheduler = Scheduler(self.executor)
        self._notifier = get_notifier(self._config)
        self._monitor = DeviceMonitor(
            self._config, is_running=self.executor.is_running
        )
        self._pending_triggers: dict[str, list] = {}
        self._stop = threading.Event()

    @staticmethod
    def _build_backends(cfg: Config) -> dict:
        backends: dict = {"rclone": RcloneClient(cfg.globals.rclone)}
        if cfg.globals.rsync is not None:
            backends["rsync"] = RsyncClient(cfg.globals.rsync)
        return backends

    def current_config(self) -> Config:
        return self._config

    def _on_trigger(self, event) -> None:
        """Called by DeviceMonitor when a debounced device/network event fires."""
        from .engine.monitor.base import DeviceEvent
        assert isinstance(event, DeviceEvent)
        watch_obj = self._config.watches.get(event.watch_name)
        if watch_obj is None:
            return

        triggers = watch_obj.triggers
        if triggers and triggers.notify:
            self._notifier.send(
                "Driftwatch",
                f"{event.watch_name}: {event.trigger_kind} detected — open app to sync",
            )

        log.info(
            "trigger: %s event for %r — queuing run", event.trigger_kind, event.watch_name
        )
        self._pending_triggers.setdefault(event.watch_name, []).append(event)
        threading.Thread(
            target=self._run_triggered,
            args=(watch_obj,),
            daemon=True,
            name=f"trigger-{event.watch_name}",
        ).start()

    def _run_triggered(self, watch_obj) -> None:
        self._pending_triggers.get(watch_obj.name, [])  # peek — already logged
        self.executor.run(watch_obj, trigger="device_event")
        self._pending_triggers.pop(watch_obj.name, None)

    def reload(self) -> None:
        try:
            new_cfg = Config.load(self.config_path)
            self._config = new_cfg
            self.scheduler.apply(new_cfg)
            self._monitor.apply(new_cfg.watches)
            self.executor.reload_hook_rules()
            log.info("reloaded config from %s", self.config_path)
        except Exception:
            log.exception("config reload failed; keeping previous config")

    def _watch_config(self) -> None:
        for _changes in watch(self.config_path.parent, stop_event=self._stop):
            if any(Path(c[1]) == self.config_path for c in _changes):
                self.reload()

    def serve(self) -> None:
        write_pid()
        log.info("daemon starting (PID %d)", os.getpid())

        self.scheduler.start()
        self.scheduler.apply(self._config)
        self._monitor.apply(self._config.watches)
        self._monitor.start(self._on_trigger)

        config_watcher = threading.Thread(target=self._watch_config, daemon=True)
        config_watcher.start()

        app = create_app(
            self.scheduler,
            self.executor,
            self.current_config,
            pending_triggers=self._pending_triggers,
        )
        BUS.publish("daemon.started")

        uv_config = uvicorn.Config(
            app,
            host=self._config.globals.api_host,
            port=self._config.globals.api_port,
            log_level="info",
        )
        server = uvicorn.Server(uv_config)

        def _shutdown(_sig, _frame):
            log.info("shutdown signal received (signal %d)", _sig)
            server.should_exit = True
            self._stop.set()

        def _reload(_sig, _frame):
            log.info("SIGHUP received — reloading config")
            threading.Thread(target=self.reload, daemon=True).start()

        signal.signal(signal.SIGINT, _shutdown)
        signal.signal(signal.SIGTERM, _shutdown)
        # SIGHUP is POSIX-only; skip gracefully on Windows
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, _reload)

        try:
            server.run()
        finally:
            self.scheduler.shutdown()
            self._monitor.stop()
            self._stop.set()
            remove_pid()
            log.info("daemon stopped")
            BUS.publish("daemon.stopped")
