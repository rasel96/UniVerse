"""
Direct Messaging with Image & File Sharing + 1-Click Archive Publishing.

Strict RBAC rules:
  * Students can ONLY message Teachers, Staff, and Super Admin (ADMIN).
  * Student <-> Student direct messaging is strictly forbidden (403).
  * Teachers, Staff, and Admins can message Students and each other.
  * Both participants may attach images & files up to 15 MB (magic-byte validated).
  * Attachments are strictly private to the two conversation participants (403 others)
    and are NEVER indexed into RAG unless a Teacher/Staff/Admin clicks
    "Publish to Archive".
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.db import get_pool
from app.deps import (
    get_active_user,
    get_file_user,
    rate_limit,
    require_moderator,
    write_audit_log,
)
from app.ingestion.classify import VALID_DOCUMENT_KIND_IDS, analyze_document_bytes
from app.ingestion.detect import sniff_file_type
from app.ingestion.pipeline import wake_worker
from app.realtime import hub
from app.routers.documents import (
    DOC_SELECT,
    MEDIA_TYPES,
    _INLINE_TYPES,
    _SANDBOX_CSP_TYPES,
    _doc_out,
    _parse_tags,
    _render_preview_jpeg,
)
from app.schemas import (
    DMConversationCreateRequest,
    DMConversationOut,
    DMMessageOut,
    DMParticipantOut,
    DMPublishOut,
    DocumentAnalyzeOut,
    DocumentKind,
    ExtractionMode,
    MessageOut,
)
from app.services.notify import notify_users
from app.storage import StorageError, dm_storage, storage

router = APIRouter(prefix="/messages", tags=["messages"])

MAX_DM_ATTACHMENT_MB = 15
MAX_DM_ATTACHMENT_BYTES = MAX_DM_ATTACHMENT_MB * 1024 * 1024


def _canonical_pair(u1: UUID, u2: UUID) -> tuple[UUID, UUID]:
    return (u1, u2) if u1 < u2 else (u2, u1)


def _assert_can_message(
    sender: dict[str, Any], recipient: asyncpg.Record | dict[str, Any]
) -> None:
    if str(sender["id"]) == str(recipient["id"]):
        raise HTTPException(status_code=422, detail="You cannot message yourself")
    if str(recipient["status"]) != "ACTIVE":
        raise HTTPException(
            status_code=403, detail="This account is not currently active for messaging"
        )
    if str(sender["role"]) == "STUDENT" and str(recipient["role"]) == "STUDENT":
        raise HTTPException(
            status_code=403,
            detail="Students can only message teachers, staff members, and administrators.",
        )


def _participant_from_row(row: asyncpg.Record, prefix: str = "other_") -> DMParticipantOut:
    return DMParticipantOut(
        id=row[f"{prefix}id"],
        full_name=row[f"{prefix}full_name"],
        email=row[f"{prefix}email"],
        role=row[f"{prefix}role"],
        department_code=row[f"{prefix}department_code"],
        designation=row[f"{prefix}designation"],
        office_room=row[f"{prefix}office_room"],
        availability_status=row[f"{prefix}availability_status"] or "AVAILABLE",
    )


def _message_out(row: asyncpg.Record) -> DMMessageOut:
    return DMMessageOut(
        id=row["id"],
        conversation_id=row["conversation_id"],
        sender_id=row["sender_id"],
        sender_name=row["sender_name"],
        sender_role=row["sender_role"],
        body=row["body"] or "",
        attachment_name=row["attachment_name"],
        attachment_type=row["attachment_type"],
        attachment_size_bytes=row["attachment_size_bytes"],
        has_attachment=bool(row["attachment_url"]),
        published_doc_id=row["published_doc_id"],
        read_at=row["read_at"],
        created_at=row["created_at"],
    )


async def _fetch_conversation_for_user(
    pool: asyncpg.Pool, conversation_id: UUID, user_id: UUID
) -> asyncpg.Record:
    row = await pool.fetchrow(
        """
        SELECT c.id, c.user_a_id, c.user_b_id, c.last_message_at,
               c.last_message_preview, c.created_at,
               op.id AS other_id, op.full_name AS other_full_name,
               op.email AS other_email, op.role AS other_role,
               op.status AS other_status,
               od.code AS other_department_code,
               op.designation AS other_designation,
               op.office_room AS other_office_room,
               op.availability_status AS other_availability_status,
               (SELECT COUNT(*) FROM dm_messages m
                WHERE m.conversation_id = c.id
                  AND m.sender_id <> $2
                  AND m.read_at IS NULL)::int AS unread_count
        FROM dm_conversations c
        JOIN profiles op
          ON op.id = CASE WHEN c.user_a_id = $2 THEN c.user_b_id ELSE c.user_a_id END
        LEFT JOIN departments od ON od.id = op.department_id
        WHERE c.id = $1 AND (c.user_a_id = $2 OR c.user_b_id = $2)
        """,
        conversation_id,
        user_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return row


@router.get("/conversations", response_model=list[DMConversationOut])
async def list_conversations(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    limit: int = Query(50, ge=1, le=100),
) -> list[DMConversationOut]:
    rows = await pool.fetch(
        """
        SELECT c.id, c.last_message_at, c.last_message_preview, c.created_at,
               op.id AS other_id, op.full_name AS other_full_name,
               op.email AS other_email, op.role AS other_role,
               od.code AS other_department_code,
               op.designation AS other_designation,
               op.office_room AS other_office_room,
               op.availability_status AS other_availability_status,
               (SELECT COUNT(*) FROM dm_messages m
                WHERE m.conversation_id = c.id
                  AND m.sender_id <> $1
                  AND m.read_at IS NULL)::int AS unread_count
        FROM dm_conversations c
        JOIN profiles op
          ON op.id = CASE WHEN c.user_a_id = $1 THEN c.user_b_id ELSE c.user_a_id END
        LEFT JOIN departments od ON od.id = op.department_id
        WHERE c.user_a_id = $1 OR c.user_b_id = $1
        ORDER BY c.last_message_at DESC
        LIMIT $2
        """,
        user["id"],
        limit,
    )
    return [
        DMConversationOut(
            id=r["id"],
            other_user=_participant_from_row(r),
            last_message_at=r["last_message_at"],
            last_message_preview=r["last_message_preview"],
            unread_count=int(r["unread_count"] or 0),
            created_at=r["created_at"],
        )
        for r in rows
    ]


@router.post("/conversations", response_model=DMConversationOut)
async def create_or_get_conversation(
    payload: DMConversationCreateRequest,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DMConversationOut:
    recipient = await pool.fetchrow(
        "SELECT id, full_name, email, role, status FROM profiles WHERE id = $1",
        payload.recipient_id,
    )
    if recipient is None:
        raise HTTPException(status_code=404, detail="Recipient not found")

    _assert_can_message(user, recipient)

    user_a, user_b = _canonical_pair(user["id"], recipient["id"])
    conv_id = await pool.fetchval(
        """
        INSERT INTO dm_conversations (user_a_id, user_b_id)
        VALUES ($1, $2)
        ON CONFLICT (user_a_id, user_b_id) DO UPDATE
            SET user_a_id = EXCLUDED.user_a_id
        RETURNING id
        """,
        user_a,
        user_b,
    )
    row = await _fetch_conversation_for_user(pool, conv_id, user["id"])
    return DMConversationOut(
        id=row["id"],
        other_user=_participant_from_row(row),
        last_message_at=row["last_message_at"],
        last_message_preview=row["last_message_preview"],
        unread_count=int(row["unread_count"] or 0),
        created_at=row["created_at"],
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[DMMessageOut],
)
async def list_messages(
    conversation_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    limit: int = Query(100, ge=1, le=200),
) -> list[DMMessageOut]:
    await _fetch_conversation_for_user(pool, conversation_id, user["id"])
    rows = await pool.fetch(
        """
        SELECT m.id, m.conversation_id, m.sender_id,
               p.full_name AS sender_name, p.role AS sender_role,
               m.body, m.attachment_url, m.attachment_name,
               m.attachment_type, m.attachment_size_bytes,
               m.published_doc_id, m.read_at, m.created_at
        FROM dm_messages m
        JOIN profiles p ON p.id = m.sender_id
        WHERE m.conversation_id = $1
        ORDER BY m.created_at ASC, m.id ASC
        LIMIT $2
        """,
        conversation_id,
        limit,
    )
    return [_message_out(r) for r in rows]


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=DMMessageOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("dm_send", max_requests=60, window_seconds=60))],
)
async def send_message(
    conversation_id: UUID,
    body: str = Form("", max_length=4000),
    file: UploadFile | None = File(None),
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DMMessageOut:
    conv = await _fetch_conversation_for_user(pool, conversation_id, user["id"])
    other_user = {
        "id": conv["other_id"],
        "role": conv["other_role"],
        "status": conv["other_status"],
    }
    _assert_can_message(user, other_user)

    cleaned_body = body.strip()
    if not cleaned_body and file is None:
        raise HTTPException(
            status_code=422, detail="Enter a message or attach an image/file"
        )

    msg_id = uuid4()
    storage_key: str | None = None
    attachment_name: str | None = None
    attachment_type: str | None = None
    attachment_size: int | None = None

    if file is not None:
        data = await file.read(MAX_DM_ATTACHMENT_BYTES + 1)
        if not data:
            raise HTTPException(status_code=422, detail="The attached file is empty")
        if len(data) > MAX_DM_ATTACHMENT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Attachment exceeds the {MAX_DM_ATTACHMENT_MB} MB limit",
            )
        sniffed = await asyncio.to_thread(
            sniff_file_type, file.filename or "", data, is_full=True
        )
        if not sniffed.ok:
            raise HTTPException(
                status_code=422,
                detail=sniffed.reason or "Unsupported attachment file type",
            )
        storage_key = f"{msg_id}/attachment{sniffed.extension}"
        attachment_name = Path(file.filename or f"attachment{sniffed.extension}").name[:200]
        attachment_type = sniffed.file_type
        attachment_size = len(data)
        try:
            await dm_storage.asave(storage_key, data)
        except StorageError as exc:
            raise HTTPException(status_code=500, detail=f"Could not store file: {exc}") from exc

    preview = cleaned_body[:160] if cleaned_body else f"Attached {attachment_name}"
    if cleaned_body and attachment_name:
        preview = f"{cleaned_body[:120]} · [{attachment_name}]"

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO dm_messages (
                        id, conversation_id, sender_id, body,
                        attachment_url, attachment_name, attachment_type, attachment_size_bytes
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    """,
                    msg_id,
                    conversation_id,
                    user["id"],
                    cleaned_body,
                    storage_key,
                    attachment_name,
                    attachment_type,
                    attachment_size,
                )
                await conn.execute(
                    """
                    UPDATE dm_conversations
                    SET last_message_at = NOW(),
                        last_message_preview = $2
                    WHERE id = $1
                    """,
                    conversation_id,
                    preview[:240],
                )
    except Exception:
        if storage_key:
            try:
                await dm_storage.adelete(storage_key)
            except StorageError:
                pass
        raise

    row = await pool.fetchrow(
        """
        SELECT m.id, m.conversation_id, m.sender_id,
               p.full_name AS sender_name, p.role AS sender_role,
               m.body, m.attachment_url, m.attachment_name,
               m.attachment_type, m.attachment_size_bytes,
               m.published_doc_id, m.read_at, m.created_at
        FROM dm_messages m
        JOIN profiles p ON p.id = m.sender_id
        WHERE m.id = $1
        """,
        msg_id,
    )
    assert row is not None
    out = _message_out(row)
    payload_dict = out.model_dump(mode="json")

    hub.publish(conv["other_id"], "dm_message", payload_dict)
    hub.publish(user["id"], "dm_message", payload_dict)

    try:
        await notify_users(
            pool,
            [conv["other_id"]],
            kind="DM_RECEIVED",
            title=f"Message from {user['full_name']}",
            body=preview[:200],
            link_url=f"/messages?c={conversation_id}",
            entity_type="dm_conversation",
            entity_id=conversation_id,
        )
    except Exception:  # noqa: BLE001 - never fail sent message on bell error
        pass

    return out


@router.post("/conversations/{conversation_id}/read", response_model=MessageOut)
async def mark_conversation_read(
    conversation_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    conv = await _fetch_conversation_for_user(pool, conversation_id, user["id"])
    now = datetime.now(timezone.utc)
    updated = await pool.fetch(
        """
        UPDATE dm_messages
        SET read_at = $3
        WHERE conversation_id = $1 AND sender_id <> $2 AND read_at IS NULL
        RETURNING id
        """,
        conversation_id,
        user["id"],
        now,
    )
    await pool.execute(
        """
        UPDATE notifications
        SET is_read = TRUE
        WHERE user_id = $1
          AND kind = 'DM_RECEIVED'
          AND entity_id = $2
          AND is_read = FALSE
        """,
        user["id"],
        conversation_id,
    )
    if updated:
        hub.publish(
            conv["other_id"],
            "dm_read",
            {
                "conversation_id": str(conversation_id),
                "reader_id": str(user["id"]),
                "read_at": now.isoformat(),
                "count": len(updated),
            },
        )
    return MessageOut(message=f"Marked {len(updated)} message(s) as read")


async def _load_attachment_for_participant(
    pool: asyncpg.Pool, message_id: UUID, user_id: UUID
) -> asyncpg.Record:
    row = await pool.fetchrow(
        """
        SELECT m.id, m.conversation_id, m.sender_id, m.attachment_url,
               m.attachment_name, m.attachment_type, m.attachment_size_bytes,
               m.published_doc_id,
               c.user_a_id, c.user_b_id
        FROM dm_messages m
        JOIN dm_conversations c ON c.id = m.conversation_id
        WHERE m.id = $1
        """,
        message_id,
    )
    if row is None or not row["attachment_url"]:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if str(user_id) not in (str(row["user_a_id"]), str(row["user_b_id"])):
        raise HTTPException(
            status_code=403,
            detail="Only conversation participants can access this attachment",
        )
    return row


@router.get("/attachments/{message_id}/file")
async def download_dm_attachment(
    message_id: UUID,
    user: dict[str, Any] = Depends(get_file_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> Response:
    row = await _load_attachment_for_participant(pool, message_id, user["id"])
    file_type = str(row["attachment_type"] or "")
    media_type = MEDIA_TYPES.get(file_type, "application/octet-stream")
    inline = file_type in _INLINE_TYPES
    suffix = Path(str(row["attachment_url"])).suffix
    safe_name = Path(row["attachment_name"] or f"attachment{suffix}").name

    presigned = await dm_storage.apresigned_url(
        row["attachment_url"],
        expires_in=300,
        filename=safe_name,
        media_type=media_type,
        inline=inline,
    )
    if presigned:
        return RedirectResponse(url=presigned, status_code=307)

    headers = {
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }
    if file_type in _SANDBOX_CSP_TYPES:
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"

    if dm_storage.backend == "local":
        try:
            path = await asyncio.to_thread(dm_storage.path, row["attachment_url"])
        except StorageError as exc:
            raise HTTPException(status_code=404, detail="Stored attachment is missing") from exc
        return FileResponse(
            path=path,
            media_type=media_type,
            filename=safe_name,
            content_disposition_type="inline" if inline else "attachment",
            headers=headers,
        )

    try:
        data = await dm_storage.aread(row["attachment_url"])
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored attachment is missing") from exc
    disp = "inline" if inline else "attachment"
    headers["Content-Disposition"] = f'{disp}; filename="{safe_name}"'
    return Response(content=data, media_type=media_type, headers=headers)


@router.get("/attachments/{message_id}/preview")
async def preview_dm_attachment(
    message_id: UUID,
    user: dict[str, Any] = Depends(get_file_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> Response:
    row = await _load_attachment_for_participant(pool, message_id, user["id"])
    file_type = str(row["attachment_type"] or "")
    if not file_type.startswith("IMAGE_"):
        raise HTTPException(status_code=422, detail="Preview only available for images")
    try:
        raw = await dm_storage.aread(row["attachment_url"])
        jpeg = await asyncio.to_thread(_render_preview_jpeg, raw, file_type, 1)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored attachment is missing") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Preview failed: {exc}") from exc

    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/attachments/{message_id}/analyze", response_model=DocumentAnalyzeOut)
async def analyze_dm_attachment(
    message_id: UUID,
    user: dict[str, Any] = Depends(require_moderator),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentAnalyzeOut:
    """AI-analyze a DM attachment so Staff/Teachers can 1-click publish it to the archive."""
    row = await _load_attachment_for_participant(pool, message_id, user["id"])
    try:
        data = await dm_storage.aread(row["attachment_url"])
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored attachment is missing") from exc

    categories = [
        dict(r)
        for r in await pool.fetch(
            "SELECT id, parent_id, slug, name_en, name_bn, allowed_upload_roles "
            "FROM categories WHERE is_active ORDER BY display_order, name_en"
        )
    ]
    departments = [
        dict(r)
        for r in await pool.fetch("SELECT id, code, name_en FROM departments ORDER BY code")
    ]
    try:
        suggestion = await analyze_document_bytes(
            row["attachment_name"] or "document",
            data,
            categories=categories,
            departments=departments,
            user_role=user["role"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DocumentAnalyzeOut(**suggestion)


@router.post(
    "/attachments/{message_id}/publish",
    response_model=DMPublishOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def publish_dm_attachment_to_archive(
    message_id: UUID,
    title_en: str = Form(..., min_length=2, max_length=300),
    category_id: UUID = Form(...),
    document_kind: DocumentKind = Form("OFFICIAL_NOTICE"),
    title_bn: str | None = Form(None, max_length=300),
    department_id: UUID | None = Form(None),
    course_code: str | None = Form(None, max_length=30),
    effective_from: date | None = Form(None),
    extraction_mode: ExtractionMode = Form("standard"),
    tags: str | None = Form(None, max_length=500),
    fulfills_gap_id: UUID | None = Form(None),
    user: dict[str, Any] = Depends(require_moderator),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DMPublishOut:
    """
    1-click promote a private DM attachment into the official university RAG archive.
    Restricted to Teachers, Staff, and Super Admins who are participants in the thread.
    """
    row = await _load_attachment_for_participant(pool, message_id, user["id"])
    if row["published_doc_id"] is not None:
        raise HTTPException(
            status_code=409, detail="This attachment has already been published to the archive"
        )

    category = await pool.fetchrow(
        "SELECT id, allowed_upload_roles FROM categories WHERE id = $1 AND is_active",
        category_id,
    )
    if category is None:
        raise HTTPException(status_code=422, detail="Unknown or inactive category")
    allowed_roles = [str(r) for r in (category["allowed_upload_roles"] or [])]
    if user["role"] != "ADMIN" and user["role"] not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"Your role ({user['role']}) cannot publish into this category",
        )
    if document_kind not in VALID_DOCUMENT_KIND_IDS:
        raise HTTPException(status_code=422, detail="Invalid document_kind")

    try:
        data = await dm_storage.aread(row["attachment_url"])
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored attachment is missing") from exc

    sniffed, content_hash = await asyncio.to_thread(
        lambda: (
            sniff_file_type(row["attachment_name"] or "", data, is_full=True),
            hashlib.sha256(data).hexdigest(),
        )
    )
    if not sniffed.ok:
        raise HTTPException(status_code=422, detail=sniffed.reason or "Unsupported file")

    duplicate = await pool.fetchrow(
        """
        SELECT id, title_en FROM documents
        WHERE content_hash = $1 AND status IN ('PROCESSING', 'ACTIVE')
        """,
        content_hash,
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=409,
            detail=f"This file already exists in the archive as '{duplicate['title_en']}'",
        )

    doc_id = uuid4()
    doc_storage_key = f"{doc_id}/original{sniffed.extension}"
    await storage.asave(doc_storage_key, data)

    parsed_tags = _parse_tags(tags)
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO documents (
                        id, title_en, title_bn, category_id, department_id, uploaded_by,
                        uploader_role, file_type, file_url, file_size_bytes, content_hash,
                        target_batch, course_code, document_kind, trust_level,
                        review_status, extraction_mode, tags, status,
                        fulfills_gap_id, effective_from
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7::user_role, $8::file_format, $9, $10, $11,
                        'ALL', $12, $13::document_kind, 'OFFICIAL'::trust_level,
                        'APPROVED'::review_status, $14, $15::text[], 'PROCESSING',
                        $16, $17
                    )
                    """,
                    doc_id,
                    title_en.strip(),
                    title_bn.strip() if title_bn else None,
                    category_id,
                    department_id,
                    user["id"],
                    user["role"],
                    sniffed.file_type,
                    doc_storage_key,
                    len(data),
                    content_hash,
                    course_code.strip() if course_code else None,
                    document_kind,
                    extraction_mode,
                    parsed_tags,
                    fulfills_gap_id,
                    effective_from,
                )
                job_id = await conn.fetchval(
                    "INSERT INTO ingest_jobs (document_id, status) VALUES ($1, 'QUEUED') RETURNING id",
                    doc_id,
                )
                await conn.execute(
                    "UPDATE dm_messages SET published_doc_id = $2 WHERE id = $1",
                    message_id,
                    doc_id,
                )
                await write_audit_log(
                    conn,
                    actor=user,
                    action="dm.publish_attachment",
                    entity_type="document",
                    entity_id=doc_id,
                    metadata={"message_id": message_id},
                )
    except Exception:
        try:
            await storage.adelete(doc_storage_key)
        except StorageError:
            pass
        raise

    wake_worker()
    doc_row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", doc_id)
    assert doc_row is not None
    return DMPublishOut(
        message_id=message_id,
        document=_doc_out(doc_row),
        job_id=job_id,
    )
