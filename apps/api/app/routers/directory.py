"""
Faculty & Staff Directory, Dedicated Profiles, Following, and Contact Picker.

Routes:
  * ``GET /directory``               — browse active Teachers, Staff & Admins
  * ``GET /directory/contacts``      — RBAC-filtered people the caller may DM
  * ``PATCH /directory/me``          — Teachers/Staff/Admins update own profile
  * ``GET /directory/{user_id}``     — dedicated profile page + categorized uploads
  * ``POST /directory/{user_id}/follow`` / ``DELETE`` — follow/unfollow alerts
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import get_pool
from app.deps import PROFILE_SELECT, escape_ilike, get_active_user
from app.routers.documents import DOC_SELECT, _doc_out
from app.schemas import (
    DMParticipantOut,
    DirectoryPersonOut,
    DirectoryProfileDetailOut,
    DocumentKind,
    FollowStatusOut,
    ProfileUpdateRequest,
    UserOut,
)

router = APIRouter(prefix="/directory", tags=["directory"])

_DIRECTORY_ROLES = ("TEACHER", "STAFF", "ADMIN")


def _person_out(row: asyncpg.Record, *, current_user_id: UUID) -> DirectoryPersonOut:
    return DirectoryPersonOut(
        id=row["id"],
        full_name=row["full_name"],
        email=row["email"],
        university_id=row["university_id"],
        role=row["role"],
        department_id=row["department_id"],
        department_code=row["department_code"],
        department_name=row["department_name"],
        designation=row["designation"],
        office_room=row["office_room"],
        consultation_hours=row["consultation_hours"],
        availability_status=row["availability_status"] or "AVAILABLE",
        courses_taught=list(row["courses_taught"] or []),
        bio=row["bio"],
        document_count=int(row["document_count"] or 0),
        follower_count=int(row["follower_count"] or 0),
        is_following=bool(row["is_following"]),
        can_message=str(row["id"]) != str(current_user_id),
    )


@router.get("", response_model=list[DirectoryPersonOut])
async def list_directory(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    role: Literal["ALL", "TEACHER", "STAFF", "ADMIN"] = Query("ALL"),
    department_id: UUID | None = Query(None),
    q: str | None = Query(None, max_length=100),
) -> list[DirectoryPersonOut]:
    clauses = ["p.status = 'ACTIVE'", "p.role IN ('TEACHER', 'STAFF', 'ADMIN')"]
    args: list[Any] = [user["id"]]

    if role != "ALL":
        args.append(role)
        clauses.append(f"p.role = ${len(args)}::user_role")
    if department_id is not None:
        args.append(department_id)
        clauses.append(f"p.department_id = ${len(args)}")
    if q and q.strip():
        args.append(f"%{escape_ilike(q.strip())}%")
        p_idx = len(args)
        clauses.append(
            f"(p.full_name ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(p.designation, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(p.office_room, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(p.bio, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(d.code, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(d.name_en, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR array_to_string(p.courses_taught, ' ') ILIKE ${p_idx} ESCAPE '\\')"
        )

    sql = f"""
        SELECT p.id, p.full_name, p.email, p.university_id, p.role,
               p.department_id, d.code AS department_code, d.name_en AS department_name,
               p.designation, p.office_room, p.consultation_hours,
               p.availability_status, p.courses_taught, p.bio,
               (SELECT COUNT(*) FROM documents doc
                WHERE doc.uploaded_by = p.id
                  AND doc.status = 'ACTIVE'
                  AND doc.review_status = 'APPROVED')::int AS document_count,
               (SELECT COUNT(*) FROM profile_follows pf
                WHERE pf.target_user_id = p.id)::int AS follower_count,
               EXISTS (
                   SELECT 1 FROM profile_follows pf
                   WHERE pf.target_user_id = p.id AND pf.follower_id = $1
               ) AS is_following
        FROM profiles p
        LEFT JOIN departments d ON d.id = p.department_id
        WHERE {' AND '.join(clauses)}
        ORDER BY
            CASE p.role WHEN 'TEACHER' THEN 1 WHEN 'STAFF' THEN 2 ELSE 3 END,
            document_count DESC,
            p.full_name ASC
    """
    rows = await pool.fetch(sql, *args)
    return [_person_out(r, current_user_id=user["id"]) for r in rows]


@router.get("/contacts", response_model=list[DMParticipantOut])
async def list_dm_contacts(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    q: str | None = Query(None, max_length=100),
    role: Literal["ALL", "TEACHER", "STAFF", "ADMIN", "STUDENT"] = Query("ALL"),
) -> list[DMParticipantOut]:
    """
    Return active accounts the caller is permitted to start a DM with.
    Students strictly see ONLY Teachers, Staff, and Admins (never other Students).
    """
    clauses = ["p.status = 'ACTIVE'", "p.id <> $1"]
    args: list[Any] = [user["id"]]

    if user["role"] == "STUDENT":
        clauses.append("p.role IN ('TEACHER', 'STAFF', 'ADMIN')")
        if role in ("TEACHER", "STAFF", "ADMIN"):
            args.append(role)
            clauses.append(f"p.role = ${len(args)}::user_role")
        elif role == "STUDENT":
            return []
    elif role != "ALL":
        args.append(role)
        clauses.append(f"p.role = ${len(args)}::user_role")

    if q and q.strip():
        args.append(f"%{escape_ilike(q.strip())}%")
        p_idx = len(args)
        clauses.append(
            f"(p.full_name ILIKE ${p_idx} ESCAPE '\\' "
            f"OR p.email ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(p.designation, '') ILIKE ${p_idx} ESCAPE '\\' "
            f"OR COALESCE(d.code, '') ILIKE ${p_idx} ESCAPE '\\')"
        )

    rows = await pool.fetch(
        f"""
        SELECT p.id, p.full_name, p.email, p.role,
               d.code AS department_code, p.designation, p.office_room,
               p.availability_status
        FROM profiles p
        LEFT JOIN departments d ON d.id = p.department_id
        WHERE {' AND '.join(clauses)}
        ORDER BY
            CASE p.role WHEN 'STAFF' THEN 1 WHEN 'TEACHER' THEN 2 WHEN 'ADMIN' THEN 3 ELSE 4 END,
            p.full_name ASC
        LIMIT 100
        """,
        *args,
    )
    return [
        DMParticipantOut(
            id=r["id"],
            full_name=r["full_name"],
            email=r["email"],
            role=r["role"],
            department_code=r["department_code"],
            designation=r["designation"],
            office_room=r["office_room"],
            availability_status=r["availability_status"] or "AVAILABLE",
        )
        for r in rows
    ]


@router.patch("/me", response_model=UserOut)
async def update_my_directory_profile(
    payload: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> UserOut:
    if user["role"] not in _DIRECTORY_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Only teachers, staff members, and administrators have editable directory profiles",
        )

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return UserOut(**user)

    assignments: list[str] = []
    args: list[Any] = []
    for field, value in updates.items():
        if field == "courses_taught":
            cleaned = list(
                dict.fromkeys(
                    c.strip().upper()[:30] for c in (value or []) if c and c.strip()
                )
            )[:20]
            args.append(cleaned)
            assignments.append(f"courses_taught = ${len(args)}::text[]")
        elif field in ("designation", "office_room", "consultation_hours", "bio"):
            args.append(value.strip() if isinstance(value, str) and value.strip() else None)
            assignments.append(f"{field} = ${len(args)}")
        elif field == "availability_status" and value is not None:
            args.append(value)
            assignments.append(f"availability_status = ${len(args)}")

    if assignments:
        args.append(user["id"])
        await pool.execute(
            f"UPDATE profiles SET {', '.join(assignments)} WHERE id = ${len(args)}",
            *args,
        )

    refreshed = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", user["id"])
    assert refreshed is not None
    return UserOut(**dict(refreshed))


@router.get("/{user_id}", response_model=DirectoryProfileDetailOut)
async def get_directory_profile(
    user_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    document_kind: DocumentKind | None = Query(None),
    q: str | None = Query(None, max_length=200),
) -> DirectoryProfileDetailOut:
    row = await pool.fetchrow(
        """
        SELECT p.id, p.full_name, p.email, p.university_id, p.role,
               p.department_id, d.code AS department_code, d.name_en AS department_name,
               p.designation, p.office_room, p.consultation_hours,
               p.availability_status, p.courses_taught, p.bio,
               (SELECT COUNT(*) FROM documents doc
                WHERE doc.uploaded_by = p.id
                  AND doc.status = 'ACTIVE'
                  AND doc.review_status = 'APPROVED')::int AS document_count,
               (SELECT COUNT(*) FROM profile_follows pf
                WHERE pf.target_user_id = p.id)::int AS follower_count,
               EXISTS (
                   SELECT 1 FROM profile_follows pf
                   WHERE pf.target_user_id = p.id AND pf.follower_id = $2
               ) AS is_following
        FROM profiles p
        LEFT JOIN departments d ON d.id = p.department_id
        WHERE p.id = $1
          AND p.status = 'ACTIVE'
          AND p.role IN ('TEACHER', 'STAFF', 'ADMIN')
        """,
        user_id,
        user["id"],
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Faculty or staff profile not found")

    clauses = [
        "d.uploaded_by = $1",
        "d.status = 'ACTIVE'",
        "d.review_status = 'APPROVED'",
    ]
    args: list[Any] = [user_id]
    if document_kind is not None:
        args.append(document_kind)
        clauses.append(f"d.document_kind = ${len(args)}::document_kind")
    if q and q.strip():
        args.append(f"%{escape_ilike(q.strip())}%")
        clauses.append(
            f"(d.title_en ILIKE ${len(args)} ESCAPE '\\' "
            f"OR COALESCE(d.title_bn, '') ILIKE ${len(args)} ESCAPE '\\' "
            f"OR COALESCE(d.course_code, '') ILIKE ${len(args)} ESCAPE '\\')"
        )

    doc_rows = await pool.fetch(
        f"{DOC_SELECT} WHERE {' AND '.join(clauses)} ORDER BY d.created_at DESC LIMIT 120",
        *args,
    )
    count_rows = await pool.fetch(
        """
        SELECT document_kind::text AS kind, COUNT(*)::int AS n
        FROM documents
        WHERE uploaded_by = $1 AND status = 'ACTIVE' AND review_status = 'APPROVED'
        GROUP BY document_kind
        """,
        user_id,
    )
    kind_counts = {str(r["kind"]): int(r["n"]) for r in count_rows}

    return DirectoryProfileDetailOut(
        profile=_person_out(row, current_user_id=user["id"]),
        documents=[_doc_out(r) for r in doc_rows],
        kind_counts=kind_counts,
    )


@router.post("/{user_id}/follow", response_model=FollowStatusOut)
async def follow_profile(
    user_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> FollowStatusOut:
    if str(user_id) == str(user["id"]):
        raise HTTPException(status_code=422, detail="You cannot follow your own profile")

    target_ok = await pool.fetchval(
        """
        SELECT 1 FROM profiles
        WHERE id = $1 AND status = 'ACTIVE' AND role IN ('TEACHER', 'STAFF', 'ADMIN')
        """,
        user_id,
    )
    if not target_ok:
        raise HTTPException(status_code=404, detail="Faculty or staff profile not found")

    await pool.execute(
        """
        INSERT INTO profile_follows (follower_id, target_user_id)
        VALUES ($1, $2)
        ON CONFLICT DO NOTHING
        """,
        user["id"],
        user_id,
    )
    count = await pool.fetchval(
        "SELECT COUNT(*)::int FROM profile_follows WHERE target_user_id = $1",
        user_id,
    )
    return FollowStatusOut(
        target_user_id=user_id, is_following=True, follower_count=int(count or 0)
    )


@router.delete("/{user_id}/follow", response_model=FollowStatusOut)
async def unfollow_profile(
    user_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> FollowStatusOut:
    await pool.execute(
        "DELETE FROM profile_follows WHERE follower_id = $1 AND target_user_id = $2",
        user["id"],
        user_id,
    )
    count = await pool.fetchval(
        "SELECT COUNT(*)::int FROM profile_follows WHERE target_user_id = $1",
        user_id,
    )
    return FollowStatusOut(
        target_user_id=user_id, is_following=False, follower_count=int(count or 0)
    )
