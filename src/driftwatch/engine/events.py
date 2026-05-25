"""In-process asyncio-based pubsub event bus.

Executor publishes structured events; API SSE endpoint subscribes.
The bus also keeps a small ring buffer so clients connecting mid-run
can catch up on the most recent state.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Event:
    kind: str                       # e.g. "run.started", "run.progress", "run.completed"
    at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class EventBus:
    def __init__(self, history: int = 1000):
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._history: deque[Event] = deque(maxlen=history)
        self._lock = asyncio.Lock()

    def publish(self, kind: str, **data: Any) -> None:
        """Fire-and-forget from any thread — schedule on the running loop."""
        ev = Event(kind=kind, data=data)
        self._history.append(ev)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # no event loop (tests) — skip fanout
            return
        loop.call_soon_threadsafe(self._fanout, ev)

    def _fanout(self, ev: Event) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass

    async def subscribe(self) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=256)
        async with self._lock:
            # Send recent history first so reconnecting clients aren't blind.
            for ev in list(self._history):
                await queue.put(ev)
            self._subscribers.add(queue)
        try:
            while True:
                ev = await queue.get()
                yield ev
        finally:
            self._subscribers.discard(queue)


# Singleton. The daemon assembles one and hands it around.
BUS = EventBus()
