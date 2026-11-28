"""
In-process per-user async pub/sub hub for Server-Sent Events (SSE).

A single ``GET /notifications/stream`` connection per browser tab receives:
  * ``event: notification``  — unified notification bell items
  * ``event: dm_message``    — live incoming direct messages
  * ``event: dm_read``       — live read receipts when the other user opens a thread
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID


class RealtimeHub:
    def __init__(self, max_queue_size: int = 128) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: dict[str, set[asyncio.Queue[tuple[str, dict[str, Any]]]]] = (
            defaultdict(set)
        )

    @asynccontextmanager
    async def subscribe(
        self, user_id: UUID | str
    ) -> AsyncIterator[asyncio.Queue[tuple[str, dict[str, Any]]]]:
        key = str(user_id)
        queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(
            maxsize=self._max_queue_size
        )
        self._subscribers[key].add(queue)
        try:
            yield queue
        finally:
            subs = self._subscribers.get(key)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(key, None)

    def publish(self, user_id: UUID | str, event: str, payload: dict[str, Any]) -> None:
        subs = self._subscribers.get(str(user_id))
        if not subs:
            return
        for queue in list(subs):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait((event, payload))
            except asyncio.QueueFull:
                pass

    def publish_many(
        self, user_ids: Iterable[UUID | str], event: str, payload: dict[str, Any]
    ) -> None:
        seen: set[str] = set()
        for uid in user_ids:
            key = str(uid)
            if key in seen:
                continue
            seen.add(key)
            self.publish(key, event, payload)

    def active_connections(self, user_id: UUID | str | None = None) -> int:
        if user_id is not None:
            return len(self._subscribers.get(str(user_id), ()))
        return sum(len(s) for s in self._subscribers.values())


hub = RealtimeHub()
