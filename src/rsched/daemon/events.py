"""The in-process event bus behind the console's live stream and the daemon's own listeners.

An event is a dict whose `event` names its kind (`run_started`, `question_answered`, `llm_task`, …).
Fire-and-forget: a slow subscriber loses its oldest events and never holds up a publisher.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

#: Events one subscriber may fall behind by before it starts losing the oldest.
QUEUE_SIZE = 200


class EventBus:
    """Pub/sub over one bounded queue per subscriber.

    `publish` is safe from any thread. An asyncio queue belongs to the loop it was subscribed on,
    and a put from elsewhere would not wake that loop, so such a put is marshalled onto it.
    """

    def __init__(self) -> None:
        self._subscribers: dict[asyncio.Queue, asyncio.AbstractEventLoop | None] = {}

    def publish(self, event: dict) -> None:
        """Hand `event` to every subscriber."""
        try:
            here: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        for q, loop in list(self._subscribers.items()):
            if loop is None or loop is here:
                _deliver(q, event)
                continue
            try:
                loop.call_soon_threadsafe(_deliver, q, event)
            except RuntimeError:        # that loop is closed — its subscriber is gone
                self._subscribers.pop(q, None)

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue]:
        """This subscriber's queue, for as long as the context is open."""
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:            # a synchronous reader (tests): delivered inline
            loop = None
        self._subscribers[q] = loop
        try:
            yield q
        finally:
            self._subscribers.pop(q, None)


def _deliver(q: asyncio.Queue, event: dict) -> None:
    """Put one event, dropping the oldest when the queue is full."""
    try:
        q.put_nowait(event)
    except asyncio.QueueFull:
        try:
            q.get_nowait()  # drop oldest
            q.put_nowait(event)
        except asyncio.QueueEmpty:
            pass
