from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
from asyncpg.exceptions import UniqueViolationError
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db import get_pool
from app.deps import get_active_user, require_admin, write_audit_log
from app.ingestion.classify import DOCUMENT_KINDS
from app.schemas import (
    CategoryCreate,
    CategoryOut,
    CategoryUpdate,
    DepartmentOut,
    DocumentKindOut,
    MessageOut,
)

router = APIRouter(tags=["taxonomy"])

CATEGORY_COLUMNS = """
    id, parent_id, slug, name_en, name_bn, description_en, description_bn,
    allowed_upload_roles, is_active, display_order
"""

_NON_NULL_UPDATE_FIELDS = frozenset(
    {"slug", "name_en", "name_bn", "allowed_upload_roles", "display_order", "is_active"}
)


def _node(row: asyncpg.Record, children: list[CategoryOut] | None = None) -> CategoryOut:
    data = dict(row)
    data["allowed_upload_roles"] = [
        str(role) for role in (data["allowed_upload_roles"] or [])
    ]
    data["children"] = children or []
    return CategoryOut(**data)


def _tree(rows: list[asyncpg.Record]) -> list[CategoryOut]:
    nodes: dict[Any, CategoryOut] = {}
    for row in rows:
        data = dict(row)
        data["allowed_upload_roles"] = [
            str(role) for role in (data["allowed_upload_roles"] or [])
        ]
        data["children"] = []
        nodes[data["id"]] = CategoryOut(**data)

    roots: list[CategoryOut] = []
    for node in nodes.values():
        if node.parent_id is not None and node.parent_id in nodes:
            nodes[node.parent_id].children.append(node)
        elif node.parent_id is None:
            roots.append(node)
        else:
            # Guard: an orphan child whose parent was filtered out never masquerades as a root
            continue
    return roots


async def _assert_parent(
    conn: asyncpg.Connection,
    parent_id: UUID | None,
    *,
    category_id: UUID | None = None,
    require_active: bool = True,
) -> None:
    """Enforce a clean 2-level taxonomy and forbid nesting under an inactive parent."""
    if parent_id is None:
        return
    if category_id is not None and parent_id == category_id:
        raise HTTPException(status_code=422, detail="A category cannot parent itself")

    parent = await conn.fetchrow(
        "SELECT id, parent_id, is_active FROM categories WHERE id = $1", parent_id
    )
    if parent is None:
        raise HTTPException(status_code=422, detail="Parent category not found")
    if parent["parent_id"] is not None:
        raise HTTPException(
            status_code=422,
            detail="Choose a top-level parent; the taxonomy supports two levels",
        )
    if require_active and not parent["is_active"]:
        raise HTTPException(
            status_code=409,
            detail="Cannot attach an active category to an inactive parent; restore the parent first",
        )


@router.get("/categories", response_model=list[CategoryOut])
async def list_categories(
    include_inactive: bool = Query(False),
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> list[CategoryOut]:
    """Return the taxonomy as a tree (parents with nested children)."""
    if include_inactive and user["role"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Admin access required")

    rows = await pool.fetch(
        f"""
        SELECT {CATEGORY_COLUMNS}
        FROM categories
        WHERE ($1 OR is_active)
        ORDER BY display_order, name_en
        """,
        include_inactive,
    )
    return _tree(rows)


@router.post(
    "/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_category(
    payload: CategoryCreate,
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> CategoryOut:
    async with pool.acquire() as conn:
        async with conn.transaction():
            await _assert_parent(conn, payload.parent_id, require_active=payload.is_active)

            try:
                row = await conn.fetchrow(
                    f"""
                    INSERT INTO categories (
                        parent_id, slug, name_en, name_bn, description_en, description_bn,
                        allowed_upload_roles, display_order, is_active
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7::user_role[], $8, $9)
                    RETURNING {CATEGORY_COLUMNS}
                    """,
                    payload.parent_id,
                    payload.slug,
                    payload.name_en,
                    payload.name_bn,
                    payload.description_en,
                    payload.description_bn,
                    list(payload.allowed_upload_roles),
                    payload.display_order,
                    payload.is_active,
                )
            except UniqueViolationError as exc:
                raise HTTPException(
                    status_code=409, detail="A category with that slug already exists"
                ) from exc

    assert row is not None
    return _node(row)


@router.patch("/categories/{category_id}", response_model=CategoryOut)
async def update_category(
    category_id: UUID,
    payload: CategoryUpdate,
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> CategoryOut:
    updates = payload.model_dump(exclude_unset=True)

    # Reject explicit null for NOT NULL columns (prevents unhandled 500)
    for field in _NON_NULL_UPDATE_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(status_code=422, detail=f"Field '{field}' cannot be null")

    async with pool.acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow(
                "SELECT id, parent_id, is_active FROM categories WHERE id = $1 FOR UPDATE",
                category_id,
            )
            if existing is None:
                raise HTTPException(status_code=404, detail="Category not found")

            if not updates:
                row = await conn.fetchrow(
                    f"SELECT {CATEGORY_COLUMNS} FROM categories WHERE id = $1", category_id
                )
                assert row is not None
                return _node(row)

            target_parent = (
                updates["parent_id"] if "parent_id" in updates else existing["parent_id"]
            )
            target_active = (
                updates["is_active"] if "is_active" in updates else existing["is_active"]
            )

            if "parent_id" in updates or (target_active and not existing["is_active"]):
                await _assert_parent(
                    conn,
                    target_parent,
                    category_id=category_id,
                    require_active=bool(target_active),
                )

            if "parent_id" in updates and updates["parent_id"] is not None:
                children = await conn.fetchval(
                    "SELECT COUNT(*) FROM categories WHERE parent_id = $1", category_id
                )
                if children:
                    raise HTTPException(
                        status_code=409,
                        detail="Move or delete the subcategories before nesting this category",
                    )

            if updates.get("is_active") is False:
                active_children = await conn.fetchval(
                    "SELECT COUNT(*) FROM categories WHERE parent_id = $1 AND is_active",
                    category_id,
                )
                if active_children:
                    raise HTTPException(
                        status_code=409,
                        detail="Deactivate the subcategories first",
                    )

            columns: list[str] = []
            args: list[Any] = []
            for field, value in updates.items():
                args.append(value)
                if field == "allowed_upload_roles":
                    columns.append(f"{field} = ${len(args)}::user_role[]")
                else:
                    columns.append(f"{field} = ${len(args)}")

            args.append(category_id)
            try:
                row = await conn.fetchrow(
                    f"""
                    UPDATE categories SET {", ".join(columns)}
                    WHERE id = ${len(args)}
                    RETURNING {CATEGORY_COLUMNS}
                    """,
                    *args,
                )
            except UniqueViolationError as exc:
                raise HTTPException(
                    status_code=409, detail="A category with that slug already exists"
                ) from exc

            # P-022: invalidate cache whenever visibility or parent changes (not only deactivation)
            if "is_active" in updates or "parent_id" in updates:
                affected = [category_id]
                if existing["parent_id"]:
                    affected.append(existing["parent_id"])
                if target_parent and target_parent not in affected:
                    affected.append(target_parent)
                await conn.execute(
                    "SELECT invalidate_query_cache($1::uuid[])", affected
                )
            await write_audit_log(
                conn,
                actor=_admin,
                action="category.update",
                entity_type="category",
                entity_id=category_id,
                metadata={"fields": sorted(updates.keys())},
            )

    assert row is not None
    return _node(row)


@router.delete("/categories/{category_id}", response_model=MessageOut)
async def delete_category(
    category_id: UUID,
    _admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Hard-delete an unused category; referenced categories deactivate instead."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow(
                "SELECT id FROM categories WHERE id = $1 FOR UPDATE", category_id
            )
            if existing is None:
                raise HTTPException(status_code=404, detail="Category not found")

            counts = await conn.fetchrow(
                """
                SELECT
                    (SELECT COUNT(*) FROM documents WHERE category_id = $1)  AS documents,
                    (SELECT COUNT(*) FROM categories WHERE parent_id = $1)   AS children
                """,
                category_id,
            )
            assert counts is not None
            if counts["documents"] or counts["children"]:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Category has {counts['documents']} document(s) and "
                        f"{counts['children']} subcategory(ies). Deactivate it instead."
                    ),
                )

            await conn.execute("DELETE FROM categories WHERE id = $1", category_id)
            await conn.execute("SELECT invalidate_query_cache($1::uuid[])", [category_id])

    return MessageOut(message="Category deleted")


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(
    _user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> list[DepartmentOut]:
    rows = await pool.fetch(
        "SELECT id, code, name_en, name_bn, is_academic FROM departments ORDER BY is_academic DESC, code"
    )
    return [DepartmentOut(**dict(r)) for r in rows]


@router.get("/document-kinds", response_model=list[DocumentKindOut])
async def list_document_kinds(
    _user: dict[str, Any] = Depends(get_active_user),
) -> list[DocumentKindOut]:
    """Return the localized catalog of document kinds for upload & chat filtering."""
    return [DocumentKindOut(**item) for item in DOCUMENT_KINDS]
