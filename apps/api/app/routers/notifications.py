"""
Unified Notifications & Live SSE Stream (``/notifications``).

Every authenticated user connects once to ``GET /notifications/stream`` to
receive live notification bell updates, incoming DM alerts, and DM read receipts.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.db import get_pool
from app.deps import get_active_user
from app.realtime import hub
from app.schemas import MessageOut, NotificationOut, UnreadCountsOut

log = logging.getLogger(__name__)

router = APIRouter(prefix="/notifications", tags=["notifications"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.get("", response_model=list[NotificationOut])
async def list_notifications(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    unread_only: bool = Query(False),
    limit: int = Query(40, ge=1, le=100),
) -> list[NotificationOut]:
    rows = await pool.fetch(
        """
        SELECT id, user_id, kind, title, body, link_url, entity_type, entity_id,
               is_read, created_at
        FROM notifications
        WHERE user_id = $1
          AND ($2 = FALSE OR is_read = FALSE)
        ORDER BY created_at DESC
        LIMIT $3
        """,
        user["id"],
        unread_only,
        limit,
    )
    return [NotificationOut(**dict(r)) for r in rows]


@router.get("/unread-count", response_model=UnreadCountsOut)
async def unread_counts(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> UnreadCountsOut:
    row = await pool.fetchrow(
        """
        SELECT
            (SELECT COUNT(*) FROM notifications
             WHERE user_id = $1 AND is_read = FALSE)::int AS unread_notifications,
            (SELECT COUNT(*)
             FROM dm_messages m
             JOIN dm_conversations c ON c.id = m.conversation_id
             WHERE (c.user_a_id = $1 OR c.user_b_id = $1)
               AND m.sender_id <> $1
               AND m.read_at IS NULL)::int AS unread_messages
        """,
        user["id"],
    )
    n_notif = int(row["unread_notifications"] or 0) if row else 0
    n_msg = int(row["unread_messages"] or 0) if row else 0
    return UnreadCountsOut(
        unread_notifications=n_notif,
        unread_messages=n_msg,
        total=n_notif + n_msg,
    )


@router.post("/{notification_id}/read", response_model=MessageOut)
async def mark_notification_read(
    notification_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    res = await pool.execute(
        "UPDATE notifications SET is_read = TRUE WHERE id = $1 AND user_id = $2",
        notification_id,
        user["id"],
    )
    if res == "UPDATE 0":
        raise HTTPException(status_code=404, detail="Notification not found")
    return MessageOut(message="Marked as read")


@router.post("/read-all", response_model=MessageOut)
async def mark_all_read(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    await pool.execute(
        "UPDATE notifications SET is_read = TRUE WHERE user_id = $1 AND is_read = FALSE",
        user["id"],
    )
    return MessageOut(message="All notifications marked as read")


@router.get("/stream")
async def notification_stream(
    request: Request,
    user: dict[str, Any] = Depends(get_active_user),
) -> StreamingResponse:
    """Per-user SSE event stream pushing notifications and live DM events."""
    user_id = user["id"]

    async def _gen() -> AsyncIterator[str]:
        yield f"event: ready\ndata: {json.dumps({'user_id': str(user_id)})}\n\n"
        async with hub.subscribe(user_id) as queue:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event, payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                except asyncio.CancelledError:
                    break

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
