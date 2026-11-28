"""
Retrieval + confidence-gate evaluation.

    python apps/api/scripts/eval_rag.py
    python apps/api/scripts/eval_rag.py --verbose
    python apps/api/scripts/eval_rag.py --scores        # calibration table

Runs the real agent decision pipeline (no HTTP, no LLM required) against the
ingested corpus. Each case asserts that the expected document reaches the top-k
citations and that a key fact appears in the retrieved text.

Use ``--scores`` when tuning T_LOW / T_HIGH: it prints every case's top RRF
score alongside the verdict, so the two thresholds can be set from data instead
of guessed.

Exit code 0 only when every case passes, so this can gate a demo build.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

from app.config import settings  # noqa: E402
from app.db import close_pool, get_pool, init_pool  # noqa: E402
from app.rag import graph  # noqa: E402


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    expect_docs: tuple[str, ...] = ()
    expect_facts: tuple[str, ...] = ()
    scope: tuple[str, ...] = ()
    expect_verdict: str | None = None  # None = any non-refusal verdict


CASES: list[Case] = [
    # --- notices / room changes (cross-document conflict)
    Case(
        "room change overrides schedule",
        "সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?",
        expect_docs=("Room Change",),
        expect_facts=("305",),
    ),
    Case(
        "final exam schedule",
        "When is the CSE 301 final examination?",
        expect_docs=("Final Examination Schedule", "Room Change"),
        expect_facts=("12 May",),
    ),
    Case(
        "class routine",
        "CSE 305 lab class kobe, koto tarikh?",
        expect_docs=("Class Routine",),
        expect_facts=("CSE 305", "Lab 2"),
    ),
    Case(
        "makeup class",
        "CSE 402 makeup class kobe?",
        expect_docs=("Makeup Class",),
        expect_facts=("3 May",),
    ),
    Case(
        "holiday circular",
        "ঈদের ছুটি কবে থেকে শুরু?",
        expect_docs=("Holiday Circular",),
        expect_facts=("20 March|২০ মার্চ",),
    ),
    # --- fees
    Case(
        "CSE semester fee",
        "What is the semester fee for BSc in CSE?",
        expect_docs=("Semester Fee Structure",),
        expect_facts=("45,500|42,500",),
    ),
    Case(
        "late payment fine",
        "semester fee late korle koto fine?",
        expect_docs=("Late Payment", "Semester Fee Structure"),
        expect_facts=("500",),
    ),
    Case(
        "scholarship deadline",
        "মেধা বৃত্তির আবেদনের শেষ তারিখ কত?",
        expect_docs=("Merit Scholarship",),
        expect_facts=("২৮ ফেব্রুয়ারি",),
    ),
    # --- admin procedures
    Case(
        "transcript procedure",
        "How do I request an official transcript?",
        expect_docs=("Transcript",),
        expect_facts=("1,000", "Room 105"),
    ),
    Case(
        "lost ID card",
        "আইডি কার্ড হারালে কী করব?",
        expect_docs=("Lost Student ID",),
        expect_facts=("500|৫০০",),
    ),
    Case(
        "medical leave approval",
        "more than 30 days medical leave, who approves?",
        expect_docs=("Medical Leave",),
        expect_facts=("Academic Council",),
    ),
    # --- curriculum
    Case(
        "CSE 301 prerequisites",
        "CSE 301 er prerequisite ki, minimum grade koto?",
        expect_docs=("Prerequisites", "CSE 301"),
        expect_facts=("CSE 201",),
    ),
    Case(
        "credit requirement",
        "How many credits does the BSc CSE curriculum require?",
        expect_docs=("Revised Curriculum",),
        expect_facts=("160",),
    ),
    # --- campus
    Case(
        "library hours",
        "লাইব্রেরি কখন খোলা থাকে?",
        expect_docs=("Library Rules",),
        expect_facts=("8:00",),
    ),
    Case(
        "bus route",
        "Mirpur bus koto tay chole?",
        expect_docs=("Bus Routes",),
        expect_facts=("Mirpur",),
    ),
    # --- scoping must exclude the answer
    Case(
        "scoped to wrong category refuses",
        "What is the CSE semester fee?",
        scope=("library",),
        expect_verdict="no_evidence",
    ),
    # --- honesty: nothing in the corpus covers this
    Case(
        "unanswered question refuses",
        "What is the Wi-Fi password for the library?",
        expect_verdict="no_evidence",
    ),
    # --- small talk must answer directly, not dump passages
    Case(
        "greeting is not a document query",
        "hi",
        expect_verdict="conversational",
    ),
    Case(
        "bengali greeting",
        "আসসালামু আলাইকুম",
        expect_verdict="conversational",
    ),
    Case(
        "thanks is not a document query",
        "dhonnobad",
        expect_verdict="conversational",
    ),
    Case(
        "greeting plus a real question still retrieves",
        "hi, what is the CSE semester fee?",
        expect_docs=("Semester Fee Structure",),
        expect_facts=("45,500|42,500",),
    ),
]


async def run(verbose: bool, scores: bool) -> int:
    await init_pool()
    pool = get_pool()

    slugs = await pool.fetch("SELECT id, slug FROM categories")
    categories = {row["slug"]: row["id"] for row in slugs}
    docs = await pool.fetch("SELECT id, title_en, content_hash FROM documents")
    if not docs:
        print("corpus is empty — run ingest_dir.py first")
        await close_pool()
        return 1

    print(
        f"embedding: {settings.embedding_backend} · "
        f"rerank={'on' if settings.rerank_enabled else 'off'} · "
        f"{len(CASES)} cases\n"
    )

    passed = 0
    failures: list[str] = []
    score_rows: list[tuple[str, float, str, str, float, float]] = []

    for case in CASES:
        scope_ids: list[UUID] = []
        unknown = [slug for slug in case.scope if slug not in categories]
        if unknown:
            print(f"SKIP {case.name}: unknown category slug {unknown}")
            continue
        scope_ids = [categories[slug] for slug in case.scope]

        plan = await graph.prepare(case.question, category_ids=scope_ids)
        titles = [c["title_en"] for c in plan.citations]
        combined = " \n ".join(hit.content for hit in plan.hits)
        snippet_text = combined.lower()

        verdict_ok = (
            plan.verdict == case.expect_verdict
            if case.expect_verdict
            else plan.verdict not in ("no_evidence",)
        )
        docs_ok = (
            any(
                expected.lower() in title.lower()
                for expected in case.expect_docs
                for title in titles
            )
            if case.expect_docs
            else True
        )
        facts_ok = all(
            any(alternative.lower() in snippet_text for alternative in entry.split("|"))
            for entry in case.expect_facts
        )

        if case.expect_verdict in ("no_evidence", "conversational"):
            # Refusals and small talk may still retrieve something weak; only
            # the routing decision matters.
            docs_ok = facts_ok = True

        ok = verdict_ok and docs_ok and facts_ok
        passed += ok
        if not ok:
            failures.append(case.name)

        score_rows.append(
            (
                case.name,
                plan.top_score,
                plan.verdict,
                "pass" if ok else "FAIL",
                plan.dense_margin,
                plan.dense_top_score,
            )
        )

        reranked = bool(plan.hits and plan.hits[0].reranked)
        t_low = settings.rerank_t_low if reranked else settings.t_low
        t_high = settings.rerank_t_high if reranked else settings.t_high

        mark = "PASS" if ok else "FAIL"
        print(
            f"{mark}  {case.name:<34} verdict={plan.verdict:<11} "
            f"score={plan.top_score:.5f} dense={plan.dense_top_score:.3f} "
            f"margin={plan.dense_margin:.3f} docs={len(titles)}"
        )
        if not ok or verbose:
            if not verdict_ok:
                print(
                    f"      expected verdict {case.expect_verdict!r}, got {plan.verdict!r} "
                    f"(scale {t_low}..{t_high})"
                )
            if not docs_ok:
                print(f"      expected one of {case.expect_docs}")
            if not facts_ok:
                missing = [
                    entry
                    for entry in case.expect_facts
                    if not any(
                        alternative.lower() in snippet_text
                        for alternative in entry.split("|")
                    )
                ]
                print(f"      missing facts: {missing}")
            for citation in plan.citations[:3]:
                print(
                    f"      [{citation['index']}] {citation['title_en'][:60]} "
                    f"p{citation['page_number']} score={citation['score']:.5f}"
                )
            if verbose and plan.citations:
                print(f"      snippet: {plan.citations[0]['snippet'][:220]}")

    print(f"\n{passed}/{len(CASES)} cases passed")
    if failures:
        print("failed:", ", ".join(failures))

    if scores:
        print("\nscore calibration (target: clear gap around T_LOW/T_HIGH)")
        for name, score, verdict, outcome, margin, dense in sorted(
            score_rows, key=lambda r: r[1]
        ):
            print(
                f"  rerank={score:.5f}  dense={dense:.3f}  margin={margin:.3f}  "
                f"{verdict:<11} {outcome:<4} {name}"
            )
        print(
            f"  current thresholds: T_LOW={settings.rerank_t_low}  "
            f"T_HIGH={settings.rerank_t_high}  "
            f"MIN_MARGIN={settings.rerank_min_margin}  "
            f"DENSE_FLOOR={settings.rerank_dense_floor}"
        )

    await close_pool()
    return 0 if not failures else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--scores", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.verbose, args.scores)))
