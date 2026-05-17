"""Daemon lifecycle: wire scheduler + executor + API and run uvicorn."""

from __future__ import annotations

import logging
import signal
import threading
from pathlib import Path

import uvicorn
from watchfiles import watch

from . import CONFIG_PATH
from .api.app import create_app
from .config import Config
from .engine.events import BUS
from .engine.executor import Executor
from .engine.rclone import RcloneClient
from .engine.scheduler import Scheduler
from .state.db import engine as db_engine
from .state.db import session
from .state.models import Phase, Run

log = logging.getLogger(__name__)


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


class Daemon:
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config_path = config_path
        self._config: Config = Config.load(config_path)
        db_engine()  # create tables
        _abort_orphaned_runs()
        self.rclone = RcloneClient(self._config.globals.rclone)
        self.executor = Executor(self.rclone)
        self.scheduler = Scheduler(self.executor)
        self._stop = threading.Event()

    def current_config(self) -> Config:
        return self._config

    def reload(self) -> None:
        try:
            self._config = Config.load(self.config_path)
            self.scheduler.apply(self._config)
            log.info("reloaded config from %s", self.config_path)
        except Exception:
            log.exception("config reload failed; keeping previous config")

    def _watch_config(self) -> None:
        for _changes in watch(self.config_path.parent, stop_event=self._stop):
            if any(Path(c[1]) == self.config_path for c in _changes):
                self.reload()

    def serve(self) -> None:
        self.scheduler.start()
        self.scheduler.apply(self._config)

        config_watcher = threading.Thread(target=self._watch_config, daemon=True)
        config_watcher.start()

        app = create_app(self.scheduler, self.executor, self.current_config)
        BUS.publish("daemon.started")

        uv_config = uvicorn.Config(
            app,
            host=self._config.globals.api_host,
            port=self._config.globals.api_port,
            log_level="info",
        )
        server = uvicorn.Server(uv_config)

        def _signal(_sig, _frame):
            log.info("shutdown signal received")
            server.should_exit = True
            self._stop.set()

        signal.signal(signal.SIGINT, _signal)
        signal.signal(signal.SIGTERM, _signal)

        try:
            server.run()
        finally:
            self.scheduler.shutdown()
            self._stop.set()
            BUS.publish("daemon.stopped")
