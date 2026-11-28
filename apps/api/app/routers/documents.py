from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.config import settings
from app.db import get_pool
from app.deps import (
    escape_ilike,
    get_active_user,
    get_file_user,
    rate_limit,
    require_admin,
    require_moderator,
    write_audit_log,
)
from app.ingestion.chunker import ChunkContext
from app.ingestion.classify import VALID_DOCUMENT_KIND_IDS, analyze_document_bytes
from app.ingestion.detect import sniff_file_type
from app.ingestion.pipeline import wake_worker
from app.schemas import (
    DocStatus,
    DocumentAnalyzeOut,
    DocumentKind,
    DocumentModerationRequest,
    DocumentOut,
    DocumentStatusOut,
    DocumentUpdate,
    DocumentUploadOut,
    ExtractionMode,
    JobOut,
    MessageOut,
    OpenGapOut,
    ReviewStatus,
    TrustLevel,
)
from app.services.notify import (
    auto_resolve_gaps_for_document,
    notify_study_note_reviewed,
    notify_study_note_submitted,
)
from app.storage import StorageError, storage

router = APIRouter(prefix="/documents", tags=["documents"])

DOC_SELECT = """
    SELECT d.id, d.title_en, d.title_bn, d.category_id,
           c.slug AS category_slug, c.name_en AS category_name_en,
           d.department_id, dep.code AS department_code,
           d.uploaded_by, u.full_name AS uploader_name, d.uploader_role,
           d.file_type, d.file_size_bytes, d.page_count, d.chunk_count,
           d.target_batch, d.target_semester, d.course_code,
           d.document_kind, d.trust_level, d.review_status,
           d.extraction_mode, d.tags, d.status,
           d.effective_from, d.expires_at, d.created_at,
           d.ingest_error, d.review_note, d.ocr_metadata
    FROM documents d
    JOIN categories c ON c.id = d.category_id
    LEFT JOIN departments dep ON dep.id = d.department_id
    LEFT JOIN profiles u ON u.id = d.uploaded_by
"""

JOB_SELECT = """
    SELECT id, document_id, status, stage, progress, attempts, error
    FROM ingest_jobs
"""

MEDIA_TYPES: dict[str, str] = {
    "PDF": "application/pdf",
    "IMAGE_JPG": "image/jpeg",
    "IMAGE_PNG": "image/png",
    "IMAGE_WEBP": "image/webp",
    "IMAGE_TIFF": "image/tiff",
    "IMAGE_BMP": "image/bmp",
    "IMAGE_HEIC": "image/heic",
    "DOCX": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "PPTX": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "CSV": "text/csv; charset=utf-8",
    "TXT": "text/plain; charset=utf-8",
    "MD": "text/markdown; charset=utf-8",
    "HTML": "text/plain; charset=utf-8",  # Never execute uploaded HTML in app origin
    "JSON": "application/json; charset=utf-8",
}

_INLINE_TYPES = frozenset(
    {"PDF", "IMAGE_JPG", "IMAGE_PNG", "IMAGE_WEBP", "IMAGE_BMP", "TXT", "MD", "CSV", "JSON"}
)
_SANDBOX_CSP_TYPES = frozenset({"TXT", "MD", "CSV", "HTML", "JSON"})

_NON_NULL_DOC_FIELDS = frozenset({"title_en", "category_id", "target_batch", "document_kind", "tags"})
STUDENT_ALLOWED_KINDS: frozenset[str] = frozenset(
    {"LECTURE_NOTE", "LAB_MANUAL", "PAST_PAPER"}
)

DEFAULT_SUBJECTS: list[dict[str, str | None]] = [
    {"code": "CSE-101", "name": "Programming Fundamentals", "department_code": "CSE"},
    {"code": "CSE-201", "name": "Data Structures & Algorithms", "department_code": "CSE"},
    {"code": "CSE-205", "name": "Object-Oriented Programming", "department_code": "CSE"},
    {"code": "CSE-301", "name": "Machine Learning", "department_code": "CSE"},
    {"code": "CSE-305", "name": "Database Management Systems", "department_code": "CSE"},
    {"code": "CSE-311", "name": "Operating Systems", "department_code": "CSE"},
    {"code": "CSE-402", "name": "Computer Networks", "department_code": "CSE"},
    {"code": "CSE-495", "name": "Undergraduate Thesis / Capstone", "department_code": "CSE"},
    {"code": "EEE-101", "name": "Electrical Circuits", "department_code": "EEE"},
    {"code": "EEE-201", "name": "Digital Logic Design", "department_code": "EEE"},
    {"code": "EEE-301", "name": "Signals & Systems", "department_code": "EEE"},
    {"code": "BBA-101", "name": "Principles of Management", "department_code": "BBA"},
    {"code": "BBA-201", "name": "Financial Accounting", "department_code": "BBA"},
    {"code": "BBA-301", "name": "Marketing Management", "department_code": "BBA"},
    {"code": "ENG-101", "name": "Academic English & Composition", "department_code": "ENG"},
    {"code": "MAT-101", "name": "Calculus & Linear Algebra", "department_code": None},
    {"code": "MAT-201", "name": "Discrete Mathematics", "department_code": None},
    {"code": "PHY-101", "name": "Engineering Physics", "department_code": None},
    {"code": "STA-201", "name": "Probability & Statistics", "department_code": None},
]

_HEADER_BEARING_FIELDS = frozenset(
    {
        "title_en",
        "title_bn",
        "category_id",
        "department_id",
        "course_code",
        "document_kind",
        "effective_from",
    }
)


def _slugify_filename(title: str, suffix: str) -> str:
    """Create a clean, readable download filename from title_en + extension (P-017)."""
    ascii_clean = re.sub(r"[^A-Za-z0-9]+", "-", (title or "").strip()).strip("-").lower()
    stem = ascii_clean[:72] if ascii_clean else "document"
    return f"{stem}{suffix}"


def _doc_out(row: asyncpg.Record) -> DocumentOut:
    data = dict(row)
    ocr_meta = data.get("ocr_metadata")
    if isinstance(ocr_meta, str):
        try:
            ocr_meta = json.loads(ocr_meta)
        except json.JSONDecodeError:
            ocr_meta = {}
    data["ocr_metadata"] = ocr_meta if isinstance(ocr_meta, dict) else {}
    data["tags"] = list(data.get("tags") or [])
    return DocumentOut(**data)


def _parse_tags(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    items: list[str]
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            items = [str(x) for x in parsed] if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            items = text.split(",")
    else:
        items = text.split(",")
    cleaned = [item.strip().lower()[:32] for item in items if item and item.strip()]
    return list(dict.fromkeys(cleaned))[:10]


def _render_preview_jpeg(source: bytes | Path, file_type: str, page: int = 1) -> bytes:
    """Convert HEIC/TIFF/other images into a browser-renderable RGB JPEG preview (P-038)."""
    if file_type == "IMAGE_HEIC":
        import pillow_heif  # type: ignore

        pillow_heif.register_heif_opener()

    from PIL import Image, ImageOps, ImageSequence  # type: ignore

    opened = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    with Image.open(opened) as img:
        frames = list(ImageSequence.Iterator(img))
        idx = max(0, min(len(frames) - 1, page - 1))
        frame = ImageOps.exif_transpose(frames[idx].copy())
        if frame.mode != "RGB":
            frame = frame.convert("RGB")
        if max(frame.size) > 2000:
            scale = 2000 / max(frame.size)
            frame = frame.resize(
                (max(1, int(frame.width * scale)), max(1, int(frame.height * scale))),
                Image.LANCZOS,
            )
        buf = io.BytesIO()
        frame.save(buf, format="JPEG", quality=88, optimize=True)
        return buf.getvalue()


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    category_id: UUID | None = Query(None),
    department_id: UUID | None = Query(None),
    status_filter: DocStatus | None = Query(None, alias="status"),
    document_kind: DocumentKind | None = Query(None),
    trust_level: TrustLevel | None = Query(None),
    review_status: ReviewStatus | None = Query(None),
    uploader_id: UUID | None = Query(None),
    mine_only: bool = Query(False),
    q: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[DocumentOut]:
    clauses = ["1 = 1"]
    args: list[Any] = []

    if user["role"] == "STUDENT":
        args.append(user["id"])
        clauses.append(
            f"((d.status = 'ACTIVE' AND d.review_status = 'APPROVED') OR d.uploaded_by = ${len(args)})"
        )

    if mine_only:
        args.append(user["id"])
        clauses.append(f"d.uploaded_by = ${len(args)}")
    if uploader_id is not None:
        args.append(uploader_id)
        clauses.append(f"d.uploaded_by = ${len(args)}")
    if category_id is not None:
        args.append(category_id)
        clauses.append(
            f"(d.category_id = ${len(args)} OR d.category_id IN "
            f"(SELECT id FROM categories WHERE parent_id = ${len(args)}))"
        )
    if department_id is not None:
        args.append(department_id)
        clauses.append(f"(d.department_id = ${len(args)} OR d.department_id IS NULL)")
    if status_filter is not None:
        args.append(status_filter)
        clauses.append(f"d.status = ${len(args)}::doc_status")
    if document_kind is not None:
        args.append(document_kind)
        clauses.append(f"d.document_kind = ${len(args)}::document_kind")
    if trust_level is not None:
        args.append(trust_level)
        clauses.append(f"d.trust_level = ${len(args)}::trust_level")
    if review_status is not None:
        args.append(review_status)
        clauses.append(f"d.review_status = ${len(args)}::review_status")
    if q and q.strip():
        args.append(f"%{escape_ilike(q.strip())}%")
        clauses.append(
            f"(d.title_en ILIKE ${len(args)} ESCAPE '\\' "
            f"OR d.title_bn ILIKE ${len(args)} ESCAPE '\\' "
            f"OR d.course_code ILIKE ${len(args)} ESCAPE '\\')"
        )

    args.extend([limit, offset])
    sql = (
        f"{DOC_SELECT} WHERE {' AND '.join(clauses)} "
        f"ORDER BY d.created_at DESC LIMIT ${len(args) - 1} OFFSET ${len(args)}"
    )
    rows = await pool.fetch(sql, *args)
    return [_doc_out(r) for r in rows]


@router.post(
    "/analyze",
    response_model=DocumentAnalyzeOut,
    dependencies=[Depends(rate_limit("doc_analyze", max_requests=30, window_seconds=60))],
)
async def analyze_document(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentAnalyzeOut:
    """AI-assisted pre-upload analyzer suggesting titles, category, kind, dept, and tags."""
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=422, detail="The uploaded file is empty")
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413, detail=f"File exceeds the {settings.max_upload_mb} MB limit"
        )

    categories = [
        dict(r)
        for r in await pool.fetch(
            "SELECT id, parent_id, slug, name_en, name_bn, allowed_upload_roles "
            "FROM categories WHERE is_active ORDER BY display_order, name_en"
        )
    ]
    if user["role"] == "STUDENT":
        categories = [
            c
            for c in categories
            if "STUDENT" in [str(r) for r in (c.get("allowed_upload_roles") or [])]
        ]
    departments = [
        dict(r)
        for r in await pool.fetch("SELECT id, code, name_en FROM departments ORDER BY code")
    ]

    try:
        suggestion = await analyze_document_bytes(
            file.filename or "document",
            data,
            categories=categories,
            departments=departments,
            user_role=user["role"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if user["role"] == "STUDENT":
        if suggestion.get("document_kind") not in STUDENT_ALLOWED_KINDS:
            suggestion["document_kind"] = "LECTURE_NOTE"
        suggestion["effective_from"] = None
        suggestion["expires_at"] = None

    return DocumentAnalyzeOut(**suggestion)


@router.get("/subjects")
async def list_subjects(
    _user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> list[dict[str, str | None]]:
    """Return curated subjects merged with distinct course codes present in the archive."""
    by_code: dict[str, dict[str, str | None]] = {
        s["code"].upper(): dict(s) for s in DEFAULT_SUBJECTS if s["code"]
    }
    rows = await pool.fetch(
        """
        SELECT DISTINCT d.course_code, dep.code AS department_code
        FROM documents d
        LEFT JOIN departments dep ON dep.id = d.department_id
        WHERE d.course_code IS NOT NULL
          AND TRIM(d.course_code) <> ''
          AND d.status = 'ACTIVE'
        ORDER BY d.course_code
        """
    )
    for row in rows:
        code = str(row["course_code"]).strip()
        key = code.upper()
        if key and key not in by_code:
            by_code[key] = {
                "code": code,
                "name": code,
                "department_code": row["department_code"],
            }
    return sorted(by_code.values(), key=lambda item: (item["code"] or "").upper())


@router.get("/open-gaps", response_model=list[OpenGapOut])
async def list_open_gaps_for_staff(
    _staff: dict[str, Any] = Depends(require_moderator),
    pool: asyncpg.Pool = Depends(get_pool),
    limit: int = Query(50, ge=1, le=200),
) -> list[OpenGapOut]:
    """Open knowledge gaps visible to Teachers, Staff, and Admins so they can fulfill them."""
    rows = await pool.fetch(
        """
        SELECT g.id, g.raw_query, g.translated_query_en, g.detected_language,
               g.category_id, c.name_en AS category_name,
               g.department_id, dep.code AS department_code,
               g.created_at,
               GREATEST(
                   1,
                   (SELECT COUNT(*) FROM knowledge_gap_watchers w WHERE w.gap_id = g.id)::int
               ) AS watcher_count
        FROM knowledge_gaps g
        LEFT JOIN categories c ON c.id = g.category_id
        LEFT JOIN departments dep ON dep.id = g.department_id
        WHERE g.status = 'OPEN'
        ORDER BY watcher_count DESC, g.created_at DESC
        LIMIT $1
        """,
        limit,
    )
    return [OpenGapOut(**dict(r)) for r in rows]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentOut:
    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if (
        user["role"] == "STUDENT"
        and str(row["uploaded_by"]) != str(user["id"])
        and (str(row["status"]) != "ACTIVE" or str(row["review_status"]) != "APPROVED")
    ):
        raise HTTPException(status_code=404, detail="Document not found")
    return _doc_out(row)


@router.post(
    "",
    response_model=DocumentUploadOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("doc_upload", max_requests=30, window_seconds=60))],
)
async def upload_document(
    file: UploadFile = File(...),
    title_en: str = Form(..., min_length=2, max_length=300),
    category_id: UUID = Form(...),
    document_kind: DocumentKind = Form("OTHER"),
    title_bn: str | None = Form(None, max_length=300),
    department_id: UUID | None = Form(None),
    target_batch: str = Form("ALL", max_length=50),
    target_semester: int | None = Form(None, ge=1, le=12),
    course_code: str | None = Form(None, max_length=30),
    effective_from: date | None = Form(None),
    expires_at: date | None = Form(None),
    supersedes_doc_id: UUID | None = Form(None),
    fulfills_gap_id: UUID | None = Form(None),
    extraction_mode: ExtractionMode = Form("standard"),
    tags: str | None = Form(None, max_length=500),
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentUploadOut:
    """
    Upload and categorize a document (all 4 roles supported).

    Trust & Moderation boundary:
      * ADMIN / TEACHER / STAFF -> OFFICIAL + APPROVED immediately (within allowed categories)
      * STUDENT in student-enabled category (e.g. Study Hub) -> COMMUNITY + APPROVED
      * STUDENT in official category -> OFFICIAL + PENDING_REVIEW (awaits Staff/Teacher/Admin approval)
    """
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=422, detail="The uploaded file is empty")
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds the {settings.max_upload_mb} MB limit",
        )

    # P-015: offload CPU-heavy magic/zip inspection & hashing off the event loop
    sniffed, content_hash = await asyncio.to_thread(
        lambda: (
            sniff_file_type(file.filename or "", data, is_full=True),
            hashlib.sha256(data).hexdigest(),
        )
    )
    if not sniffed.ok:
        raise HTTPException(status_code=422, detail=sniffed.reason or "Unsupported file")

    category = await pool.fetchrow(
        "SELECT id, allowed_upload_roles FROM categories WHERE id = $1 AND is_active",
        category_id,
    )
    if category is None:
        raise HTTPException(status_code=422, detail="Unknown or inactive category")
    allowed_roles = [str(r) for r in (category["allowed_upload_roles"] or [])]

    role = user["role"]
    if role == "STUDENT":
        if supersedes_doc_id is not None:
            raise HTTPException(
                status_code=403,
                detail="Students cannot supersede official documents directly",
            )
        if "STUDENT" not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="Students can only upload study notes into Study Hub note categories",
            )
        if document_kind not in STUDENT_ALLOWED_KINDS:
            raise HTTPException(
                status_code=403,
                detail="Students can only upload study notes (Lecture Notes, Lab Guides, or Past Papers)",
            )
        if not course_code or not course_code.strip():
            raise HTTPException(
                status_code=422,
                detail="Please select or enter a subject/course for your study note",
            )
        trust_level: TrustLevel = "COMMUNITY"
        review_status: ReviewStatus = "PENDING_REVIEW"
    else:
        if role != "ADMIN" and role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Your role ({role}) cannot upload into this category",
            )
        trust_level = "OFFICIAL"
        review_status = "APPROVED"

    if department_id is not None:
        dept_ok = await pool.fetchval(
            "SELECT 1 FROM departments WHERE id = $1", department_id
        )
        if not dept_ok:
            raise HTTPException(status_code=422, detail="Unknown department")

    # P-013: Strictly enforce supersede authorization (ADMIN, owner, or category-authorized role)
    if supersedes_doc_id is not None:
        old_doc = await pool.fetchrow(
            """
            SELECT d.id, d.uploaded_by, d.category_id, d.department_id,
                   c.allowed_upload_roles
            FROM documents d
            JOIN categories c ON c.id = d.category_id
            WHERE d.id = $1
            """,
            supersedes_doc_id,
        )
        if old_doc is None:
            raise HTTPException(status_code=422, detail="Document to supersede was not found")
        if role != "ADMIN":
            old_allowed = [str(r) for r in (old_doc["allowed_upload_roles"] or [])]
            is_owner = str(old_doc["uploaded_by"]) == str(user["id"])
            can_upload_old_cat = role in old_allowed
            same_dept = (
                old_doc["department_id"] is None
                or user.get("department_id") is None
                or str(old_doc["department_id"]) == str(user.get("department_id"))
            )
            if not is_owner and not (can_upload_old_cat and same_dept):
                raise HTTPException(
                    status_code=403,
                    detail="You are not authorized to supersede that document",
                )

    if document_kind not in VALID_DOCUMENT_KIND_IDS:
        raise HTTPException(status_code=422, detail="Invalid document_kind")

    effective_gap_id: UUID | None = None
    if fulfills_gap_id is not None and role != "STUDENT":
        gap_exists = await pool.fetchval(
            "SELECT 1 FROM knowledge_gaps WHERE id = $1", fulfills_gap_id
        )
        if gap_exists:
            effective_gap_id = fulfills_gap_id

    duplicate = await pool.fetchrow(
        """
        SELECT id, title_en, status, review_status, uploaded_by
        FROM documents
        WHERE content_hash = $1 AND status IN ('PROCESSING', 'ACTIVE')
        """,
        content_hash,
    )
    if duplicate is not None:
        # P-014: Do not leak titles/UUIDs of non-visible documents to students.
        can_see = (
            role != "STUDENT"
            or str(duplicate["uploaded_by"]) == str(user["id"])
            or (
                str(duplicate["status"]) == "ACTIVE"
                and str(duplicate["review_status"]) == "APPROVED"
            )
        )
        detail = (
            f"This file already exists as '{duplicate['title_en']}' ({duplicate['id']})"
            if can_see
            else "This file has already been submitted to the archive."
        )
        raise HTTPException(status_code=409, detail=detail)

    parsed_tags = _parse_tags(tags)
    doc_id = uuid4()
    storage_key = f"{doc_id}/original{sniffed.extension}"
    try:
        # P-015: off-loop / cloud-aware save (local disk, Neon Postgres, or R2/S3)
        await storage.asave(storage_key, data)
    except StorageError as exc:
        raise HTTPException(status_code=500, detail=f"Could not store file: {exc}") from exc

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                # P-021: keep effective_from NULL when unspecified instead of faking CURRENT_DATE
                await conn.execute(
                    """
                    INSERT INTO documents (
                        id, title_en, title_bn, category_id, department_id, uploaded_by,
                        uploader_role, file_type, file_url, file_size_bytes, content_hash,
                        target_batch, target_semester, course_code,
                        document_kind, trust_level, review_status, extraction_mode, tags,
                        status, supersedes_doc_id, fulfills_gap_id, effective_from, expires_at
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7::user_role, $8::file_format, $9, $10, $11,
                        $12, $13, $14,
                        $15::document_kind, $16::trust_level, $17::review_status, $18, $19::text[],
                        'PROCESSING', $20, $21, $22, $23
                    )
                    """,
                    doc_id,
                    title_en.strip(),
                    title_bn.strip() if title_bn else None,
                    category_id,
                    department_id,
                    user["id"],
                    role,
                    sniffed.file_type,
                    storage_key,
                    len(data),
                    content_hash,
                    target_batch.strip() or "ALL",
                    target_semester,
                    course_code.strip() if course_code else None,
                    document_kind,
                    trust_level,
                    review_status,
                    extraction_mode,
                    parsed_tags,
                    supersedes_doc_id,
                    effective_gap_id,
                    effective_from,
                    expires_at,
                )

                job_id = await conn.fetchval(
                    "INSERT INTO ingest_jobs (document_id, status) VALUES ($1, 'QUEUED') RETURNING id",
                    doc_id,
                )
                if supersedes_doc_id is not None:
                    await write_audit_log(
                        conn,
                        actor=user,
                        action="document.upload_supersede",
                        entity_type="document",
                        entity_id=doc_id,
                        metadata={"supersedes_doc_id": supersedes_doc_id},
                    )
    except Exception as exc:
        try:
            await storage.adelete(storage_key)
        except StorageError:
            pass
        if isinstance(exc, asyncpg.UniqueViolationError):
            raise HTTPException(status_code=409, detail="This file was already uploaded") from exc
        raise

    wake_worker()

    if review_status == "PENDING_REVIEW":
        try:
            await notify_study_note_submitted(
                pool,
                document_id=doc_id,
                title_en=title_en.strip(),
                course_code=course_code.strip() if course_code else None,
                uploader_id=user["id"],
                uploader_name=str(user.get("full_name") or "A student"),
                department_id=department_id,
            )
        except Exception:  # noqa: BLE001 - best-effort notification
            pass

    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", doc_id)
    assert row is not None

    msg = (
        "Study note uploaded and processing in the background. It will appear in "
        "Study Hub search once a teacher, staff member, or admin approves it."
        if review_status == "PENDING_REVIEW"
        else "Upload accepted. Extraction runs in the background."
    )

    return DocumentUploadOut(
        document=_doc_out(row),
        job_id=job_id,
        message=msg,
    )


@router.get("/{document_id}/status", response_model=DocumentStatusOut)
async def document_status(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentStatusOut:
    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if (
        user["role"] == "STUDENT"
        and str(row["uploaded_by"]) != str(user["id"])
        and (str(row["status"]) != "ACTIVE" or str(row["review_status"]) != "APPROVED")
    ):
        raise HTTPException(status_code=404, detail="Document not found")

    job_row = await pool.fetchrow(
        f"{JOB_SELECT} WHERE document_id = $1 ORDER BY created_at DESC LIMIT 1",
        document_id,
    )
    job = JobOut(**dict(job_row)) if job_row else None
    return DocumentStatusOut(document=_doc_out(row), job=job)


@router.get("/{document_id}/file")
async def download_document(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_file_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> Response:
    row = await pool.fetchrow(
        """
        SELECT file_url, file_type, title_en, status, review_status, uploaded_by
        FROM documents WHERE id = $1
        """,
        document_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")

    if (
        user["role"] == "STUDENT"
        and str(row["uploaded_by"]) != str(user["id"])
        and (str(row["status"]) != "ACTIVE" or str(row["review_status"]) != "APPROVED")
    ):
        raise HTTPException(status_code=404, detail="Document not found")

    file_type = str(row["file_type"])
    media_type = MEDIA_TYPES.get(file_type, "application/octet-stream")
    inline = file_type in _INLINE_TYPES
    suffix = Path(str(row["file_url"])).suffix
    download_name = _slugify_filename(str(row["title_en"]), suffix)

    presigned = await storage.apresigned_url(
        row["file_url"],
        expires_in=300,
        filename=download_name,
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

    if storage.backend == "local":
        try:
            path = await asyncio.to_thread(storage.path, row["file_url"])
        except StorageError as exc:
            raise HTTPException(status_code=404, detail="Stored file is missing") from exc
        return FileResponse(
            path=path,
            media_type=media_type,
            filename=download_name,
            content_disposition_type="inline" if inline else "attachment",
            headers=headers,
        )

    try:
        data = await storage.aread(row["file_url"])
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored file is missing") from exc
    disp = "inline" if inline else "attachment"
    headers["Content-Disposition"] = f'{disp}; filename="{download_name}"'
    return Response(content=data, media_type=media_type, headers=headers)


@router.get("/{document_id}/preview")
async def preview_document_image(
    document_id: UUID,
    page: int = Query(1, ge=1, le=200),
    user: dict[str, Any] = Depends(get_file_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> Response:
    """Serve browser-renderable JPEG preview for HEIC / TIFF / image citations (P-038)."""
    row = await pool.fetchrow(
        """
        SELECT file_url, file_type, status, review_status, uploaded_by
        FROM documents WHERE id = $1
        """,
        document_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if (
        user["role"] == "STUDENT"
        and str(row["uploaded_by"]) != str(user["id"])
        and (str(row["status"]) != "ACTIVE" or str(row["review_status"]) != "APPROVED")
    ):
        raise HTTPException(status_code=404, detail="Document not found")

    file_type = str(row["file_type"])
    if not file_type.startswith("IMAGE_"):
        raise HTTPException(status_code=422, detail="Image preview only available for image files")

    try:
        raw = await storage.aread(row["file_url"])
        jpeg = await asyncio.to_thread(_render_preview_jpeg, raw, file_type, page)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="Stored file is missing") from exc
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


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: UUID,
    payload: DocumentUpdate,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentOut:
    updates = payload.model_dump(exclude_unset=True)
    for field in _NON_NULL_DOC_FIELDS:
        if field in updates and updates[field] is None:
            raise HTTPException(status_code=422, detail=f"Field '{field}' cannot be null")

    async with pool.acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow(
                """
                SELECT id, uploaded_by, category_id, department_id,
                       trust_level, review_status
                FROM documents WHERE id = $1 FOR UPDATE
                """,
                document_id,
            )
            if existing is None:
                raise HTTPException(status_code=404, detail="Document not found")
            if user["role"] != "ADMIN" and str(existing["uploaded_by"]) != str(user["id"]):
                raise HTTPException(status_code=403, detail="You can only edit your own documents")

            # P-025: Students cannot silently mutate already-approved OFFICIAL documents.
            if (
                user["role"] == "STUDENT"
                and str(existing["trust_level"]) == "OFFICIAL"
                and str(existing["review_status"]) == "APPROVED"
            ):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "This submission is already approved as an official document. "
                        "Ask a teacher, staff member, or admin to update it."
                    ),
                )

            if not updates:
                row = await conn.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
                assert row is not None
                return _doc_out(row)

            # Enforce category RBAC & existence when recategorizing
            if "category_id" in updates and updates["category_id"] != existing["category_id"]:
                cat = await conn.fetchrow(
                    "SELECT id, allowed_upload_roles FROM categories WHERE id = $1 AND is_active",
                    updates["category_id"],
                )
                if cat is None:
                    raise HTTPException(status_code=422, detail="Unknown or inactive category")
                allowed = [str(r) for r in (cat["allowed_upload_roles"] or [])]
                if user["role"] != "ADMIN" and user["role"] not in allowed:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Your role ({user['role']}) cannot move documents into this category",
                    )

            if "department_id" in updates and updates["department_id"] is not None:
                dept_ok = await conn.fetchval(
                    "SELECT 1 FROM departments WHERE id = $1", updates["department_id"]
                )
                if not dept_ok:
                    raise HTTPException(status_code=422, detail="Unknown department")

            if user["role"] == "STUDENT":
                if (
                    "document_kind" in updates
                    and updates["document_kind"] not in STUDENT_ALLOWED_KINDS
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="Students can only categorize uploads as study notes (Lecture Notes, Lab Guides, or Past Papers)",
                    )
                if "course_code" in updates and not (updates["course_code"] or "").strip():
                    raise HTTPException(
                        status_code=422,
                        detail="Study notes must include a subject/course",
                    )

            assignments: list[str] = []
            args: list[Any] = []
            for field, value in updates.items():
                args.append(value)
                if field == "document_kind":
                    assignments.append(f"{field} = ${len(args)}::document_kind")
                elif field == "tags":
                    assignments.append(f"{field} = ${len(args)}::text[]")
                else:
                    assignments.append(f"{field} = ${len(args)}")

            args.append(document_id)
            await conn.execute(
                f"UPDATE documents SET {', '.join(assignments)} WHERE id = ${len(args)}",
                *args,
            )

            # Keep denormalized document_chunks columns in lockstep
            new_cat = updates.get("category_id", existing["category_id"])
            new_dept = (
                updates["department_id"]
                if "department_id" in updates
                else existing["department_id"]
            )
            if new_cat != existing["category_id"] or new_dept != existing["department_id"]:
                await conn.execute(
                    """
                    UPDATE document_chunks
                    SET category_id = $2, department_id = $3
                    WHERE document_id = $1
                    """,
                    document_id,
                    new_cat,
                    new_dept,
                )

            # P-025: Rewrite contextual `[...]` header on chunks immediately when metadata changes
            if any(f in _HEADER_BEARING_FIELDS for f in updates):
                meta_row = await conn.fetchrow(
                    """
                    SELECT d.title_en, d.title_bn, c.name_en AS category_name,
                           d.document_kind, dep.code AS department_code,
                           d.course_code, d.effective_from
                    FROM documents d
                    JOIN categories c ON c.id = d.category_id
                    LEFT JOIN departments dep ON dep.id = d.department_id
                    WHERE d.id = $1
                    """,
                    document_id,
                )
                if meta_row is not None:
                    ctx = ChunkContext(
                        title_en=meta_row["title_en"],
                        title_bn=meta_row["title_bn"],
                        category_name=meta_row["category_name"],
                        document_kind=str(meta_row["document_kind"] or "OTHER"),
                        department_code=meta_row["department_code"],
                        course_code=meta_row["course_code"],
                        effective_from=(
                            meta_row["effective_from"].isoformat()
                            if meta_row["effective_from"]
                            else None
                        ),
                    )
                    chunk_rows = await conn.fetch(
                        "SELECT id, page_number, section_title, content_markdown "
                        "FROM document_chunks WHERE document_id = $1",
                        document_id,
                    )
                    for crow in chunk_rows:
                        body = crow["content_markdown"]
                        if body.startswith("[") and "\n" in body:
                            first, rest = body.split("\n", 1)
                            if first.endswith("]"):
                                body = rest
                        new_header = ctx.header_line(
                            page_number=crow["page_number"],
                            section_title=crow["section_title"],
                        )
                        new_md = f"{new_header}\n{body}" if new_header else body
                        await conn.execute(
                            "UPDATE document_chunks SET content_markdown = $2 WHERE id = $1",
                            crow["id"],
                            new_md,
                        )

            affected_cats = list(dict.fromkeys([existing["category_id"], new_cat]))
            await conn.execute(
                "SELECT invalidate_query_cache($1::uuid[])", affected_cats
            )
            await write_audit_log(
                conn,
                actor=user,
                action="document.update",
                entity_type="document",
                entity_id=document_id,
                metadata={"fields": sorted(updates.keys())},
            )

    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
    assert row is not None
    return _doc_out(row)


@router.post("/{document_id}/retry", response_model=DocumentUploadOut)
async def retry_document(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentUploadOut:
    """Re-enqueue ingestion for a FAILED or ACTIVE (re-index) document (P-016)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                "SELECT id, uploaded_by, status FROM documents WHERE id = $1 FOR UPDATE",
                document_id,
            )
            if doc is None:
                raise HTTPException(status_code=404, detail="Document not found")
            if user["role"] != "ADMIN" and str(doc["uploaded_by"]) != str(user["id"]):
                raise HTTPException(
                    status_code=403, detail="You can only retry or re-index your own documents"
                )
            if str(doc["status"]) not in ("FAILED", "ACTIVE"):
                raise HTTPException(
                    status_code=409,
                    detail="Only failed or active documents can be re-indexed",
                )

            await conn.execute(
                "UPDATE documents SET status = 'PROCESSING', ingest_error = NULL WHERE id = $1",
                document_id,
            )
            job_id = await conn.fetchval(
                "INSERT INTO ingest_jobs (document_id, status) VALUES ($1, 'QUEUED') RETURNING id",
                document_id,
            )

    wake_worker()
    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
    assert row is not None
    return DocumentUploadOut(
        document=_doc_out(row),
        job_id=job_id,
        message="Document queued for re-indexing.",
    )


@router.post("/{document_id}/moderate", response_model=DocumentOut)
async def moderate_document(
    document_id: UUID,
    payload: DocumentModerationRequest,
    moderator: dict[str, Any] = Depends(require_moderator),
    pool: asyncpg.Pool = Depends(get_pool),
) -> DocumentOut:
    """Approve or reject a student submission targeting an official category (P-012 hardened)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                """
                SELECT d.id, d.title_en, d.category_id, d.department_id, d.uploaded_by,
                       d.uploader_role, d.review_status, d.status,
                       c.allowed_upload_roles
                FROM documents d
                JOIN categories c ON c.id = d.category_id
                WHERE d.id = $1 FOR UPDATE OF d
                """,
                document_id,
            )
            if doc is None:
                raise HTTPException(status_code=404, detail="Document not found")

            # P-012: Only PENDING_REVIEW or student-uploaded documents can be moderated.
            if (
                str(doc["review_status"]) != "PENDING_REVIEW"
                and str(doc["uploader_role"]) != "STUDENT"
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Only pending or student-submitted documents can be moderated",
                )

            # P-012: Forbid self-moderation.
            if str(doc["uploaded_by"]) == str(moderator["id"]):
                raise HTTPException(
                    status_code=403,
                    detail="You cannot moderate your own submission",
                )

            # P-012: Non-admins may only moderate categories their role is allowed to publish in.
            if moderator["role"] != "ADMIN":
                cat_roles = [str(r) for r in (doc["allowed_upload_roles"] or [])]
                if moderator["role"] not in cat_roles:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Your role ({moderator['role']}) cannot moderate documents in this category",
                    )

            new_status = str(doc["status"])
            if payload.decision == "REJECTED" and new_status == "ACTIVE":
                new_status = "ARCHIVED"
            elif payload.decision == "APPROVED" and new_status == "ARCHIVED":
                new_status = "ACTIVE"

            note = payload.review_note.strip() if payload.review_note else None
            await conn.execute(
                """
                UPDATE documents
                SET review_status = $2::review_status,
                    status = $3::doc_status,
                    reviewed_by = $4,
                    reviewed_at = NOW(),
                    review_note = $5
                WHERE id = $1
                """,
                document_id,
                payload.decision,
                new_status,
                moderator["id"],
                note,
            )
            await conn.execute(
                "SELECT invalidate_query_cache($1::uuid[])", [doc["category_id"]]
            )
            await write_audit_log(
                conn,
                actor=moderator,
                action=f"document.moderate_{payload.decision.lower()}",
                entity_type="document",
                entity_id=document_id,
                metadata={"review_note": note},
            )

    try:
        if doc["uploaded_by"] is not None:
            await notify_study_note_reviewed(
                pool,
                document_id=document_id,
                title_en=str(doc["title_en"]),
                uploader_id=doc["uploaded_by"],
                decision=payload.decision,
                reviewer_name=str(moderator.get("full_name") or "A moderator"),
                review_note=note,
            )
        if payload.decision == "APPROVED" and new_status == "ACTIVE":
            await auto_resolve_gaps_for_document(pool, document_id)
    except Exception:  # noqa: BLE001 - best-effort notification
        pass

    row = await pool.fetchrow(f"{DOC_SELECT} WHERE d.id = $1", document_id)
    assert row is not None
    return _doc_out(row)


@router.post("/{document_id}/archive", response_model=MessageOut)
async def archive_document(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT uploaded_by, category_id FROM documents WHERE id = $1 FOR UPDATE",
                document_id,
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Document not found")
            if user["role"] != "ADMIN" and str(row["uploaded_by"]) != str(user["id"]):
                raise HTTPException(
                    status_code=403, detail="You can only archive your own documents"
                )

            await conn.execute(
                "UPDATE documents SET status = 'ARCHIVED' WHERE id = $1", document_id
            )
            await conn.execute(
                "SELECT invalidate_query_cache($1::uuid[])", [row["category_id"]]
            )
            await write_audit_log(
                conn,
                actor=user,
                action="document.archive",
                entity_type="document",
                entity_id=document_id,
            )
    return MessageOut(message="Document archived")


@router.post("/{document_id}/restore", response_model=MessageOut)
async def restore_document(
    document_id: UUID,
    admin: dict[str, Any] = Depends(require_admin),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Restore an ARCHIVED document; also approves if previously REJECTED (P-016)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE documents
                SET status = 'ACTIVE',
                    review_status = CASE
                        WHEN review_status = 'REJECTED' THEN 'APPROVED'::review_status
                        ELSE review_status
                    END
                WHERE id = $1 AND status = 'ARCHIVED'
                RETURNING category_id, review_status
                """,
                document_id,
            )
            if row is None:
                raise HTTPException(status_code=409, detail="Document is not archived")
            await conn.execute(
                "SELECT invalidate_query_cache($1::uuid[])", [row["category_id"]]
            )
            await write_audit_log(
                conn,
                actor=admin,
                action="document.restore",
                entity_type="document",
                entity_id=document_id,
                metadata={"review_status": str(row["review_status"])},
            )
    return MessageOut(message="Document restored")


@router.delete("/{document_id}", response_model=MessageOut)
async def delete_document(
    document_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT file_url, category_id, uploaded_by, title_en FROM documents WHERE id = $1 FOR UPDATE",
                document_id,
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Document not found")
            if user["role"] != "ADMIN" and str(row["uploaded_by"]) != str(user["id"]):
                raise HTTPException(
                    status_code=403, detail="Only admins or the uploader can delete this document"
                )

            await conn.execute("DELETE FROM documents WHERE id = $1", document_id)
            await conn.execute(
                "SELECT invalidate_query_cache($1::uuid[])", [row["category_id"]]
            )
            await write_audit_log(
                conn,
                actor=user,
                action="document.delete",
                entity_type="document",
                entity_id=document_id,
                metadata={"title_en": row["title_en"]},
            )

    try:
        await storage.adelete(row["file_url"])
    except StorageError:
        pass

    return MessageOut(message="Document deleted")
