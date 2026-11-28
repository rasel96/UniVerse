from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.db import get_pool
from app.deps import PROFILE_SELECT, escape_ilike, require_admin, write_audit_log
from app.ingestion.pipeline import wake_worker
from app.schemas import (
    AdminResetPasswordRequest,
    AdminUserOut,
    ApprovalRequest,
    GapUpdateRequest,
    MessageOut,
    Role,
    UserOut,
)
from app.security import hash_password
from app.services.notify import resolve_gap_and_notify_watchers

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
    status_filter: Literal["ALL", "PENDING", "ACTIVE", "SUSPENDED"] = Query(
        "PENDING", alias="status"
    ),
    role: Role | None = Query(None),
    q: str | None = Query(None, max_length=100),
    limit: int = Query(100, ge=1, le=500),
) -> list[AdminUserOut]:
    clauses = ["1 = 1"]
    args: list[Any] = []

    if status_filter != "ALL":
        args.append(status_filter)
        clauses.append(f"p.status = ${len(args)}::account_status")
    if role is not None:
        args.append(role)
        clauses.append(f"p.role = ${len(args)}::user_role")
    if q and q.strip():
        args.append(f"%{escape_ilike(q.strip())}%")
        clauses.append(
            f"(p.full_name ILIKE ${len(args)} ESCAPE '\\' "
            f"OR p.email ILIKE ${len(args)} ESCAPE '\\' "
            f"OR p.university_id ILIKE ${len(args)} ESCAPE '\\')"
        )

    args.append(limit)
    sql = f"""
        {PROFILE_SELECT}
        WHERE {' AND '.join(clauses)}
        ORDER BY p.created_at DESC
        LIMIT ${len(args)}
    """
    rows = await pool.fetch(sql, *args)
    if not rows:
        return []

    user_ids = [r["id"] for r in rows]
    counts = await pool.fetch(
        """
        SELECT uploaded_by, COUNT(*) AS n
        FROM documents
        WHERE uploaded_by = ANY($1::uuid[])
        GROUP BY uploaded_by
        """,
        user_ids,
    )
    per_user = {str(r["uploaded_by"]): int(r["n"]) for r in counts}

    return [
        AdminUserOut(**dict(r), document_count=per_user.get(str(r["id"]), 0))
        for r in rows
    ]


@router.post("/users/{user_id}/approve", response_model=UserOut)
async def approve_user(
    user_id: UUID,
    payload: ApprovalRequest,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> UserOut:
    target = await pool.fetchrow(
        "SELECT id, role, status, email FROM profiles WHERE id = $1", user_id
    )
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    # P-023: only PENDING registrations may be approved via /approve (not SUSPENDED users).
    if target["status"] != "PENDING":
        raise HTTPException(
            status_code=409,
            detail=f"Only pending accounts can be approved (current status: {target['status']})",
        )

    if payload.department_id is not None:
        dept_ok = await pool.fetchval(
            "SELECT 1 FROM departments WHERE id = $1", payload.department_id
        )
        if not dept_ok:
            raise HTTPException(status_code=422, detail="Unknown department")

    new_role = payload.role or target["role"]
    if new_role not in ("TEACHER", "STAFF", "STUDENT"):
        raise HTTPException(status_code=422, detail="Invalid role for approval")

    await pool.execute(
        """
        UPDATE profiles
        SET status = 'ACTIVE',
            role = $2::user_role,
            department_id = COALESCE($3, department_id)
        WHERE id = $1
        """,
        user_id,
        new_role,
        payload.department_id,
    )
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.approve_user",
        entity_type="profile",
        entity_id=user_id,
        metadata={"email": target["email"], "role": str(new_role)},
    )

    row = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", user_id)
    assert row is not None
    return UserOut(**dict(row))


@router.post("/users/{user_id}/reject", response_model=MessageOut)
async def reject_pending_user(
    user_id: UUID,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Reject and suspend a PENDING teacher/staff registration (P-041)."""
    target = await pool.fetchrow(
        "SELECT id, email, status FROM profiles WHERE id = $1 AND role <> 'ADMIN'",
        user_id,
    )
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target["status"] != "PENDING":
        raise HTTPException(status_code=409, detail="Only pending registrations can be rejected")

    await pool.execute(
        "UPDATE profiles SET status = 'SUSPENDED', token_version = token_version + 1 WHERE id = $1",
        user_id,
    )
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.reject_user",
        entity_type="profile",
        entity_id=user_id,
        metadata={"email": target["email"]},
    )
    return MessageOut(message="Pending registration rejected")


@router.post("/users/{user_id}/suspend", response_model=MessageOut)
async def suspend_user(
    user_id: UUID,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    if str(user_id) == str(admin["id"]):
        raise HTTPException(status_code=409, detail="You cannot suspend your own account")
    result = await pool.execute(
        """
        UPDATE profiles
        SET status = 'SUSPENDED', token_version = token_version + 1
        WHERE id = $1 AND role <> 'ADMIN'
        """,
        user_id,
    )
    if result == "UPDATE 0":
        raise HTTPException(status_code=409, detail="User not found or is an admin")
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.suspend_user",
        entity_type="profile",
        entity_id=user_id,
    )
    return MessageOut(message="User suspended")


@router.post("/users/{user_id}/reactivate", response_model=MessageOut)
async def reactivate_user(
    user_id: UUID,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    result = await pool.execute(
        "UPDATE profiles SET status = 'ACTIVE' WHERE id = $1 AND status = 'SUSPENDED'",
        user_id,
    )
    if result == "UPDATE 0":
        raise HTTPException(status_code=409, detail="User is not suspended")
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.reactivate_user",
        entity_type="profile",
        entity_id=user_id,
    )
    return MessageOut(message="User reactivated")


@router.post("/users/{user_id}/reset-password", response_model=MessageOut)
async def reset_user_password(
    user_id: UUID,
    payload: AdminResetPasswordRequest,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Admin temporary password reset; revokes all existing sessions (P-043)."""
    target = await pool.fetchrow("SELECT id, email, role FROM profiles WHERE id = $1", user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target["role"] == "ADMIN" and str(user_id) != str(admin["id"]):
        raise HTTPException(status_code=403, detail="Cannot reset another administrator's password")

    try:
        new_hash = hash_password(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await pool.execute(
        "UPDATE profiles SET password_hash = $2, token_version = token_version + 1 WHERE id = $1",
        user_id,
        new_hash,
    )
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.reset_password",
        entity_type="profile",
        entity_id=user_id,
        metadata={"email": target["email"]},
    )
    return MessageOut(message="Password reset and prior sessions revoked")


@router.post("/reindex-all", response_model=MessageOut)
async def reindex_all_documents(
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Queue all ACTIVE documents for fresh background chunking + embedding (P-010, P-016)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                "SELECT id FROM documents WHERE status = 'ACTIVE' ORDER BY created_at DESC"
            )
            for row in rows:
                await conn.execute(
                    "UPDATE documents SET status = 'PROCESSING', ingest_error = NULL WHERE id = $1",
                    row["id"],
                )
                await conn.execute(
                    "INSERT INTO ingest_jobs (document_id, status) VALUES ($1, 'QUEUED')",
                    row["id"],
                )
            await write_audit_log(
                conn,
                actor=admin,
                action="admin.reindex_all",
                entity_type="documents",
                metadata={"count": len(rows)},
            )
    if rows:
        wake_worker()
    return MessageOut(message=f"Queued {len(rows)} document(s) for re-indexing")


@router.get("/audit-logs")
async def list_audit_logs(
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        SELECT a.id, a.actor_id, p.email AS actor_email, a.actor_role,
               a.action, a.entity_type, a.entity_id, a.metadata, a.created_at
        FROM audit_logs a
        LEFT JOIN profiles p ON p.id = a.actor_id
        ORDER BY a.created_at DESC
        LIMIT $1
        """,
        limit,
    )
    return [dict(r) for r in rows]


@router.get("/gaps")
async def list_gaps(
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
    status_filter: Literal["ALL", "OPEN", "RESOLVED_BY_UPLOAD", "DISMISSED"] = Query(
        "OPEN", alias="status"
    ),
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        SELECT g.id, g.raw_query, g.normalized_query, g.translated_query_en,
               g.detected_language, g.status, g.resolved_by_doc_id, g.created_at,
               c.slug AS category_slug, c.name_en AS category_name,
               d.code AS department_code,
               rd.title_en AS resolved_doc_title,
               p.full_name AS asker_name,
               GREATEST(
                   1,
                   (SELECT COUNT(*) FROM knowledge_gap_watchers w WHERE w.gap_id = g.id)::int
               ) AS watcher_count
        FROM knowledge_gaps g
        LEFT JOIN categories c ON c.id = g.category_id
        LEFT JOIN departments d ON d.id = g.department_id
        LEFT JOIN documents rd ON rd.id = g.resolved_by_doc_id
        LEFT JOIN profiles p ON p.id = g.user_id
        WHERE ($1 = 'ALL' OR g.status = $1)
        ORDER BY g.created_at DESC
        LIMIT $2
        """,
        status_filter,
        limit,
    )
    return [dict(r) for r in rows]


@router.patch("/gaps/{gap_id}", response_model=MessageOut)
async def update_gap(
    gap_id: UUID,
    new_status: Literal["OPEN", "RESOLVED_BY_UPLOAD", "DISMISSED"] | None = Query(
        None, alias="status"
    ),
    payload: GapUpdateRequest | None = Body(None),
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    target_status = payload.status if payload is not None else new_status
    if target_status is None:
        raise HTTPException(status_code=422, detail="Provide gap status")

    resolved_doc = payload.resolved_by_doc_id if payload is not None else None
    doc_title: str | None = None
    if resolved_doc is not None:
        doc_row = await pool.fetchrow(
            "SELECT title_en FROM documents WHERE id = $1", resolved_doc
        )
        if doc_row is None:
            raise HTTPException(status_code=422, detail="Resolving document not found")
        doc_title = str(doc_row["title_en"])

    if target_status == "RESOLVED_BY_UPLOAD" and resolved_doc is not None and doc_title:
        exists = await pool.fetchval("SELECT 1 FROM knowledge_gaps WHERE id = $1", gap_id)
        if not exists:
            raise HTTPException(status_code=404, detail="Knowledge gap not found")
        await resolve_gap_and_notify_watchers(
            pool,
            gap_id=gap_id,
            document_id=resolved_doc,
            doc_title=doc_title,
            uploader_id=admin["id"],
        )
        await pool.execute(
            """
            UPDATE knowledge_gaps
            SET status = 'RESOLVED_BY_UPLOAD',
                resolved_by_doc_id = $2,
                resolved_at = COALESCE(resolved_at, NOW())
            WHERE id = $1
            """,
            gap_id,
            resolved_doc,
        )
    else:
        result = await pool.execute(
            """
            UPDATE knowledge_gaps
            SET status = $1,
                resolved_by_doc_id = COALESCE($2, resolved_by_doc_id)
            WHERE id = $3
            """,
            target_status,
            resolved_doc,
            gap_id,
        )
        if result == "UPDATE 0":
            raise HTTPException(status_code=404, detail="Knowledge gap not found")
    await write_audit_log(
        pool,
        actor=admin,
        action="admin.update_gap",
        entity_type="knowledge_gap",
        entity_id=gap_id,
        metadata={"status": target_status, "resolved_by_doc_id": resolved_doc},
    )
    return MessageOut(message="Gap updated")


@router.get("/stats")
async def stats(
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any]:
    row = await pool.fetchrow(
        """
        SELECT
            (SELECT COUNT(*) FROM documents WHERE status = 'ACTIVE' AND review_status = 'APPROVED') AS active_documents,
            (SELECT COUNT(*) FROM documents WHERE status = 'PROCESSING')                            AS processing_documents,
            (SELECT COUNT(*) FROM documents WHERE status = 'FAILED')                                AS failed_documents,
            (SELECT COUNT(*) FROM documents WHERE review_status = 'PENDING_REVIEW')                 AS pending_reviews,
            (SELECT COUNT(*) FROM document_chunks)                                                  AS chunks,
            (SELECT COUNT(*) FROM profiles WHERE status = 'ACTIVE')                                 AS active_users,
            (SELECT COUNT(*) FROM profiles WHERE status = 'PENDING')                                AS pending_users,
            (SELECT COUNT(*) FROM knowledge_gaps WHERE status = 'OPEN')                             AS open_gaps,
            (SELECT COUNT(*) FROM chat_messages)                                                    AS messages,
            (SELECT value FROM app_meta WHERE key = 'embedding_quality')                            AS embedding_quality
        """
    )
    return dict(row) if row else {}
