"""
AI-assisted pre-upload document analyzer & auto-categorizer.

Given raw uploaded file bytes + filename + active taxonomy & departments,
extracts a lightweight page-1 preview and asks TokenHarbor to suggest:
  * English & Bengali titles
  * Best Category (sub-category ID)
  * Document Kind (OFFICIAL_NOTICE, EXAM_SCHEDULE, FEE_POLICY, LECTURE_NOTE, ...)
  * Department (or University-wide)
  * Course code, semester, batch, effective_from, expires_at, tags
  * Recommended extraction mode (`standard` vs `accurate`)

Degrades cleanly to deterministic filename/keyword heuristics if TokenHarbor
is unconfigured or times out — upload is never blocked.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from datetime import date
from typing import Any

from app.ingestion.detect import IMAGE_FILE_TYPES, sniff_file_type
from app.ingestion.extract import extract, render_pdf_page_png
from app.ingestion.ocr import prepare_for_vision
from app.rag import llm

log = logging.getLogger(__name__)

DOCUMENT_KINDS: tuple[dict[str, str], ...] = (
    {
        "id": "OFFICIAL_NOTICE",
        "name_en": "Official Notice / Circular",
        "name_bn": "অফিশিয়াল নোটিশ / বিজ্ঞপ্তি",
        "description": "General notices, room changes, makeup classes, announcements.",
    },
    {
        "id": "EXAM_SCHEDULE",
        "name_en": "Exam Schedule / Seat Plan",
        "name_bn": "পরীক্ষার সময়সূচি / সিট প্ল্যান",
        "description": "Midterm/final timetables, exam rooms, and invigilation lists.",
    },
    {
        "id": "CLASS_ROUTINE",
        "name_en": "Class / Lab Routine",
        "name_bn": "ক্লাস ও ল্যাব রুটিন",
        "description": "Weekly class timetables and lab schedules.",
    },
    {
        "id": "SYLLABUS_CURRICULUM",
        "name_en": "Curriculum & Course Outline",
        "name_bn": "কারিকুলাম ও কোর্স আউটলাইন",
        "description": "Degree curricula, syllabi, prerequisites, credit rules.",
    },
    {
        "id": "FEE_POLICY",
        "name_en": "Fee Structure & Fine Policy",
        "name_bn": "ফি কাঠামো ও জরিমানা নীতি",
        "description": "Tuition, semester fees, payment deadlines, late fines.",
    },
    {
        "id": "SCHOLARSHIP_CIRCULAR",
        "name_en": "Scholarship & Waiver",
        "name_bn": "বৃত্তি ও টিউশন মওকুফ",
        "description": "Merit scholarships, stipends, and financial aid notices.",
    },
    {
        "id": "ADMIN_SOP",
        "name_en": "Administrative SOP / Rules",
        "name_bn": "প্রশাসনিক নিয়মাবলি / এসওপি",
        "description": "Transcripts, ID cards, medical leave, semester drop rules.",
    },
    {
        "id": "FORM_TEMPLATE",
        "name_en": "Application Form / Template",
        "name_bn": "আবেদন ফরম / টেমপ্লেট",
        "description": "Downloadable forms, payment slips, and request templates.",
    },
    {
        "id": "PAST_PAPER",
        "name_en": "Past Question Paper / Rubric",
        "name_bn": "পুরনো প্রশ্নপত্র ও রুব্রিক",
        "description": "Midterm/final past exams, grading rubrics, thesis guidelines.",
    },
    {
        "id": "LECTURE_NOTE",
        "name_en": "Lecture Notes & Slides",
        "name_bn": "লেকচার নোট ও স্লাইড",
        "description": "Course slides, topic summaries, and class study notes.",
    },
    {
        "id": "LAB_MANUAL",
        "name_en": "Lab Manual & Guide",
        "name_bn": "ল্যাব ম্যানুয়াল ও গাইড",
        "description": "Lab experiments, coding instructions, and assignment briefs.",
    },
    {
        "id": "CAMPUS_GUIDE",
        "name_en": "Campus Life & Facilities",
        "name_bn": "ক্যাম্পাস সুবিধা ও গাইড",
        "description": "Library rules, bus routes, hostel policies, holiday calendars.",
    },
    {
        "id": "OTHER",
        "name_en": "General Reference",
        "name_bn": "সাধারণ ডকুমেন্ট",
        "description": "Other academic or institutional reference documents.",
    },
)

VALID_DOCUMENT_KIND_IDS = frozenset(item["id"] for item in DOCUMENT_KINDS)

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,5})[\s-]?(\d{3,4})\b")
_NON_COURSE_PREFIXES = frozenset({
    "IMAGE", "IMG", "PHOTO", "PIC", "SCAN", "DOC", "DOCX", "PDF", "FILE",
    "PAGE", "SHOT", "VID", "VIDEO", "WA", "WHATSAPP", "DSC", "DCIM",
    "SCREEN", "NOTICE", "FORM", "MEMO", "YEAR", "BATCH", "SPRING", "FALL",
    "SUMMER", "AUTUMN", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL",
    "AUG", "SEP", "SEPT", "OCT", "NOV", "DEC", "AT", "AM", "PM", "UTC",
    "GMT", "REV", "VER", "ROOM", "HALL", "NO", "SL", "REF",
})
_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")

_KEYWORD_HINTS: tuple[tuple[str, str, str], ...] = (
    # (keyword, document_kind, category_slug)
    ("room change", "OFFICIAL_NOTICE", "room-change"),
    ("makeup", "OFFICIAL_NOTICE", "makeup-class"),
    ("exam schedule", "EXAM_SCHEDULE", "exam-schedule"),
    ("final exam", "EXAM_SCHEDULE", "exam-schedule"),
    ("routine", "CLASS_ROUTINE", "class-routine"),
    ("fee", "FEE_POLICY", "semester-fee"),
    ("fine", "FEE_POLICY", "fine-policy"),
    ("scholarship", "SCHOLARSHIP_CIRCULAR", "scholarship"),
    ("stipend", "SCHOLARSHIP_CIRCULAR", "scholarship"),
    ("transcript", "ADMIN_SOP", "transcript"),
    ("id card", "ADMIN_SOP", "id-card"),
    ("medical leave", "ADMIN_SOP", "medical-leave"),
    ("curriculum", "SYLLABUS_CURRICULUM", "new-curriculum"),
    ("syllabus", "SYLLABUS_CURRICULUM", "course-outline"),
    ("outline", "SYLLABUS_CURRICULUM", "course-outline"),
    ("prerequisite", "SYLLABUS_CURRICULUM", "prerequisites"),
    ("thesis", "PAST_PAPER", "thesis-guideline"),
    ("midterm", "PAST_PAPER", "midterm"),
    ("question", "PAST_PAPER", "final"),
    ("lecture", "LECTURE_NOTE", "lecture-notes"),
    ("slide", "LECTURE_NOTE", "lecture-notes"),
    ("notes", "LECTURE_NOTE", "lecture-notes"),
    ("lab", "LAB_MANUAL", "lab-guides"),
    ("library", "CAMPUS_GUIDE", "library"),
    ("bus", "CAMPUS_GUIDE", "transport"),
    ("transport", "CAMPUS_GUIDE", "transport"),
    ("hostel", "CAMPUS_GUIDE", "hostel"),
    ("holiday", "CAMPUS_GUIDE", "holiday"),
)


def _clean_title_from_filename(filename: str) -> str:
    stem = re.sub(r"\.[^.]+$", "", filename or "Untitled Document")
    stem = re.sub(r"[-_]+", " ", stem).strip()
    return stem.title() if stem else "Untitled Document"


def _heuristic_suggestion(
    filename: str,
    sample_text: str,
    file_type: str,
    *,
    categories: list[dict[str, Any]],
    departments: list[dict[str, Any]],
    needs_accurate: bool,
) -> dict[str, Any]:
    haystack = f"{filename} {sample_text[:1500]}".lower()
    by_slug = {c["slug"]: c["id"] for c in categories}
    by_dept = {d["code"].upper(): d["id"] for d in departments}

    kind = "LECTURE_NOTE" if file_type == "PPTX" else "OTHER"
    cat_id: str | None = None
    for needle, hint_kind, hint_slug in _KEYWORD_HINTS:
        if needle in haystack:
            kind = hint_kind
            if hint_slug in by_slug:
                cat_id = str(by_slug[hint_slug])
            break

    course_code: str | None = None
    dept_id: str | None = None
    for m in _COURSE_CODE_RE.finditer(f"{filename} {sample_text[:800]}".upper()):
        prefix, num_str = m.group(1), m.group(2)
        num = int(num_str)
        # Skip camera/WhatsApp/date tokens like IMAGE-2026, IMG-2025, PAGE-001
        if prefix in _NON_COURSE_PREFIXES or (2000 <= num <= 2049):
            continue
        course_code = f"{prefix}-{num_str}"
        if prefix in by_dept:
            dept_id = str(by_dept[prefix])
        break

    if dept_id is None:
        for code, did in by_dept.items():
            if re.search(rf"\b{re.escape(code)}\b", haystack.upper()):
                dept_id = str(did)
                break

    has_bn = bool(_BENGALI_RE.search(sample_text))
    tags: list[str] = []
    if course_code:
        tags.append(course_code.lower())
    if has_bn:
        tags.append("bengali")

    return {
        "title_en": _clean_title_from_filename(filename),
        "title_bn": None,
        "category_id": cat_id,
        "document_kind": kind,
        "department_id": dept_id,
        "course_code": course_code,
        "target_batch": "ALL",
        "target_semester": None,
        "effective_from": None,
        "expires_at": None,
        "tags": tags,
        "recommended_extraction_mode": "accurate" if needs_accurate else "standard",
        "detected_file_type": file_type,
        "source": "heuristic",
        "summary": "Suggested from filename and document preview.",
    }


def _safe_iso_date(val: Any) -> str | None:
    if not val or not isinstance(val, str):
        return None
    try:
        return date.fromisoformat(val.strip()[:10]).isoformat()
    except ValueError:
        return None


async def analyze_document_bytes(
    filename: str,
    data: bytes,
    *,
    categories: list[dict[str, Any]],
    departments: list[dict[str, Any]],
    user_role: str,
) -> dict[str, Any]:
    """Inspect uploaded bytes and suggest full categorization metadata."""
    sniffed = sniff_file_type(filename, data)
    if not sniffed.ok:
        raise ValueError(sniffed.reason or "Unsupported file")

    sample_text = ""
    sample_image: bytes | None = None
    needs_accurate = sniffed.file_type in IMAGE_FILE_TYPES

    try:
        pages = await asyncio.to_thread(
            extract,
            data,
            sniffed.file_type,
            dpi=150,
            extraction_mode="standard",
            max_pages=1,
        )
        if pages:
            first = pages[0]
            sample_text = (first.markdown or "")[:2400]
            if first.method == "pending-visual":
                needs_accurate = True
                if first.image_bytes is not None:
                    sample_image = first.image_bytes
                elif sniffed.file_type == "PDF":
                    sample_image = await asyncio.to_thread(
                        render_pdf_page_png, data, first.page_number, dpi=150
                    )
    except Exception as exc:  # noqa: BLE001
        log.debug("preview extraction skipped for %s: %s", filename, exc)

    base = _heuristic_suggestion(
        filename,
        sample_text,
        sniffed.file_type,
        categories=categories,
        departments=departments,
        needs_accurate=needs_accurate,
    )

    if not llm.available():
        return base

    # Build compact taxonomy reference for the classifier
    cat_lines = [
        f"- {c['slug']} ({c['name_en']} / {c['name_bn']})"
        for c in categories
        if c.get("parent_id") is not None
    ]
    dept_codes = [d["code"] for d in departments]
    kind_ids = sorted(VALID_DOCUMENT_KIND_IDS)

    system_prompt = (
        "You classify university documents for a Bangladeshi university knowledge hub.\n"
        "Return a single JSON object with keys:\n"
        "  title_en (string, concise official title in English),\n"
        "  title_bn (string or null, Bengali title if visible or clearly applicable),\n"
        "  category_slug (string or null, pick the SINGLE best slug from the list),\n"
        "  document_kind (one of the exact enum IDs),\n"
        "  department_code (string or null, pick from the list or null if university-wide),\n"
        "  course_code (string or null, e.g. 'CSE-301'),\n"
        "  target_batch (string, 'ALL' if general),\n"
        "  target_semester (int 1..12 or null),\n"
        "  effective_from (YYYY-MM-DD or null),\n"
        "  expires_at (YYYY-MM-DD or null),\n"
        "  tags (array of up to 5 short lowercase strings),\n"
        "  summary (1 short sentence describing what this document is).\n\n"
        f"Uploader role: {user_role}\n"
        f"Allowed document_kind values: {json.dumps(kind_ids)}\n"
        f"Allowed department_code values: {json.dumps(dept_codes)}\n"
        "Allowed category_slug values:\n" + "\n".join(cat_lines)
    )

    user_content: Any
    chosen_model: str | None = None
    if sample_text.strip():
        user_content = f"Filename: {filename}\nFile type: {sniffed.file_type}\n\nPreview:\n{sample_text}"
    elif sample_image:
        try:
            img_jpg, mime = await asyncio.to_thread(prepare_for_vision, sample_image, max_edge=1024)
            b64 = base64.b64encode(img_jpg).decode("ascii")
            chosen_model = None  # vision_model below
            user_content = [
                {"type": "text", "text": f"Filename: {filename}. Classify this university document image as a single compact JSON object."},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "low"}},
            ]
        except Exception:  # noqa: BLE001
            return base
    else:
        return base

    try:
        from app.config import settings

        raw = await llm.complete_json(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            model=settings.vision_model if isinstance(user_content, list) else chosen_model,
            max_tokens=1200,
            timeout=30.0,
        )
    except Exception as exc:  # noqa: BLE001
        log.info("AI auto-categorize skipped (%s); using heuristic", exc)
        return base

    by_slug = {c["slug"]: str(c["id"]) for c in categories}
    by_dept = {d["code"].upper(): str(d["id"]) for d in departments}

    slug = str(raw.get("category_slug") or "").strip().lower()
    dept_code = str(raw.get("department_code") or "").strip().upper()
    doc_kind = str(raw.get("document_kind") or "").strip().upper()
    sem = raw.get("target_semester")
    if not isinstance(sem, int) or not (1 <= sem <= 12):
        sem = None

    raw_tags = raw.get("tags")
    tags = (
        [str(t).strip().lower()[:32] for t in raw_tags if str(t).strip()][:6]
        if isinstance(raw_tags, list)
        else base["tags"]
    )

    return {
        "title_en": str(raw.get("title_en") or base["title_en"]).strip()[:300],
        "title_bn": str(raw["title_bn"]).strip()[:300] if raw.get("title_bn") else None,
        "category_id": by_slug.get(slug) or base["category_id"],
        "document_kind": doc_kind if doc_kind in VALID_DOCUMENT_KIND_IDS else base["document_kind"],
        "department_id": by_dept.get(dept_code) if dept_code else None,
        "course_code": str(raw["course_code"]).strip()[:30] if raw.get("course_code") else base["course_code"],
        "target_batch": str(raw.get("target_batch") or "ALL").strip()[:50] or "ALL",
        "target_semester": sem,
        "effective_from": _safe_iso_date(raw.get("effective_from")),
        "expires_at": _safe_iso_date(raw.get("expires_at")),
        "tags": tags,
        "recommended_extraction_mode": base["recommended_extraction_mode"],
        "detected_file_type": sniffed.file_type,
        "source": "ai",
        "summary": str(raw.get("summary") or base["summary"]).strip()[:240],
    }
