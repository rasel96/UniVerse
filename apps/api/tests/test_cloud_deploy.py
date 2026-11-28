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


def test_grade_node_no_rerank_enforces_cosine_floor_for_missing_topics() -> None:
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
