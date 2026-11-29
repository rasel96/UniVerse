"""
Tests for 100% Free-Tier Cloud Production Readiness:
  * Neon DSN channel_binding cleanup
  * Gemini & OpenAI-compatible zero-RAM API embedding backends
  * Fast no-reranker cosine floor (prevents missing topics from bypassing Knowledge Gaps)
  * Scoped read-only file tokens (valid on /file & /preview, rejected on normal API routes)
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import deps, embedding  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import clean_database_url  # noqa: E402
from app.rag import graph as rag_graph  # noqa: E402
from app.rag import smalltalk  # noqa: E402
from app.rag.search import Hit  # noqa: E402
from app.security import create_file_token  # noqa: E402


def test_clean_database_url_strips_neon_channel_binding_keeps_sslmode() -> None:
    neon = (
        "postgresql://user:pass@ep-cool-123-pooler.ap-southeast-1.aws.neon.tech/"
        "neondb?sslmode=require&channel_binding=require"
    )
    cleaned = clean_database_url(neon)
    assert "sslmode=require" in cleaned
    assert "channel_binding" not in cleaned
    assert cleaned.startswith("postgresql://user:pass@ep-cool-123-pooler")


def test_effective_direct_database_url_prefers_unpooled(monkeypatch) -> None:
    pooled = "postgresql://u:p@ep-abc-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    direct = "postgresql://u:p@ep-abc.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    monkeypatch.setattr(settings, "database_url", pooled)
    monkeypatch.setattr(settings, "database_url_unpooled", direct)
    assert settings.effective_direct_database_url == direct

    monkeypatch.setattr(settings, "database_url_unpooled", "")
    assert settings.effective_direct_database_url == pooled


def test_file_token_rejected_on_api_routes_and_accepted_for_file_routes() -> None:
    uid = uuid4()
    token = create_file_token(str(uid), tv=2, minutes=10)

    class _Pool:
        async def fetchrow(self, _sql: str, *_args: Any):
            return {
                "id": uid,
                "email": "student1@university.edu",
                "full_name": "Nusrat",
                "university_id": "CSE-2023-014",
                "role": "STUDENT",
                "status": "ACTIVE",
                "department_id": None,
                "department_code": "CSE",
                "department_name": "CSE",
                "batch_session": "2023-24",
                "current_semester": 5,
                "preferred_lang": "en",
                "email_verified": True,
                "token_version": 2,
                "created_at": None,
                "designation": None,
                "office_room": None,
                "consultation_hours": None,
                "availability_status": "AVAILABLE",
                "courses_taught": [],
                "bio": None,
            }

    # Regular API route MUST reject file-purpose tokens (401)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps._resolve_user_from_token(token, _Pool(), allow_file_purpose=False))  # type: ignore[arg-type]
    assert exc.value.status_code == 401

    # File download/preview route accepts it when token_version matches
    user = asyncio.run(deps._resolve_user_from_token(token, _Pool(), allow_file_purpose=True))  # type: ignore[arg-type]
    assert user["id"] == uid


def test_grade_node_no_rerank_enforces_cosine_floor_for_missing_topics(monkeypatch) -> None:
    monkeypatch.setattr(rag_graph, "active_embedding_backend", lambda: "fastembed")
    dummy_hit = Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en="Library Rules and Opening Hours",
        title_bn=None,
        file_url="abc/original.pdf",
        file_type="PDF",
        page_number=1,
        section_title=None,
        content="Central Library opening hours",
        score=0.01639,  # rank-1 RRF score even when unrelated!
        dense_score=0.31,
        reranked=False,
    )

    # Low cosine (0.31) MUST refuse -> no_evidence (triggers Knowledge Gap!)
    st_miss = asyncio.run(
        rag_graph.grade_node(
            {
                "route_mode": "standard",
                "hits": [dummy_hit],
                "top_score": 0.01639,
                "dense_top_score": 0.31,
                "dense_margin": 0.01,
                "title_matched": False,
            }
        )
    )
    assert st_miss["verdict"] == "no_evidence"

    # Strong cosine (0.64) MUST ground cleanly without needing slow CPU reranking!
    st_hit = asyncio.run(
        rag_graph.grade_node(
            {
                "route_mode": "standard",
                "hits": [dummy_hit],
                "top_score": 0.032,
                "dense_top_score": 0.64,
                "dense_margin": 0.12,
                "title_matched": False,
            }
        )
    )
    assert st_hit["verdict"] == "grounded"


def test_grade_node_gemini_no_rerank_rejects_unrelated_baseline_cosine(monkeypatch) -> None:
    """gemini-embedding-001 produces ~0.58-0.63 cosine even on unrelated notices."""
    monkeypatch.setattr(rag_graph, "active_embedding_backend", lambda: "gemini")
    dummy_hit = Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en="One-time and Semester Fee Notice",
        title_bn=None,
        file_url="fee/original.pdf",
        file_type="PDF",
        page_number=1,
        section_title=None,
        content="Semester fee payment account details",
        score=0.01639,
        dense_score=0.61,
        reranked=False,
    )

    st_unrelated = asyncio.run(
        rag_graph.grade_node(
            {
                "route_mode": "standard",
                "hits": [dummy_hit],
                "top_score": 0.01639,
                "dense_top_score": 0.61,
                "dense_margin": 0.02,
                "title_matched": False,
            }
        )
    )
    assert st_unrelated["verdict"] == "no_evidence"

    st_relevant = asyncio.run(
        rag_graph.grade_node(
            {
                "route_mode": "standard",
                "hits": [dummy_hit],
                "top_score": 0.032,
                "dense_top_score": 0.75,
                "dense_margin": 0.11,
                "title_matched": False,
            }
        )
    )
    assert st_relevant["verdict"] == "grounded"


def test_live_bst_datetime_short_circuit_and_event_guard() -> None:
    from datetime import datetime, timedelta, timezone

    fixed_bst = datetime(2026, 11, 28, 22, 35, tzinfo=timezone(timedelta(hours=6)))

    en_ans = smalltalk.reply_datetime("What time is it right now?", "en", now=fixed_bst)
    assert en_ans is not None
    assert "10:35 PM" in en_ans
    assert "Saturday, 28 November 2026" in en_ans

    banglish_ans = smalltalk.reply_datetime("ekhon koita baje?", "banglish", now=fixed_bst)
    assert banglish_ans is not None
    assert "10:35 PM" in banglish_ans
    assert "শনিবার" in banglish_ans

    bn_ans = smalltalk.reply_datetime("আজকে কত তারিখ?", "bn", now=fixed_bst)
    assert bn_ans is not None
    assert "২৮ নভেম্বর ২০২৬" in bn_ans

    ask_date_banglish = smalltalk.reply_datetime("Tomi ajker date jano na?", "banglish", now=fixed_bst)
    assert ask_date_banglish is not None
    assert "২৮ নভেম্বর ২০২৬" in ask_date_banglish

    # University event timing queries MUST NOT be hijacked by the live clock
    assert smalltalk.reply_datetime("CSE 301 exam time kobe?", "banglish", now=fixed_bst) is None
    assert smalltalk.reply_datetime("bus somoy koto?", "banglish", now=fixed_bst) is None
    assert smalltalk.reply_datetime("Klk 3rd year ar class ase ki", "banglish", now=fixed_bst) is None
    assert smalltalk.reply_datetime("What is the library closing time today?", "en", now=fixed_bst) is None


def test_real_student_banglish_routing_for_fail_recency_and_casual() -> None:
    # Failing a course / contacting staff MUST go to strict RAG (not general_chat)
    assert not rag_graph.is_general_chat("Ami fail korle ki hobe")
    assert not rag_graph.is_general_chat("Ami jodi course a fail kori ki hobe ai bisoy a ki tomar kace info ase")
    assert not rag_graph.is_general_chat("Kon staf k mdg dibo")
    # Casual greetings / name memory MUST stay in general_chat (no bogus PDF citations)
    assert rag_graph.is_general_chat("Hi Kemon aso")
    assert rag_graph.is_general_chat("Amar nam rasel")
    # Recency queries (including typos and 'kace' spelling) MUST route to recency
    assert rag_graph.is_recency_query("i mean tomar kace latest ki info ase")
    assert rag_graph.is_recency_query("what is the lates update you have")
    assert rag_graph.is_recency_query("New update")


def test_compose_node_injects_current_bst_datetime_into_prompts() -> None:
    st_chat = asyncio.run(
        rag_graph.compose_node(
            {
                "route_mode": "general_chat",
                "verdict": "conversational",
                "language": "en",
                "query": "Help me write a study plan starting today",
                "history": [],
            }
        )
    )
    assert "Bangladesh Standard Time, UTC+6" in st_chat["messages"][0]["content"]

    hit = Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en="Midterm Exam Notice",
        title_bn=None,
        file_url="exam/original.pdf",
        file_type="PDF",
        page_number=1,
        section_title=None,
        content="Midterm starts on 15 December 2026.",
        score=0.9,
        dense_score=0.85,
        reranked=True,
    )
    st_rag = asyncio.run(
        rag_graph.compose_node(
            {
                "route_mode": "standard",
                "verdict": "grounded",
                "language": "en",
                "query": "When is the midterm exam?",
                "hits": [hit],
                "history": [],
            }
        )
    )
    sys_prompt = st_rag["messages"][0]["content"]
    assert "Bangladesh Standard Time, UTC+6" in sys_prompt
    assert rag_graph.NO_EVIDENCE_SENTINEL in sys_prompt


def test_detect_llm_no_evidence_catches_sentinel_and_refusals() -> None:
    assert rag_graph.detect_llm_no_evidence(
        f"{rag_graph.NO_EVIDENCE_SENTINEL} This policy is not yet in the archive."
    )
    # Exact Bengali non-answer phrasing from production screenshot
    assert rag_graph.detect_llm_no_evidence(
        'আপনার প্রশ্নের সরাসরি উত্তর হলো: প্রদত্ত সোর্সগুলোতে "কোর্সে ফেল করলে কী হবে" '
        "— অর্থাৎ ফেল/প্রমোশন/রিটেক সংক্রান্ত কোনো নিয়ম বা নীতিমালা নেই। তাই এ বিষয়ে আমি "
        "নিশ্চিত কোনো তথ্য দিতে পারছি না।"
    )
    assert rag_graph.detect_llm_no_evidence(
        "The provided sources do not contain any policy about failing or retaking a course."
    )
    # Real grounded answer MUST NOT trigger false no_evidence
    assert not rag_graph.detect_llm_no_evidence(
        "সিএসই ৩০১ মিডটার্ম পরীক্ষা আগামী ১৫ ডিসেম্বর ২০২৬ সকাল ১০টায় কক্ষ ৩০৫-এ অনুষ্ঠিত হবে [1]।"
    )
    assert not rag_graph.detect_llm_no_evidence(
        "The semester fee is 15,000 BDT payable at Janata Bank Campus Branch [1]."
    )


def test_gemini_embedding_backend_normalizes_1024_dim_vectors(monkeypatch) -> None:
    raw_vec = [0.5] * settings.embedding_dim

    class _Resp:
        status_code = 200
        text = "ok"

        def json(self):
            return {"embeddings": [{"values": raw_vec}]}

    class _Client:
        def post(self, url, headers=None, json=None):
            assert ":batchEmbedContents" in url
            assert headers and "x-goog-api-key" in headers
            assert json["requests"][0]["outputDimensionality"] == settings.embedding_dim
            assert json["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
            return _Resp()

    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(embedding, "_get_http_client", lambda: _Client())

    vecs = embedding._embed_gemini(["What is the hall fee?"], query=True)
    assert len(vecs) == 1
    assert len(vecs[0]) == settings.embedding_dim
    # L2 normalized
    norm_sq = sum(v * v for v in vecs[0])
    assert abs(norm_sq - 1.0) < 1e-5


def test_extract_pdf_max_pages_and_batched_table_prose_extraction() -> None:
    import pymupdf

    from app.ingestion.extract import extract_pdf

    doc = pymupdf.open()
    try:
        for i in range(1, 5):
            page = doc.new_page()
            page.insert_text(
                (72, 72),
                f"University Notice Page {i}\nDepartment of Computer Science and Engineering.",
            )
            if i == 3:
                for y in (120, 150, 180, 210):
                    page.draw_line((60, y), (400, y))
                for x in (60, 200, 400):
                    page.draw_line((x, 120), (x, 210))
                page.insert_text((70, 140), "Item")
                page.insert_text((210, 140), "Fee")
                page.insert_text((70, 170), "Hall Fee")
                page.insert_text((210, 170), "5000 BDT")
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    # Pre-upload analyzer path: max_pages=1 only parses page 1
    preview = extract_pdf(pdf_bytes, max_pages=1)
    assert len(preview) == 1
    assert preview[0].page_number == 1
    assert "Page 1" in preview[0].markdown

    # Full batched extraction: preserves all 4 page numbers + Markdown table on page 3
    full = extract_pdf(pdf_bytes)
    assert [p.page_number for p in full] == [1, 2, 3, 4]
    assert "Page 1" in full[0].markdown
    assert "Page 4" in full[3].markdown
    assert "Hall Fee" in full[2].markdown
    assert "5000 BDT" in full[2].markdown
    assert full[2].has_tables


def test_pipeline_embed_batch_size_scales_for_cloud_api(monkeypatch) -> None:
    from app.ingestion import pipeline

    monkeypatch.setattr(pipeline, "embedding_backend", lambda: "gemini")
    assert pipeline._embed_batch_size() == 24

    monkeypatch.setattr(pipeline, "embedding_backend", lambda: "openai_compat")
    assert pipeline._embed_batch_size() == 24

    monkeypatch.setattr(pipeline, "embedding_backend", lambda: "fastembed")
    assert pipeline._embed_batch_size() == 4


def test_uploader_scoped_overview_routing_for_summary_queries() -> None:
    # Real user queries when scoped to Dr. Farhana Rahman's uploads
    assert rag_graph.is_uploader_overview_query(
        "Dr. Farhana mam ar upload kora documents ar summary amake deo",
        has_uploader_scope=True,
    )
    assert rag_graph.is_uploader_overview_query(
        "Ai upload niye ki jani tomi",
        has_uploader_scope=True,
    )
    assert rag_graph.is_uploader_overview_query(
        "What documents did she upload?",
        has_uploader_scope=True,
    )
    # Must NOT hijack specific missing policy questions even with uploader scope
    assert not rag_graph.is_uploader_overview_query(
        "Ami jodi course a fail kori ki hobe?",
        has_uploader_scope=True,
    )
    assert not rag_graph.is_uploader_overview_query(
        "What is the hostel WiFi password?",
        has_uploader_scope=True,
    )
    # Without uploader scope, must not fire uploader_overview
    assert not rag_graph.is_uploader_overview_query(
        "Ai upload niye ki jani tomi",
        has_uploader_scope=False,
    )


def test_match_uploader_in_profiles_and_named_refusal() -> None:
    from app.rag.search import match_uploader_in_profiles

    farhana_id = uuid4()
    kamal_id = uuid4()
    profiles = [
        {"id": farhana_id, "full_name": "Dr. Farhana Rahman", "role": "TEACHER"},
        {"id": kamal_id, "full_name": "Md. Kamal Hossain", "role": "STAFF"},
    ]

    # Matches real teacher by name in unscoped query
    uid, name, unmatched = match_uploader_in_profiles(
        "Dr. Farhana mam ar upload kora documents ar summary amake deo", profiles
    )
    assert uid == farhana_id
    assert name == "Dr. Farhana Rahman"
    assert unmatched is None

    # Matches staff by first name + sir
    uid2, name2, unmatched2 = match_uploader_in_profiles(
        "Kamal sir ki upload korse?", profiles
    )
    assert uid2 == kamal_id
    assert name2 == "Md. Kamal Hossain"
    assert unmatched2 is None

    # Unknown person ("Mr. Rahim upload summarry") returns unmatched="Mr. Rahim"
    uid3, name3, unmatched3 = match_uploader_in_profiles(
        "mr. Rahim upload summarry", profiles
    )
    assert uid3 is None
    assert name3 is None
    assert unmatched3 == "mr. Rahim"

    # Normal university fee query does NOT misfire
    assert match_uploader_in_profiles("semester fee bank account koto?", profiles) == (
        None,
        None,
        None,
    )

    # Named refusal includes exact person's name
    st = asyncio.run(
        rag_graph.refuse_node(
            {
                "language": "en",
                "route_mode": "uploader_missing",
                "missing_uploader_name": "Mr. Rahim",
            }
        )
    )
    assert "Mr. Rahim" in (st["refusal"] or "")
    assert st["citations"] == []

    # compose_node includes "Uploaded by:" in source block metadata
    hit = Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en="HAM10000 Project Proposal",
        title_bn=None,
        file_url="ham/original.pdf",
        file_type="PDF",
        page_number=1,
        section_title=None,
        content="Digital image processing filters on HAM10000.",
        score=1.0,
        dense_score=1.0,
        uploader_role="TEACHER",
        uploader_name="Dr. Farhana Rahman",
    )
    st_comp = asyncio.run(
        rag_graph.compose_node(
            {
                "route_mode": "uploader_overview",
                "verdict": "grounded",
                "language": "en",
                "query": "Dr. Farhana upload summary",
                "hits": [hit],
                "history": [],
            }
        )
    )
    assert "Uploaded by: Dr. Farhana Rahman" in st_comp["messages"][0]["content"]
