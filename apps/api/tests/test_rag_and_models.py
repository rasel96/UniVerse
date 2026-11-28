from __future__ import annotations

import json
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.config import Settings  # noqa: E402
from app.rag import llm  # noqa: E402
from app.rag.cache import cache_key  # noqa: E402
from app.rag.graph import (  # noqa: E402
    build_rerank_shortlist,
    detect_followup_transform,
    group_hits_by_page,
    is_recency_query,
)
from app.rag.language import detect_language  # noqa: E402
from app.rag.models import (  # noqa: E402
    allowed_models,
    default_model_id,
    fallback_chain,
    resolve_chat_model,
)
from app.rag.search import Hit  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Language detection (Regression guard for English -> Banglish false positives)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "query",
    [
        "What is the CSE semester fee?",
        "When is the class routine?",
        "Where do I get the admission form?",
        "Who is the CSE department teacher?",
        "What are the library opening hours?",
        "How many credits does the BSc CSE curriculum require?",
        "More than 30 days medical leave, who approves?",
        "Late fee policy for students from BBA department",
        "Show me the midterm exam result schedule",
    ],
)
def test_english_university_questions_stay_english(query: str) -> None:
    assert detect_language(query) == "en"


@pytest.mark.parametrize(
    "query",
    [
        "semester fee late korle koto fine?",
        "Mirpur bus koto tay chole?",
        "CSE 301 er prerequisite ki, minimum grade koto?",
        "CSE 402 makeup class kobe?",
        "CSE 305 lab class kobe, koto tarikh?",
        "dhonnobad",
        "assalamu alaikum",
        "ID card harale kivabe notun nibo?",
    ],
)
def test_banglish_queries_detect_banglish(query: str) -> None:
    assert detect_language(query) == "banglish"


@pytest.mark.parametrize(
    "query",
    [
        "সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?",
        "লাইব্রেরি কখন খোলা থাকে?",
        "মেধা বৃত্তির আবেদনের শেষ তারিখ কত?",
        "আসসালামু আলাইকুম",
    ],
)
def test_bengali_queries_detect_bn(query: str) -> None:
    assert detect_language(query) == "bn"


# ---------------------------------------------------------------------------
# 2. Dense top-3 shortlist force-inclusion (Regression guard for dead-code bug)
# ---------------------------------------------------------------------------

def _make_hit(rank: int, dense: float) -> Hit:
    return Hit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        title_en=f"Doc {rank}",
        title_bn=None,
        file_url="x/original.pdf",
        file_type="PDF",
        page_number=1,
        section_title=None,
        content=f"Passage {rank}",
        score=1.0 / (60 + rank),
        dense_score=dense,
    )


def test_shortlist_always_force_includes_dense_top_3() -> None:
    # Simulate 20 fused hits where dense top-3 fell to RRF ranks 15, 18, 20
    fused = [_make_hit(i, dense=0.30) for i in range(1, 21)]
    fused[14].dense_score = 0.91
    fused[17].dense_score = 0.88
    fused[19].dense_score = 0.85

    dense_sorted = sorted(fused, key=lambda h: h.dense_score, reverse=True)
    shortlist = build_rerank_shortlist(fused, dense_sorted, limit=6, force_dense_top=3)

    assert len(shortlist) == 6
    ids = {h.chunk_id for h in shortlist}
    assert fused[14].chunk_id in ids
    assert fused[17].chunk_id in ids
    assert fused[19].chunk_id in ids
    # Remaining 3 slots come from top RRF fused hits
    assert fused[0].chunk_id in ids
    assert fused[1].chunk_id in ids
    assert fused[2].chunk_id in ids


# ---------------------------------------------------------------------------
# 3. TokenHarbor model catalog & cache key isolation
# ---------------------------------------------------------------------------

def test_tokenharbor_model_catalog_and_validation() -> None:
    ids = [m.id for m in allowed_models()]
    assert "deepseek-v4.1-flash:free" in ids
    assert "deepseek-v4.1-flash-1017" in ids
    assert "gpt-6-luna" in ids

    assert resolve_chat_model(None).id == default_model_id()
    assert resolve_chat_model("gpt-6-luna").supports_vision is True
    assert fallback_chain("gpt-6-luna")[0] == "gpt-6-luna"

    with pytest.raises(ValueError):
        resolve_chat_model("unauthorized-expensive-model")


def test_cache_key_isolates_models_kinds_and_community() -> None:
    k_free = cache_key("fee?", [], None, "en", mode="llm", model_id="deepseek-v4.1-flash:free")
    k_luna = cache_key("fee?", [], None, "en", mode="llm", model_id="gpt-6-luna")
    k_ext = cache_key("fee?", [], None, "en", mode="extractive", model_id="extractive")
    k_official = cache_key(
        "fee?", [], None, "en", mode="llm", model_id="gpt-6-luna", include_community=False
    )
    k_kind = cache_key(
        "fee?", [], None, "en", mode="llm", model_id="gpt-6-luna", document_kinds=["FEE_POLICY"]
    )
    assert len({k_free, k_luna, k_ext, k_official, k_kind}) == 5


# ---------------------------------------------------------------------------
# 4. TokenHarbor gateway HTTP contract & mid-stream no-duplication guarantee
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tokenharbor_complete_fallback_on_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm.settings, "tokenharbor_api_key", "test-key")
    monkeypatch.setattr(llm, "_MAX_RETRIES_PER_MODEL", 0)

    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content.decode("utf-8"))
        seen_models.append(body["model"])
        if len(seen_models) == 1:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Room 305 [1]"}}]},
        )

    async with httpx.AsyncClient(
        base_url="https://tokenharbor.ai/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        res = await llm.complete(
            [{"role": "user", "content": "Exam room?"}],
            model="gpt-6-luna",
            client=client,
        )

    assert res.provider == "tokenharbor"
    assert res.text == "Room 305 [1]"
    assert seen_models[0] == "gpt-6-luna"
    assert len(seen_models) == 2


@pytest.mark.asyncio
async def test_tokenharbor_stream_never_duplicates_mid_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm.settings, "tokenharbor_api_key", "test-key")
    calls = 0

    class BrokenMidStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"Room "}}]}\n\n'
            raise httpx.ReadError("connection reset mid-stream")

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=BrokenMidStream())

    tokens: list[str] = []
    async with httpx.AsyncClient(
        base_url="https://tokenharbor.ai/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(llm.LLMError):
            async for tok, _prov, _mod in llm.stream(
                [{"role": "user", "content": "test"}],
                model="gpt-6-luna",
                client=client,
            ):
                tokens.append(tok)

    assert tokens == ["Room "]
    # CRITICAL: must NOT retry a second model after yielding partial output!
    assert calls == 1


# ---------------------------------------------------------------------------
# 5. Production JWT safety guard
# ---------------------------------------------------------------------------

def test_production_rejects_weak_jwt_secret() -> None:
    prod_bad = Settings(app_env="production", jwt_secret="change-me-dev-only")
    with pytest.raises(RuntimeError):
        prod_bad.assert_production_safety()

    prod_ok = Settings(app_env="production", jwt_secret="x" * 48)
    prod_ok.assert_production_safety()


# ---------------------------------------------------------------------------
# 6. Conversational follow-ups, recency queries, page dedup & Bengali chunking
# ---------------------------------------------------------------------------

def test_followup_transform_and_recency_detection() -> None:
    assert detect_followup_transform("bangla te bolo", has_prior_context=True) == (True, "bn")
    assert detect_followup_transform("বাংলায় বলো", has_prior_context=True) == (True, "bn")
    assert detect_followup_transform("Explain in English", has_prior_context=True) == (True, "en")
    assert detect_followup_transform("Summarize briefly", has_prior_context=True) == (True, None)
    assert detect_followup_transform("bangla te bolo", has_prior_context=False) == (False, None)
    # Named doc or course code must go to real retrieval, NOT transform shortcut
    assert detect_followup_transform(
        "Whatsapp Image 2026 11 15 At 8.24.43 Am tell me details", has_prior_context=True
    ) == (False, None)
    assert detect_followup_transform("CSE 301 exam details in bangla", has_prior_context=True) == (False, None)

    assert is_recency_query("whats the latest update") is True
    assert is_recency_query("সর্বশেষ আপডেট কী?") is True
    assert is_recency_query("any new notices?") is True
    assert is_recency_query("latest CSE 301 room change") is False
    assert is_recency_query("semester fee koto?") is False


def test_group_hits_by_page_collapses_duplicate_page_cards() -> None:
    doc_id = uuid4()
    h1 = _make_hit(1, dense=0.9)
    h2 = _make_hit(2, dense=0.85)
    h1.document_id = doc_id
    h2.document_id = doc_id
    h1.page_number = 1
    h2.page_number = 1
    h1.content = "[Header]\nLine one paragraph here for notice.\nLine two unique."
    h2.content = "[Header]\nLine one paragraph here for notice.\nLine three table row."

    grouped, citations = group_hits_by_page([h1, h2])
    assert len(grouped) == 1
    assert len(citations) == 1
    assert "Line two unique." in grouped[0]["content"]
    assert "Line three table row." in grouped[0]["content"]


def test_bengali_token_counting_and_whatsapp_filename_not_course_code() -> None:
    from app.ingestion.chunker import count_tokens
    from app.ingestion.classify import _heuristic_suggestion

    # ~300 Bengali words should stay ~450-550 tokens (1 chunk), NOT 3,000 fake BPE tokens
    bn_notice = ("জামালপুর বিজ্ঞান ও প্রযুক্তি বিশ্ববিদ্যালয়ের হল ফি নোটিশ প্রকাশিত হয়েছে। " * 30)
    assert count_tokens(bn_notice) < 600

    res = _heuristic_suggestion(
        "WhatsApp Image 2026-11-15 at 8.24.43 AM.jpeg",
        "",
        "IMAGE_JPG",
        categories=[],
        departments=[],
        needs_accurate=True,
    )
    assert res["course_code"] is None
    assert "image-2026" not in res["tags"]
