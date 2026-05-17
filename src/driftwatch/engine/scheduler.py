"""APScheduler wiring.

Runs one job per watch using the watch's `interval`. Watches without an
interval are manual-only.
"""

from __future__ import annotations

import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from ..config import Config, Watch
from .events import BUS
from .executor import Executor

log = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, executor: Executor):
        self.executor = executor
        self._apsched = BackgroundScheduler(timezone="UTC")
        self._config: Config | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self._apsched.start()

    def shutdown(self) -> None:
        self._apsched.shutdown(wait=False)

    def apply(self, config: Config) -> None:
        """(Re)install jobs from config. Idempotent — safe to call on reload."""
        with self._lock:
            self._config = config
            self._apsched.remove_all_jobs()
            for name, watch in config.watches.items():
                if watch.interval is None:
                    continue
                self._apsched.add_job(
                    self._fire,
                    trigger=IntervalTrigger(seconds=watch.interval.total_seconds()),
                    id=name,
                    name=name,
                    args=[watch.name],
                    replace_existing=True,
                    max_instances=1,
                    coalesce=True,
                )
                log.info("scheduled %s every %s", name, watch.interval)
        BUS.publish("config.applied", watches=list(config.watches))

    def run_now(self, watch_name: str, *, trigger: str = "manual") -> int:
        watch = self._get_watch(watch_name)
        return self.executor.run(watch, trigger=trigger)

    def run_now_async(self, watch_name: str, *, trigger: str = "manual") -> threading.Thread:
        """Trigger a run on a background thread; returns immediately."""
        t = threading.Thread(
            target=self.run_now,
            args=(watch_name,),
            kwargs={"trigger": trigger},
            name=f"run-{watch_name}",
            daemon=True,
        )
        t.start()
        return t

    def _fire(self, watch_name: str) -> None:
        try:
            self.executor.run(self._get_watch(watch_name), trigger="scheduled")
        except Exception:
            log.exception("scheduled run failed for %s", watch_name)

    def _get_watch(self, name: str) -> Watch:
        if self._config is None or name not in self._config.watches:
            raise KeyError(f"unknown watch: {name}")
        return self._config.watches[name]
