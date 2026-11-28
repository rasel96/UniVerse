"""
Security, RBAC, RAG, and Ingestion regression tests covering P-001 through P-043.

All tests run hermetically (no live Postgres or external LLM API required).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import fitz
import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import deps, embedding  # noqa: E402
from app.ingestion.detect import sniff_file_type  # noqa: E402
from app.ingestion.extract import extract_pdf, render_pdf_page_png  # noqa: E402
from app.ingestion.normalize import normalize_markdown  # noqa: E402
from app.ingestion.script_health import assess_text_health  # noqa: E402
from app.rag import llm as rag_llm  # noqa: E402
from app.rag.rerank import _rerank_passage  # noqa: E402
from app.rag.search import Hit  # noqa: E402
from app.routers import documents as docs_router  # noqa: E402
from app.security import create_access_token  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers for FastAPI dependency-overridden RBAC tests
# ---------------------------------------------------------------------------

class _FakeTx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_: Any) -> None:
        return None


class _FakeConn:
    def __init__(self, *, fetchrow_map: list[dict[str, Any] | None]) -> None:
        self._fetchrows = list(fetchrow_map)
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    async def fetchrow(self, _sql: str, *_: Any) -> dict[str, Any] | None:
        return self._fetchrows.pop(0) if self._fetchrows else None

    async def fetchval(self, _sql: str, *_: Any) -> Any:
        return None

    async def fetch(self, _sql: str, *_: Any) -> list[dict[str, Any]]:
        return []

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        return "UPDATE 1"


class _FakeAcquire:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *_: Any) -> None:
        return None


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self._conn)

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        return await self._conn.fetchrow(sql, *args)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        return await self._conn.fetchval(sql, *args)

    async def execute(self, sql: str, *args: Any) -> str:
        return await self._conn.execute(sql, *args)


def _make_docs_app(user: dict[str, Any], pool: _FakePool) -> TestClient:
    app = FastAPI()
    app.include_router(docs_router.router)
    app.dependency_overrides[deps.get_active_user] = lambda: user
    app.dependency_overrides[deps.get_pool] = lambda: pool
    return TestClient(app)


# ---------------------------------------------------------------------------
# P-001: Reranker strips contextual [...] header & preserves body
# ---------------------------------------------------------------------------

def test_p001_rerank_passage_strips_bracket_header_and_preserves_body() -> None:
    long_header = (
        "[Whatsapp Image 2026 11 15 At 8.24.43 Am | Notice | Category: Exam Schedule | "
        "Course: IMAGE-2026 | Effective: 2026-11-28 | Page 1]"
    )
    body = "হল ফি ৫০০ টাকা এবং সেমিস্টার ফি ১০০ টাকা নির্ধারণ করা হয়েছে।"
    hit = Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en="Hall Fee Notice",
        title_bn=None,
        file_url="local/test.jpg",
        file_type="IMAGE_JPG",
        page_number=1,
        section_title="Hall Fees",
        content=f"{long_header}\n{body}",
        score=0.5,
        dense_score=0.7,
        effective_from="2026-04-21",
    )
    passage = _rerank_passage(hit, max_chars=1200)
    assert "Course: IMAGE-2026" not in passage
    assert "Hall Fee Notice" in passage
    assert "হল ফি ৫০০ টাকা" in passage


# ---------------------------------------------------------------------------
# P-004: Trusted-proxy X-Forwarded-For enforcement
# ---------------------------------------------------------------------------

def test_p004_client_ip_ignores_spoofed_xff_from_untrusted_peer() -> None:
    untrusted_req = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.55"),
        headers={"x-forwarded-for": "198.51.100.7"},
    )
    assert deps._client_ip(untrusted_req) == "203.0.113.55"

    trusted_req = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.7, 127.0.0.1"},
    )
    assert deps._client_ip(trusted_req) == "198.51.100.7"


# ---------------------------------------------------------------------------
# P-006: Shared query embedding LRU cache across embed_query & embed_queries
# ---------------------------------------------------------------------------

def test_p006_shared_query_embedding_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_embed_sync(
        texts: list[str], *, query: bool, batch_size: int = 16
    ) -> list[list[float]]:
        calls.append(list(texts))
        return [[0.25] * 8 for _ in texts]

    embedding._query_cache.clear()
    monkeypatch.setattr(embedding, "_embed_sync", fake_embed_sync)

    v1 = embedding.embed_query("CSE 301 exam room")
    batch = embedding._embed_queries_sync(["CSE 301 exam room", "library hours"])
    assert len(calls) == 2
    assert calls[1] == ["library hours"]  # cached query was NOT re-encoded
    assert batch[0] == v1


# ---------------------------------------------------------------------------
# P-007: HTTP 400 response_format strip does not burn retries
# ---------------------------------------------------------------------------

def test_p007_complete_json_strips_response_format_without_burning_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_payloads: list[dict[str, Any]] = []

    class _FakeAsyncClient:
        async def post(
            self,
            url: str,
            *,
            json: dict[str, Any],
            headers: dict[str, str],
            timeout: Any = None,
        ) -> httpx.Response:
            seen_payloads.append(dict(json))
            req = httpx.Request("POST", f"https://tokenharbor.ai/v1{url}")
            if "response_format" in json:
                return httpx.Response(
                    400, json={"error": "response_format unsupported"}, request=req
                )
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"ok": true}'}}]},
                request=req,
            )

    monkeypatch.setattr(rag_llm, "configured", lambda: True)
    monkeypatch.setattr(rag_llm, "_get_client", lambda: _FakeAsyncClient())

    res = asyncio.run(
        rag_llm.complete(
            [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
            model="deepseek-v4.1-flash:free",
            response_format={"type": "json_object"},
        )
    )
    assert res.text == '{"ok": true}'
    assert len(seen_payloads) == 2
    assert "response_format" in seen_payloads[0]
    assert "response_format" not in seen_payloads[1]


# ---------------------------------------------------------------------------
# P-012: Moderation RBAC (no approved-official takedown, no self-mod, category scope)
# ---------------------------------------------------------------------------

def test_p012_moderation_rbac_blocks_invalid_transitions_and_self_mod() -> None:
    teacher_id = uuid4()
    other_id = uuid4()
    doc_id = uuid4()
    cat_id = uuid4()
    teacher = {"id": teacher_id, "role": "TEACHER", "status": "ACTIVE"}

    # 1. Cannot reject an already-approved official doc uploaded by staff
    conn1 = _FakeConn(
        fetchrow_map=[
            {
                "id": doc_id,
                "category_id": cat_id,
                "title_en": "Official Policy",
                "uploaded_by": other_id,
                "uploader_role": "STAFF",
                "review_status": "APPROVED",
                "trust_level": "OFFICIAL",
                "allowed_upload_roles": ["ADMIN", "TEACHER", "STAFF"],
            }
        ]
    )
    client1 = _make_docs_app(teacher, _FakePool(conn1))
    r1 = client1.post(f"/documents/{doc_id}/moderate", json={"decision": "REJECTED"})
    assert r1.status_code == 409

    # 2. Cannot self-moderate own pending upload
    conn2 = _FakeConn(
        fetchrow_map=[
            {
                "id": doc_id,
                "category_id": cat_id,
                "title_en": "Self Upload",
                "uploaded_by": teacher_id,
                "uploader_role": "STUDENT",
                "review_status": "PENDING_REVIEW",
                "trust_level": "OFFICIAL",
                "allowed_upload_roles": ["ADMIN", "TEACHER"],
            }
        ]
    )
    client2 = _make_docs_app(teacher, _FakePool(conn2))
    r2 = client2.post(f"/documents/{doc_id}/moderate", json={"decision": "APPROVED"})
    assert r2.status_code == 403

    # 3. Teacher cannot moderate a category where TEACHER is not in allowed_upload_roles
    conn3 = _FakeConn(
        fetchrow_map=[
            {
                "id": doc_id,
                "category_id": cat_id,
                "title_en": "Admin Finance Notice",
                "uploaded_by": other_id,
                "uploader_role": "STUDENT",
                "review_status": "PENDING_REVIEW",
                "trust_level": "OFFICIAL",
                "allowed_upload_roles": ["ADMIN", "STAFF"],
            }
        ]
    )
    client3 = _make_docs_app(teacher, _FakePool(conn3))
    r3 = client3.post(f"/documents/{doc_id}/moderate", json={"decision": "APPROVED"})
    assert r3.status_code == 403


# ---------------------------------------------------------------------------
# P-013: Supersedes RBAC prevents cross-category / unauthorized archival
# ---------------------------------------------------------------------------

def test_p013_upload_supersede_blocks_cross_category_and_other_owner() -> None:
    teacher_id = uuid4()
    other_id = uuid4()
    cat_a = uuid4()
    cat_b = uuid4()
    old_doc_id = uuid4()
    teacher = {"id": teacher_id, "role": "TEACHER", "status": "ACTIVE"}

    # Fetch order in upload_document: 1) target category, 2) superseded doc + its category roles
    conn = _FakeConn(
        fetchrow_map=[
            {"id": cat_a, "allowed_upload_roles": ["ADMIN", "TEACHER"]},
            {
                "id": old_doc_id,
                "uploaded_by": other_id,
                "category_id": cat_b,
                "department_id": None,
                "allowed_upload_roles": ["ADMIN", "STAFF"],
            },
        ]
    )
    client = _make_docs_app(teacher, _FakePool(conn))
    r = client.post(
        "/documents",
        data={
            "title_en": "Updated Schedule",
            "category_id": str(cat_a),
            "supersedes_doc_id": str(old_doc_id),
        },
        files={"file": ("sched.txt", b"Updated exam schedule text", "text/plain")},
    )
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# P-025: Student cannot silently mutate an approved OFFICIAL document
# ---------------------------------------------------------------------------

def test_p025_student_cannot_edit_approved_official_document() -> None:
    student_id = uuid4()
    doc_id = uuid4()
    student = {"id": student_id, "role": "STUDENT", "status": "ACTIVE"}
    conn = _FakeConn(
        fetchrow_map=[
            {
                "id": doc_id,
                "uploaded_by": student_id,
                "category_id": uuid4(),
                "department_id": None,
                "trust_level": "OFFICIAL",
                "review_status": "APPROVED",
            }
        ]
    )
    client = _make_docs_app(student, _FakePool(conn))
    r = client.patch(f"/documents/{doc_id}", json={"title_en": "Tampered Title"})
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# P-028: Deferred PDF page rendering keeps RAM bounded
# ---------------------------------------------------------------------------

def test_p028_extract_pdf_defers_visual_png_rendering() -> None:
    doc = fitz.open()
    page = doc.new_page(width=200, height=200)
    # Blank page with zero text triggers needs_vision
    page.draw_rect(fitz.Rect(20, 20, 180, 180))
    pdf_bytes = doc.tobytes()
    doc.close()

    pages = extract_pdf(pdf_bytes)
    assert len(pages) == 1
    assert pages[0].needs_vision is True
    assert pages[0].image_bytes is None
    assert pages[0].meta.get("render_from_pdf") is True

    png = render_pdf_page_png(pdf_bytes, 1, dpi=120)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")


# ---------------------------------------------------------------------------
# P-029 & P-034: Mixed Unicode+Bijoy and spurious CJK detection
# ---------------------------------------------------------------------------

def test_p029_p034_script_health_catches_mixed_bijoy_and_spurious_cjk() -> None:
    mixed = (
        "জামালপুর বিজ্ঞান ও প্রযুক্তি বিশ্ববিদ্যালয়\n"
        "evsjv‡`k wek¦we`¨vjq †bvwUk †evW© cix¶vi mgqm~wP 2026"
    )
    res_mixed = assess_text_health(mixed)
    assert not res_mixed.healthy
    assert res_mixed.is_bijoy

    cjk_noise = "大学通知 考试时间表 教室三零五 重要公告 请所有学生准时参加考试"
    res_cjk = assess_text_health(cjk_noise)
    assert not res_cjk.healthy
    assert res_cjk.reason == "spurious-cjk-ocr"


# ---------------------------------------------------------------------------
# P-030: Escaped pipes \| inside Markdown tables are preserved
# ---------------------------------------------------------------------------

def test_p030_normalize_markdown_preserves_escaped_pipes_in_tables() -> None:
    md = "| Expression | Result |\n| --- | --- |\n| A \\| B | True |\n"
    cleaned, _ = normalize_markdown(md)
    assert r"A \| B" in cleaned
    assert "| Expression | Result |" in cleaned


# ---------------------------------------------------------------------------
# P-033: BigTIFF, small invalid JSON, and high control-char rejection
# ---------------------------------------------------------------------------

def test_p033_sniffer_bigtiff_json_and_control_char_guards() -> None:
    assert sniff_file_type("scan.tif", b"II+\x00" + b"\x00" * 32).ok
    assert not sniff_file_type("broken.json", b"{not valid json}").ok
    assert sniff_file_type("good.json", b'{"fees": [100, 200]}').ok
    binary_trash = b"abc" + (b"\x01\x02\x03\x04" * 20)
    assert not sniff_file_type("bad.txt", binary_trash).ok


# ---------------------------------------------------------------------------
# P-043: JWT token_version revocation
# ---------------------------------------------------------------------------

def test_p043_jwt_token_version_revocation_rejects_stale_token() -> None:
    uid = uuid4()
    stale_token = create_access_token(subject=str(uid), extra={"role": "STUDENT", "tv": 1})
    conn = _FakeConn(
        fetchrow_map=[
            {
                "id": uid,
                "email": "student1@university.edu",
                "full_name": "Student One",
                "university_id": "STD-1",
                "role": "STUDENT",
                "status": "ACTIVE",
                "department_id": None,
                "department_code": None,
                "batch_session": None,
                "current_semester": None,
                "preferred_lang": "en",
                "token_version": 2,  # rotated after password change / logout-all
            }
        ]
    )
    req = SimpleNamespace(cookies={"access_token": stale_token}, headers={})
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(deps.get_current_user(req, _FakePool(conn)))
    assert exc_info.value.status_code == 401


def test_recency_and_catalog_routing_matches_natural_phrasings() -> None:
    from app.rag.graph import is_recency_query

    for q in [
        "what are the latest thing you have",
        "what's the latest update",
        "what do you have",
        "what documents do you have in the library",
        "show me everything you have",
        "anything new?",
        "ki ki ache?",
        "notun ki notice ache?",
        "তোমার কাছে কী কী আছে?",
        "নতুন কী আছে?",
    ]:
        assert is_recency_query(q), f"Expected recency/catalog route for {q!r}"

    for q in [
        "what is the latest CSE 301 exam room?",
        "what is the latest hall fee?",
        "where is the library?",
        "who is the dean of engineering?",
    ]:
        assert not is_recency_query(q), f"Should NOT force recency route for {q!r}"


def test_multiturn_followup_memory_and_prior_doc_selection() -> None:
    from app.rag.graph import detect_followup_transform, detect_prior_doc_selection

    # Natural Banglish/English follow-ups reuse all active conversation docs
    for q in [
        "in bangla please",
        "tomi amake details a information gula deo",
        "egula niye bistarito bolo",
        "give me full details about all of them",
        "sob gula explain koro",
    ]:
        ok, _lang = detect_followup_transform(q, has_prior_context=True)
        assert ok, f"Expected followup_transform for {q!r}"

    # Selecting a specific document by index or title from previous_docs
    d1, d2, d8 = uuid4(), uuid4(), uuid4()
    prior_docs = [
        {"index": 1, "document_id": d1, "page_number": 1, "title_en": "JSTU Hall Fee Notice (21 April 2026)", "title_bn": None},
        {"index": 2, "document_id": d2, "page_number": 1, "title_en": "Holiday Circular — Eid-ul-Fitr 2026", "title_bn": None},
        {"index": 8, "document_id": d8, "page_number": 1, "title_en": "Room Change Notice — CSE 301 Final Examination", "title_bn": None},
    ]
    assert detect_prior_doc_selection("tell me about #8", prior_docs) == d8
    assert detect_prior_doc_selection("1 number ta niye details dao", prior_docs) == d1
    assert detect_prior_doc_selection("eid holiday ta niye aro bolo", prior_docs) == d2
    # Plural "information gula" must NOT collapse to a single document
    assert detect_prior_doc_selection("tomi amake details a information gula deo", prior_docs) is None
    # Unrelated new topic must NOT latch onto prior docs
    assert detect_prior_doc_selection("where is the library silent zone?", prior_docs) is None


def test_general_chat_routing_allows_casual_chat_without_bypassing_university_rag() -> None:
    from app.rag.graph import is_general_chat

    # Casual / general / study chat -> live conversational LLM (0ms RAG, no gap)
    for q in [
        "ki obostha tomar",
        "how are you doing today?",
        "tell me a joke",
        "explain binary search simply",
        "my name is Rasel",
        "what is my name?",
        "write a short poem about rain",
        "i'm feeling stressed today",
    ]:
        assert is_general_chat(q), f"Expected general_chat for {q!r}"

    # University / institutional queries MUST stay on strict RAG (never hallucinate)
    for q in [
        "what is the CSE semester fee?",
        "What is the Wi-Fi password for the dormitory?",
        "CSE 301 exam room kothay?",
        "library opening hours",
        "Mirpur bus koto tay chole?",
        "when is Eid holiday?",
        "What's the latest update?",
        "JSTU hall fee koto?",
    ]:
        assert not is_general_chat(q), f"University query MUST stay on RAG: {q!r}"

    # Explicit scope filters always force document search
    assert not is_general_chat("ki obostha tomar", has_scope_filters=True)


def test_student_upload_restricted_to_study_notes_with_subject() -> None:
    student_id = uuid4()
    official_cat = uuid4()
    study_cat = uuid4()
    student = {"id": student_id, "role": "STUDENT", "status": "ACTIVE"}

    # 1. Official category -> 403
    conn1 = _FakeConn(
        fetchrow_map=[{"id": official_cat, "allowed_upload_roles": ["ADMIN", "TEACHER", "STAFF"]}]
    )
    c1 = _make_docs_app(student, _FakePool(conn1))
    r1 = c1.post(
        "/documents",
        data={
            "title_en": "Attempted Official Notice",
            "category_id": str(official_cat),
            "document_kind": "LECTURE_NOTE",
            "course_code": "CSE-301",
        },
        files={"file": ("note.txt", b"hello notes", "text/plain")},
    )
    assert r1.status_code == 403

    # 2. Non-note document_kind inside Study Hub -> 403
    conn2 = _FakeConn(
        fetchrow_map=[{"id": study_cat, "allowed_upload_roles": ["ADMIN", "TEACHER", "STAFF", "STUDENT"]}]
    )
    c2 = _make_docs_app(student, _FakePool(conn2))
    r2 = c2.post(
        "/documents",
        data={
            "title_en": "Fake Fee Policy",
            "category_id": str(study_cat),
            "document_kind": "FEE_POLICY",
            "course_code": "CSE-301",
        },
        files={"file": ("note.txt", b"hello notes", "text/plain")},
    )
    assert r2.status_code == 403

    # 3. Missing subject/course_code -> 422
    conn3 = _FakeConn(
        fetchrow_map=[{"id": study_cat, "allowed_upload_roles": ["ADMIN", "TEACHER", "STAFF", "STUDENT"]}]
    )
    c3 = _make_docs_app(student, _FakePool(conn3))
    r3 = c3.post(
        "/documents",
        data={
            "title_en": "Note Without Subject",
            "category_id": str(study_cat),
            "document_kind": "LECTURE_NOTE",
        },
        files={"file": ("note.txt", b"hello notes", "text/plain")},
    )
    assert r3.status_code == 422

    # 4. Student PATCH changing document_kind to OFFICIAL_NOTICE -> 403
    doc_id = uuid4()
    conn4 = _FakeConn(
        fetchrow_map=[
            {
                "id": doc_id,
                "uploaded_by": student_id,
                "category_id": study_cat,
                "department_id": None,
                "trust_level": "COMMUNITY",
                "review_status": "APPROVED",
            }
        ]
    )
    c4 = _make_docs_app(student, _FakePool(conn4))
    r4 = c4.patch(f"/documents/{doc_id}", json={"document_kind": "OFFICIAL_NOTICE"})
    assert r4.status_code == 403




