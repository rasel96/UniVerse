"""
Conversational Bilingual RAG Graph (v2.1).

Fast, natural, strictly grounded university assistant pipeline:

    smalltalk --------> instant reply (0ms search)
    followup_transform -> reuse previous verified sources (0ms search, ~2-4s)
    recency_overview  -> SQL latest approved notices (5ms DB, 0ms embed, ~2-4s)
    standard query    -> detect -> smart expand -> single-pass hybrid search
                         -> full-doc expansion -> rerank -> calibrated gate
                         -> page-grouped citations -> compose / clean refuse

Key upgrades in v2.1:
  * Conversational follow-ups ("bangla te bolo", "translate to english",
    "summarize", "bullet points", "explain simply", "more details") reuse the
    previous turn's verified chunks with 0ms retrieval and honor the requested
    language immediately.
  * Recency/overview questions ("whats the latest update", "recent notices",
    "notun ki notice ache") fetch the newest approved documents directly from
    PostgreSQL instead of failing the cross-encoder factoid gate.
  * Full-document expansion pulls sibling chunks when one document dominates
    a detail query so dates, fee tables, and footnotes are never cut off.
  * Same-page chunks collapse into a single citation `[1]` (no duplicate cards).
  * Refusals clear citations cleanly (never showing "VERIFIED SOURCES · 6"
    underneath "I couldn't find this").
  * Eliminates redundant LLM rewrites after greetings, redundant YES/NO grader
    round-trips, and sequential double-embedding on CPU.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, TypedDict
from uuid import UUID

from app.config import settings
from app.embedding import backend as active_embedding_backend
from app.rag import cache as answer_cache
from app.rag import llm, smalltalk
from app.rag.language import answer_language_instruction, detect_language
from app.rag.rerank import rerank
from app.rag.search import (
    Hit,
    fetch_document_chunks,
    fetch_hits_by_chunk_ids,
    fetch_hits_by_doc_pages,
    fetch_recent_hits,
    hybrid_search,
    resolve_mentioned_uploader,
)

log = logging.getLogger(__name__)

# Hidden prefix emitted by the synthesis LLM when the retrieved sources do not
# actually answer the user's question. Stripped before reaching the user, and
# used to downgrade verdict -> "no_evidence", clear irrelevant citations, and
# trigger automatic Knowledge Gap logging + Staff/Admin notifications.
NO_EVIDENCE_SENTINEL = "[[NO_EVIDENCE]]"

# Fallback heuristic when an LLM forgets the sentinel but explicitly states
# that the provided sources do not contain the requested university information.
_LLM_NO_EVIDENCE_RE = re.compile(
    r"(?:"
    # Bengali explicit no-evidence phrasings
    r"(?:প্রদত্ত|দেওয়া|দেওয়া|বর্তমান|অফিশিয়াল|অফিসিয়াল)?\s*(?:সোর্স(?:গুলোতে|ে)|ডকুমেন্ট(?:গুলোতে|ে)|তথ্যসূত্রে)[^.\n।]{0,120}(?:কোনো|কোন)\s*(?:নিয়ম|নিয়ম|নীতিমালা|তথ্য|উল্লেখ|বিবরণ|নির্দেশনা)?\s*(?:নেই|পাওয়া\s*যায়নি|পাওয়া\s*যায়নি|উল্লেখ\s*নেই|দেওয়া\s*নেই|দেওয়া\s*নেই|অনুপস্থিত)|"
    r"(?:এ|এই)\s*বিষয়ে\s*(?:আমার\s*কাছে|সোর্সে|ডকুমেন্টে|আর্কাইভে)?[^.\n।]{0,60}(?:নিশ্চিত\s*)?(?:কোনো|কোন)\s*তথ্য\s*(?:নেই|দিতে\s*পারছি\s*না|পাওয়া\s*যায়নি|পাওয়া\s*যায়নি)|"
    r"এই\s*তথ্য\s*(?:সোর্সে|ডকুমেন্টে|আর্কাইভে)\s*(?:নেই|অনুপস্থিত|পাওয়া\s*যায়নি|পাওয়া\s*যায়নি)|"
    r"নলেজ\s*গ্যাপ\s*হিসেবে\s*লগ|"
    # English explicit no-evidence phrasings
    r"\b(?:the\s+)?(?:provided|given|available|official)\s+(?:sources?|documents?|excerpts?|context)\s+(?:do\s+not|don't|does\s+not|doesn't)\s+(?:contain|mention|include|have|cover|provide)\b|"
    r"\b(?:no|not\s+any)\s+(?:official\s+)?(?:information|policy|policies|rules?|details?|record|mention)\s+(?:about|regarding|on|for)[^.\n]{0,80}\b(?:in\s+the\s+(?:provided|given|available|official)\s+(?:sources?|documents?|archive)|is\s+(?:available|found|present))|"
    r"\b(?:couldn't|could\s+not|cannot|can't)\s+find\s+(?:any\s+)?(?:official\s+)?(?:information|policy|document|notice|details?)\b|"
    r"\b(?:not\s+(?:mentioned|found|included|covered|available)\s+in\s+the\s+(?:provided|given|official)\s+(?:sources?|documents?|archive))\b"
    r")",
    re.IGNORECASE,
)


def detect_llm_no_evidence(text: str) -> bool:
    """True when the LLM response indicates the sources do not answer the question."""
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    if cleaned.startswith(NO_EVIDENCE_SENTINEL):
        return True
    # Check the opening conclusion & closing summary where models state missing info
    head = cleaned[:450]
    tail = cleaned[-300:] if len(cleaned) > 450 else ""
    return bool(_LLM_NO_EVIDENCE_RE.search(head) or (tail and _LLM_NO_EVIDENCE_RE.search(tail)))


REFUSALS = {
    "en": (
        "I don't have an official university document covering that topic yet. "
        "I've automatically notified **University Staff & Administrators** and logged "
        "your request — you'll receive a notification in your bell as soon as the "
        "relevant notice or policy is uploaded."
    ),
    "bn": (
        "এই বিষয়ে বিশ্ববিদ্যালয়ের কোনো অফিসিয়াল ডকুমেন্ট বা নীতিমালা এখনো আর্কাইভে "
        "যুক্ত করা হয়নি। আপনার প্রশ্নটি স্বয়ংক্রিয়ভাবে **অ্যাডমিন ও সংশ্লিষ্ট স্টাফদের** "
        "কাছে নোটিফিকেশন হিসেবে পাঠানো হয়েছে — তথ্যটি আপলোড হলেই আপনি সাথে সাথে "
        "নোটিফিকেশন পাবেন।"
    ),
    "banglish": (
        "এই বিষয়ে বিশ্ববিদ্যালয়ের কোনো অফিসিয়াল ডকুমেন্ট বা নীতিমালা এখনো আর্কাইভে "
        "যুক্ত করা হয়নি। আপনার প্রশ্নটি স্বয়ংক্রিয়ভাবে **অ্যাডমিন ও সংশ্লিষ্ট স্টাফদের** "
        "কাছে নোটিফিকেশন হিসেবে পাঠানো হয়েছে — তথ্যটি আপলোড হলেই আপনি সাথে সাথে "
        "নোটিফিকেশন পাবেন।"
    ),
}

# ---------------------------------------------------------------------------
# Intent detectors (zero-latency deterministic routing)
# ---------------------------------------------------------------------------

_COURSE_CODE_RE = re.compile(r"\b[A-Za-z]{2,5}[\s-]?\d{3,4}\b")

_WANT_BN_RE = re.compile(
    r"(?:bangla\s*te|banglate|banglay|bangla\s+e|in\s+bangla|in\s+bengali|"
    r"to\s+bangla|into\s+bangla|to\s+bengali|into\s+bengali|bangla\s+please|"
    r"bangla\s+pls|bangla\s+bolo|বাংলায়|বাংলায়|বাংলাতে|বাংলা\s+বল)",
    re.IGNORECASE,
)
_WANT_EN_RE = re.compile(
    r"(?:english\s*e|englishe|in\s+english|to\s+english|into\s+english|"
    r"english\s+please|english\s+pls|english\s+bolo|ইংরেজিতে)",
    re.IGNORECASE,
)
_WANT_BANGLISH_RE = re.compile(
    r"(?:banglish\s*e|in\s+banglish|to\s+banglish)", re.IGNORECASE
)

_TRANSFORM_PHRASE_RE = re.compile(
    r"(?:\bsummari[sz]e\b|\bsummary\b|\btl;?dr\b|\bshort\s*e\b|\bin\s+short\b|"
    r"\bbriefly\b|\bshorter\b|\bconcise\b|\bbullet\s*points?\b|\bas\s+bullets?\b|"
    r"\b(?:as|in)\s+a?\s*table\b|\btable\s+akare\b|\bexplain\s+(?:simply|more|again|this|that|it|them|all|everything|these|those|each)\b|"
    r"\bsohoj\s+kore\b|সহজ\s+করে|\bmore\s+details?\b|\bin\s+details?\b|\bfull\s+details?\b|"
    r"\ball\s+details?\b|\bcomplete\s+details?\b|\bfull\s+info(?:rmation)?\b|\bdetailed\b|"
    r"\bdetails?\s+(?:a|e|te|dao|deo|den|koro|bol|bolo|lagbe)\b|"
    r"\btell\s+me\s+(?:more|everything)\b|\belaborate\b|"
    r"\bar\s+ektu\b|\baro\s+(?:details?|bolo|dao|deo|info)\b|\bbistarito\b|বিস্তারিত|ডিটেইলস|"
    r"\btranslate\b|অনুবাদ|\bmane\s+ki\b|\bwhat\s+does\s+(?:this|that|it)\s+mean\b|"
    r"\bsimplify\b|\bpoint\s+by\s+point\b|সংক্ষেপে|পয়েন্ট\s+আকারে|পুরো\s+তথ্য|সব\s+তথ্য)",
    re.IGNORECASE,
)

_NARROW_TOPICS_RE = re.compile(
    r"\b(?:fee|fees|tuition|fine|waiver|scholarship|stipend|bus|transport|"
    r"library|hostel|hall|transcript|certificate|id\s*card|medical|leave|"
    r"drop|routine|syllabus|curriculum|prerequisite|midterm|final|exam|room|"
    r"makeup|lab|thesis|rubric|holiday|eid|admission|registrar|accounts)\b",
    re.IGNORECASE,
)

_RECENCY_RE = re.compile(
    r"(?:\b(?:latest|lates|newest|most\s+recent|recent)\b|"
    r"\b(?:new|latest|lates|recent)\s+(?:kono\s+)?(?:updates?|notices?|info|information|docs?|documents?)\b|"
    r"\bwhat(?:'s|s|\s+is|\s+are)\s+(?:the\s+)?(?:latest|lates|new|newest|recent|available|uploaded|here)\b|"
    r"\bwhat\s+(?:kind\s+of\s+|types?\s+of\s+)?(?:things?|stuff|items?|docs?|documents?|files?|notices?|circulars?|updates?|info|information|data|records?)?\s*(?:do\s+you\s+have|you\s+have|have\s+you\s+got|are\s+available|is\s+available|is\s+in\s+(?:the\s+|your\s+)?(?:library|archive|database|system)|are\s+in\s+(?:the\s+|your\s+)?(?:library|archive|database|system))\b|"
    r"\b(?:show|list|give|tell|summari[sz]e)\s+(?:me\s+)?(?:what\s+you\s+have|everything\s+you\s+have|(?:the\s+|all\s+)?(?:latest|recent|new|available|uploaded)?\s*(?:notices?|updates?|documents?|docs?|files?|circulars?|uploads?|things?|items?|stuff))\b|"
    r"\bany(?:thing)?\s+(?:new|latest|recent|updates?)\b|"
    r"\b(?:notun|latest|lates)\s+(?:ki(?:\s+ki)?|kon|kono)\b|"
    r"\b(?:ki\s*ki|kiki|ki)\s+(?:notice|update|document|file|info|jinish|ache|ase)\b|"
    r"\btomar\s+(?:kache|kace|kase)\s+(?:latest\s+|new\s+|notun\s+)?ki\b|"
    r"\bupload\s+kora\s+(?:documents?|docs?|files?|notices?|notes?|sob|gula|gulo)\b|"
    r"সর্বশেষ|সাম্প্রতিক|নতুন\s*(?:কী|কি)|কী\s*কী\s*(?:আছে|ডকুমেন্ট|নোটিশ|তথ্য|ফাইল)|তোমার\s+কাছে\s*(?:কী|কি)|আপলোড\s*করা\s*(?:ডকুমেন্ট|ফাইল|নোট))",
    re.IGNORECASE,
)

# Overview / summary queries when chat is explicitly scoped to a Teacher/Staff uploader
_UPLOADER_OVERVIEW_RE = re.compile(
    r"(?:\b(?:upload|uploads|uploaded|document|documents|doc|docs|file|files|note|notes|"
    r"slide|slides|pdf|summary|summarry|summari[sz]e|overview|details?|bistarito|explain|list|show|"
    r"describe|tell\s+me\s+about|what(?:'s|s|\s+is|\s+are|\s+did)|everything|all\s+of|"
    r"ki\s+jani|ki\s+jano|ki\s+ase|ki\s+ache|ki\s+niye|ki\s+likha|ki\s+bola|ki\s+kora|"
    r"ei\s+upload|ai\s+upload|etar|eita|eta|sob|shob)\b|"
    r"আপলোড|ডকুমেন্ট|ফাইল|সারাংশ|বিস্তারিত|কী\s*আছে|কি\s*আছে|কী\s*নিয়ে|কি\s*নিয়ে|সব\s*তথ্য)",
    re.IGNORECASE,
)

# Specific policy/factoid topics that should NOT bypass retrieval even under an uploader scope
_UPLOADER_SPECIFIC_FACTOID_RE = re.compile(
    r"\b(?:fee|fees|tuition|fine|waiver|scholarship|bus|transport|library|hostel|hall|"
    r"wifi|wi-fi|password|fail|failed|failing|retake|backlog|supplementary|transcript|"
    r"certificate|id\s*card|medical\s+leave|holiday|eid|room\s+number|bank\s+account)\b",
    re.IGNORECASE,
)

_DETAIL_INTENT_RE = re.compile(
    r"(?:\bdetails?\b|\bfull\b|\bexplain\b|\bsummari[sz]e\b|\beverything\b|"
    r"\babout\b|\bcontents?\b|\bwhat\s+(?:is|does)\s+.*say\b|বিস্তারিত|সম্পূর্ণ)",
    re.IGNORECASE,
)

_ANAPHORA_RE = re.compile(
    r"(?:\b(?:it|its|this|that|these|those|they|them|their|above|previous|same|"
    r"also|else|what\s+about|how\s+about|and\s+what|when\s+is\s+it|who\s+signed|"
    r"all\s+of\s+them|each\s+of\s+them|everything|all\s+(?:the\s+)?(?:info|information|items?|docs?|documents?|notices?))\b|"
    r"\b(?:eta|ota|etar|otar|tar|oita|eita|egula|egulo|ogula|ogulo|segula|segulo|"
    r"gula|gulo|shob|sob|ar\s+ki|aro)\b|"
    r"এটা|ওটা|এর|তার|এগুলো|ওগুলো|সেগুলো|সবগুলো|সব)",
    re.IGNORECASE,
)

_PLURAL_ALL_RE = re.compile(
    r"(?:\b(?:all|everything|each|every|gula|gulo|egula|egulo|ogula|ogulo|segula|shob|sob|them|these|those)\b|"
    r"সবগুলো|এগুলো|ওগুলো|সেগুলো|সব)",
    re.IGNORECASE,
)

_INDEX_REF_PATTERNS: list[tuple[re.Pattern[str], int | None]] = [
    (re.compile(r"(?:#|no\.?\s*|number\s+|item\s+|source\s+|doc(?:ument)?\s+)(\d{1,2})\b", re.IGNORECASE), None),
    (re.compile(r"\b(\d{1,2})\s*(?:no\.?|number|ta|tomo|th|st|nd|rd)\b", re.IGNORECASE), None),
    (re.compile(r"\b(?:first|1st|prothom)\b|প্রথম", re.IGNORECASE), 1),
    (re.compile(r"\b(?:second|2nd|ditiyo)\b|দ্বিতীয়", re.IGNORECASE), 2),
    (re.compile(r"\b(?:third|3rd|tritiyo)\b|তৃতীয়", re.IGNORECASE), 3),
    (re.compile(r"\b(?:fourth|4th)\b|চতুর্থ", re.IGNORECASE), 4),
    (re.compile(r"\b(?:fifth|5th)\b|পঞ্চম", re.IGNORECASE), 5),
    (re.compile(r"\b(?:last|shesh)\b|শেষের", re.IGNORECASE), -1),
]

_PRIOR_MATCH_STOP = {
    "the", "and", "for", "from", "with", "tell", "about", "what", "when",
    "where", "how", "details", "detail", "explain", "show", "give", "more",
    "latest", "update", "please", "bolo", "koto", "kobe", "dao", "deo",
    "amake", "tomi", "tumi", "info", "information", "notice", "document",
    "circular", "university", "2025", "2026", "spring", "fall", "bangla",
    "english", "niye", "er", "ta", "gula", "gulo", "ar", "aro",
}


def detect_prior_doc_selection(
    query: str,
    previous_docs: list[dict[str, Any]],
) -> UUID | None:
    """
    If the user explicitly picks ONE document from the active conversation's
    cited sources (by citation number like '#1', '2 number', 'first one', OR by
    distinctive title tokens like 'hall fee' / 'merit scholarship' / 'eid'),
    return that document's UUID so we can load ALL its chunks directly (0ms embed).
    """
    if not previous_docs:
        return None
    q = query.strip()
    if not q or len(q.split()) > 18:
        return None

    # Deduplicate by document_id while preserving citation order
    ordered_docs: list[dict[str, Any]] = []
    seen_ids: set[UUID] = set()
    for d in previous_docs:
        did = d.get("document_id")
        if did and did not in seen_ids:
            seen_ids.add(did)
            ordered_docs.append(d)
    if not ordered_docs:
        return None

    # 1. Explicit citation index reference (e.g. "#1", "number 2", "first one", "last one")
    if len(ordered_docs) > 1 and not _PLURAL_ALL_RE.search(q):
        for pat, fixed_idx in _INDEX_REF_PATTERNS:
            m = pat.search(q)
            if not m:
                continue
            if fixed_idx == -1:
                return ordered_docs[-1]["document_id"]
            idx = fixed_idx if fixed_idx is not None else int(m.group(1))
            # Match either by citation_index or 1-based position
            for d in ordered_docs:
                if d.get("index") == idx:
                    return d["document_id"]
            if 1 <= idx <= len(ordered_docs):
                return ordered_docs[idx - 1]["document_id"]

    # 2. If user asked about "all / gula / everything", do NOT narrow to a single doc
    if _PLURAL_ALL_RE.search(q):
        return None

    # 3. Match distinctive query tokens against previously cited document titles
    q_tokens = [
        t
        for t in re.findall(r"[a-z0-9\u0980-\u09FF]{3,}", q.lower())
        if t not in _PRIOR_MATCH_STOP
    ]
    if not q_tokens:
        return None

    scored: list[tuple[int, UUID]] = []
    for d in ordered_docs:
        title = f"{d.get('title_en') or ''} {d.get('title_bn') or ''}".lower()
        title_tokens = set(re.findall(r"[a-z0-9\u0980-\u09FF]{3,}", title)) - _PRIOR_MATCH_STOP
        overlap = sum(1 for t in q_tokens if t in title_tokens or (len(t) >= 4 and t in title))
        if overlap > 0:
            scored.append((overlap, d["document_id"]))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best_id = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0

    # Clear unambiguous winner among the conversation's active documents
    if best_score >= 2 and best_score > second_score:
        return best_id
    if best_score == 1 and second_score == 0 and len(ordered_docs) > 1:
        # e.g. user says "eid holiday ta niye bolo" or "merit scholarship details"
        return best_id
    return None


def explicit_language_request(query: str) -> str | None:
    """Detect if the user explicitly asked to respond in Bengali, English, or Banglish."""
    if _WANT_BN_RE.search(query):
        return "bn"
    if _WANT_EN_RE.search(query):
        return "en"
    if _WANT_BANGLISH_RE.search(query):
        return "banglish"
    return None


def detect_followup_transform(
    query: str,
    *,
    has_prior_context: bool,
) -> tuple[bool, str | None]:
    """
    Detect conversational follow-ups that transform, translate, summarize, or
    clarify the previous assistant turn ("bangla te bolo", "translate to english",
    "summarize in bullets", "more details", "explain simply").

    Returns ``(is_transform, requested_language)``.
    """
    if not has_prior_context:
        return False, None

    q = query.strip()
    words = q.split()
    if not words or len(words) > 14:
        return False, None

    # If the user named a brand-new course code or a specific topic in a longer
    # question, treat it as a real retrieval query instead of a pure transform.
    if _COURSE_CODE_RE.search(q):
        return False, None

    req_lang = explicit_language_request(q)
    has_transform = bool(_TRANSFORM_PHRASE_RE.search(q))
    has_narrow_topic = bool(_NARROW_TOPICS_RE.search(q))
    has_anaphora = bool(_ANAPHORA_RE.search(q))

    if req_lang is not None and not has_narrow_topic and len(words) <= 12:
        return True, req_lang

    if has_transform and not has_narrow_topic and len(words) <= 14:
        return True, req_lang

    if has_anaphora and not has_narrow_topic and len(words) <= 12:
        return True, req_lang

    return False, None


_ARCHIVE_CONTAINER_RE = re.compile(
    r"\b(?:in|inside)\s+(?:the|your|this)\s+(?:library|archive|database|system)\b",
    re.IGNORECASE,
)

# Keywords indicating the user is asking about university records, policies,
# campus facilities, notices, fees, or academics (MUST use strict document RAG).
_UNIVERSITY_SIGNAL_RE = re.compile(
    r"(?:\b(?:university|varsity|jstu|campus|department|dept|faculty|registrar|"
    r"accounts?\s*office|controller|provost|proctor|dean|vice\s*chancellor|vc|"
    r"chairman|advisor|office|administration|staff|staf|teacher|teachers|professor|"
    r"notice|notices|circular|circulars|"
    r"memo|syllabus|curriculum|routine|schedule|timetable|calendar|deadline|"
    r"class|classes|1st\s*year|2nd\s*year|3rd\s*year|4th\s*year|"
    r"exam|exams|examination|midterm|final|quiz|retake|makeup|make-up|improvement|"
    r"fail|failed|failing|backlog|supplementary|promotion|"
    r"result|results|grade|grades|cgpa|gpa|credit|credits|prerequisite|prerequisites|"
    r"registration|enroll|enrollment|admission|semester|batch|section|course|courses|"
    r"thesis|dissertation|rubric|lab|manual|past\s*paper|question\s*paper|attendance|"
    r"drop|withdraw|leave|medical|convocation|document|documents|doc|docs|pdf|upload|"
    r"archive|policy|policies|rule|rules|regulation|procedure|form|application|guideline|"
    r"fee|fees|tuition|fine|penalty|waiver|scholarship|stipend|payment|bkash|bank|"
    r"challan|bus|buses|transport|shuttle|route|routes|library|book|borrow|hostel|"
    r"hall|dorm|dormitory|seat|allotment|canteen|cafeteria|gym|pool|swimming|"
    r"auditorium|parking|wifi|wi-fi|internet|password|portal|erp|lms|id\s*card|"
    r"transcript|certificate|testimonial|migration|clearance|room|building|floor|"
    r"gate|holiday|holidays|vacation|eid|puja|club|opening\s*hours?|timings?|"
    r"where\s+is|kothay|kobe|koto\s*taka|taka|bdt|"
    r"porikkha|parikkha|chuti|bhorti|borti|beton|jorimana|britti|kaksho|tarikh|"
    r"shomoy|somoy|khule|bondho|abedon|harale)\b|"
    r"বিশ্ববিদ্যালয়|ভার্সিটি|ক্যাম্পাস|বিভাগ|রেজিস্ট্রার|অফিস|স্টাফ|শিক্ষক|নোটিশ|বিজ্ঞপ্তি|স্মারক|"
    r"সিলেবাস|রুটিন|ক্লাস|সময়সূচি|পরীক্ষা|ফাইনাল|মিডটার্ম|ফেল|রিটেক|কক্ষ|রুম|ফি|বেতন|জরিমানা|বৃত্তি|"
    r"বাস|পরিবহন|লাইব্রেরি|হল|আবাসিক|অনাবাসিক|হোস্টেল|ছুটি|ঈদ|ভর্তি|সেমিস্টার|"
    r"ট্রান্সক্রিপ্ট|সার্টিফিকেট|থিসিস|ল্যাব|ক্রেডিট|উপস্থিতি|ডকুমেন্ট|নিয়ম)",
    re.IGNORECASE,
)

# Clearly casual / social / general-AI conversation that should answer naturally
# via the LLM without slow RAG or logging bogus knowledge gaps.
_PURE_CASUAL_RE = re.compile(
    r"(?:\b(?:how\s+are\s+you|how(?:'s|\s+is)\s+it\s+going|how\s+do\s+you\s+do|"
    r"what(?:'s|s|\s+is)\s+up|how\s+have\s+you\s+been|who\s+(?:made|built|created)\s+you|"
    r"tell\s+me\s+a\s+(?:joke|story|fun\s+fact|riddle|quote)|"
    r"(?:write|compose|draft|make)\s+(?:me\s+)?(?:a\s+)?(?:poem|story|joke|song|bio|caption|code|script|function|paragraph|essay|email|letter)|"
    r"motivate\s+me|let'?s\s+(?:chat|talk)|"
    r"(?:i'?m|i\s+am|ami)\s+(?:bored|tired|stressed|sad|happy|nervous|lonely|sleepy|hungry)|"
    r"ki\s+obostha|kemon\s+(?:ach|as)\w*|kmn\s+(?:ach|as)\w*|valo\s+(?:ach|as)\w*|bhalo\s+(?:ach|as)\w*|"
    r"ki\s+khobor|ki\s+korteso|ki\s+korcho|ki\s+koro|tumi\s+kemon|apni\s+kemon|"
    r"(?:tomar|amar|amr|my)\s+(?:naam|nam|name)\b|"
    r"tomar\s+(?:obostha|khobor|bepare)|ke\s+baniyeche|"
    r"golpo\s+bolo|joke\s+bolo|ekta\s+joke|kobita\s+likho|chat\s+kori|kotha\s+boli|"
    r"haha+|hehe+|lol|lmao|good\s+job|well\s+done|shabash|darun|osthir|josss?)\b|"
    r"কেমন\s+আছ|কী\s+অবস্থা|কি\s+অবস্থা|কী\s+করছ|কি\s+করছ|তোমার\s+নাম|আমার\s+নাম|"
    r"গল্প\s+বল|কৌতুক|জোকস|কবিতা\s+লিখ|হাহা|দারুণ|অসাধারণ)",
    re.IGNORECASE,
)

_HARD_UNIVERSITY_FACT_RE = re.compile(
    r"\b(?:fee|fees|tuition|room|deadline|schedule|routine|notice|circular|"
    r"password|wifi|wi-fi|syllabus|credit|scholarship|bus|fine|waiver|transcript|"
    r"certificate|hostel|hall|dorm|dormitory|library|admission|cgpa|gpa)\b",
    re.IGNORECASE,
)


def is_general_chat(
    query: str,
    *,
    has_scope_filters: bool = False,
    has_prior_docs: bool = False,
) -> bool:
    """
    True when the user is having a natural / casual / general-assistant chat
    (e.g. 'ki obostha tomar', 'tell me a joke', 'explain recursion', 'my name is ...')
    rather than querying official university records.

    NEVER triggers when explicit scope filters are set, a course code is present,
    or institutional/campus keywords appear (so real missing university policies
    still refuse honestly and log Knowledge Gaps).
    """
    q = query.strip()
    if not q or has_scope_filters or _COURSE_CODE_RE.search(q) or is_recency_query(q):
        return False

    if _PURE_CASUAL_RE.search(q) and not _HARD_UNIVERSITY_FACT_RE.search(q):
        return True

    if not has_prior_docs and not _UNIVERSITY_SIGNAL_RE.search(q):
        return True

    return False


def is_recency_query(query: str) -> bool:
    """True for broad recency/catalog queries like 'what are the latest thing you have'."""
    q = query.strip()
    if not q or _COURSE_CODE_RE.search(q):
        return False
    q_without_container = _ARCHIVE_CONTAINER_RE.sub("", q)
    if _NARROW_TOPICS_RE.search(q_without_container):
        return False
    return bool(_RECENCY_RE.search(q))


def is_uploader_overview_query(query: str, *, has_uploader_scope: bool) -> bool:
    """
    True when chat is explicitly scoped to one Teacher/Staff member's uploads
    and the user asks for an overview, summary, or explanation of what they uploaded
    (e.g. 'Dr. Farhana mam ar upload kora documents ar summary amake deo',
    'Ai upload niye ki jani tomi').
    """
    if not has_uploader_scope:
        return False
    q = query.strip()
    if not q or _COURSE_CODE_RE.search(q):
        return False
    if _UPLOADER_SPECIFIC_FACTOID_RE.search(q):
        return False
    return bool(_UPLOADER_OVERVIEW_RE.search(q))


# ---------------------------------------------------------------------------
# State & Plan
# ---------------------------------------------------------------------------

class AgentState(TypedDict, total=False):
    query: str
    preferred_lang: str  # auto | bn | en
    input_language: str  # detected from message text: bn | en | banglish
    language: str  # target response language: bn | en | banglish
    history: list[dict[str, str]]  # last <= 6 turns [{role, content, verdict?}]
    previous_chunk_ids: list[UUID]
    previous_doc_pages: list[tuple[UUID, int]]
    previous_docs: list[dict[str, Any]]
    selected_prior_doc_id: UUID | None
    route_mode: str  # standard | followup_transform | followup_single_doc | recency | general_chat
    category_ids: list[UUID]
    department_id: UUID | None
    uploader_id: UUID | None
    uploader_name: str | None
    missing_uploader_name: str | None
    document_kinds: list[str]
    include_community: bool
    expanded_query: str | None
    hits: list[Hit]
    grouped_sources: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    top_score: float
    dense_margin: float
    dense_top_score: float
    dense_document_id: UUID | None
    title_matched: bool
    verdict: str
    messages: list[dict[str, Any]]
    refusal: str | None
    error: str | None


@dataclass
class Plan:
    """Everything the streaming router needs."""

    query: str
    language: str
    verdict: str
    top_score: float
    citations: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    refusal: str | None = None
    answer: str = ""
    error: str | None = None
    expanded_query: str | None = None
    dense_margin: float = 0.0
    dense_top_score: float = 0.0
    hits: list[Hit] = field(default_factory=list)

    @property
    def should_call_llm(self) -> bool:
        return self.refusal is None and bool(self.messages)


def build_rerank_shortlist(
    fused_hits: list[Hit],
    dense_sorted: list[Hit],
    *,
    limit: int,
    force_dense_top: int = 3,
) -> list[Hit]:
    """
    Guarantee the top ``force_dense_top`` dense hits enter the rerank shortlist,
    then fill remaining slots up to ``limit`` from the RRF-fused ranking.
    """
    cap = max(1, limit)
    shortlist: list[Hit] = []
    seen: set[UUID] = set()

    for hit in dense_sorted[: min(force_dense_top, cap)]:
        if hit.chunk_id not in seen:
            shortlist.append(hit)
            seen.add(hit.chunk_id)

    for hit in fused_hits:
        if len(shortlist) >= cap:
            break
        if hit.chunk_id not in seen:
            shortlist.append(hit)
            seen.add(hit.chunk_id)

    return shortlist


def _strip_chunk_header(text: str) -> str:
    if text.startswith("[") and "\n" in text:
        first, rest = text.split("\n", 1)
        if first.endswith("]"):
            return rest.strip()
    return text.strip()


def _merge_page_texts(chunks: list[Hit]) -> str:
    """Combine multiple chunks from the same page while deduplicating overlap lines."""
    if len(chunks) == 1:
        return chunks[0].content

    parts: list[str] = []
    seen_lines: set[str] = set()
    for idx, hit in enumerate(chunks):
        body = hit.content if idx == 0 else _strip_chunk_header(hit.content)
        kept: list[str] = []
        for line in body.splitlines():
            norm = " ".join(line.split())
            if not norm:
                kept.append("")
                continue
            # Keep Markdown table separator rows and short lines, deduplicate repeated overlap paragraphs
            if len(norm) >= 24 and not norm.startswith("| ---") and norm in seen_lines:
                continue
            seen_lines.add(norm)
            kept.append(line)
        merged = "\n".join(kept).strip()
        if merged:
            parts.append(merged)
    return "\n\n".join(parts)


def group_hits_by_page(hits: list[Hit]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Collapse chunks belonging to the same ``(document_id, page_number)`` into a
    single citation index ``[1]`` so the UI never displays duplicate cards for the
    same page and the LLM receives the full page text under one marker.
    """
    buckets: dict[tuple[UUID, int], list[Hit]] = {}
    order: list[tuple[UUID, int]] = []
    for hit in hits:
        key = (hit.document_id, hit.page_number)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(hit)

    grouped_sources: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for idx, key in enumerate(order, start=1):
        group = buckets[key]
        lead = max(group, key=lambda h: h.score)
        merged_content = _merge_page_texts(group)
        grouped_sources.append(
            {
                "index": idx,
                "hit": lead,
                "content": merged_content,
            }
        )
        citations.append(lead.citation(idx))

    return grouped_sources, citations


def _substantive_history(history: list[dict[str, str]]) -> list[dict[str, str]]:
    """Ignore greeting/refusal turns when deciding whether follow-up context exists."""
    out: list[dict[str, str]] = []
    for turn in history:
        verdict = (turn.get("verdict") or "").lower()
        if verdict in ("conversational", "no_evidence"):
            continue
        content = (turn.get("content") or "").strip()
        if not content:
            continue
        if turn.get("role") == "user" and smalltalk.classify(content) is not None:
            continue
        out.append(turn)
    return out


_GENERIC_TITLE_WORDS = {
    "the", "and", "for", "from", "with", "tell", "about", "what", "when",
    "where", "how", "details", "detail", "explain", "show", "give",
    "latest", "update", "please", "bolo", "koto", "kobe",
    "opening", "hours", "hour", "time", "timing", "timings", "rules", "rule",
    "notice", "circular", "policy", "policies", "guideline", "guidelines",
    "procedure", "request", "form", "schedule", "routine", "date", "dates",
    "room", "number", "office", "university", "campus", "student", "students",
    "2024", "2025", "2026", "2027", "spring", "fall", "summer",
}


def _query_matches_title(query: str, hit: Hit) -> bool:
    """True when the query directly names distinctive topic tokens from a document's title."""
    title_text = f"{hit.title_en} {hit.title_bn or ''}".lower()
    q_tokens = [
        t for t in re.findall(r"[a-z0-9\u0980-\u09FF]{3,}", query.lower())
        if t not in _GENERIC_TITLE_WORDS
    ]
    if not q_tokens:
        return False
    hits_in_title = sum(1 for t in q_tokens if t in title_text)
    return hits_in_title >= min(2, len(q_tokens))


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------

async def detect_node(state: AgentState) -> AgentState:
    query = state["query"]
    detected = detect_language(query)
    preferred = (state.get("preferred_lang") or "auto").lower()
    explicit = explicit_language_request(query)

    state["input_language"] = detected
    if explicit in ("bn", "en", "banglish"):
        state["language"] = explicit
    elif preferred in ("bn", "en"):
        state["language"] = preferred
    else:
        state["language"] = detected

    prior_chunks = state.get("previous_chunk_ids") or []
    prior_pages = state.get("previous_doc_pages") or []
    prior_docs = state.get("previous_docs") or []
    sub_hist = _substantive_history(state.get("history") or [])
    has_prior = (
        bool(prior_chunks)
        or bool(prior_pages)
        or bool(prior_docs)
        or any(m.get("role") == "assistant" for m in sub_hist)
    )

    # Auto-detect when an unscoped query names an uploader (e.g. "Dr. Farhana
    # upload summary" or "Mr. Rahim upload summarry") so we filter strictly to
    # that person's uploads instead of mixing in everyone else's files.
    state["missing_uploader_name"] = None
    if not state.get("uploader_id"):
        try:
            matched_id, matched_name, unmatched_name = await resolve_mentioned_uploader(query)
        except Exception as exc:  # noqa: BLE001 - safe fallback when pool unavailable in unit tests
            log.debug("uploader name resolution skipped: %s", exc)
            matched_id, matched_name, unmatched_name = None, None, None
        if matched_id is not None:
            state["uploader_id"] = matched_id
            state["uploader_name"] = matched_name
        elif unmatched_name is not None:
            state["missing_uploader_name"] = unmatched_name
            state["selected_prior_doc_id"] = None
            state["route_mode"] = "uploader_missing"
            return state

    has_scope_filters = bool(
        (state.get("category_ids") or [])
        or state.get("department_id")
        or state.get("uploader_id")
        or (state.get("document_kinds") or [])
    )
    has_prior_docs = bool(prior_chunks or prior_pages or prior_docs)

    state["selected_prior_doc_id"] = None
    selected_prior_doc = detect_prior_doc_selection(query, prior_docs)
    is_transform, req_lang = detect_followup_transform(query, has_prior_context=has_prior)
    if selected_prior_doc is not None:
        state["route_mode"] = "followup_single_doc"
        state["selected_prior_doc_id"] = selected_prior_doc
        if req_lang in ("bn", "en", "banglish"):
            state["language"] = req_lang
    elif is_transform:
        state["route_mode"] = "followup_transform"
        if req_lang in ("bn", "en", "banglish"):
            state["language"] = req_lang
    elif is_uploader_overview_query(query, has_uploader_scope=bool(state.get("uploader_id"))):
        state["route_mode"] = "uploader_overview"
    elif is_recency_query(query):
        state["route_mode"] = "recency"
    elif is_general_chat(
        query, has_scope_filters=has_scope_filters, has_prior_docs=has_prior_docs
    ):
        state["route_mode"] = "general_chat"
    else:
        state["route_mode"] = "standard"

    return state


async def expand_node(state: AgentState) -> AgentState:
    """
    Conditionally rewrite / expand the query using TokenHarbor's fast model ONLY
    when genuinely needed:
      * Never runs for ``followup_transform`` or ``recency`` routes (0ms).
      * Ignores prior greeting-only turns ("hi").
      * Runs when the user wrote Bengali/Banglish OR a short/anaphoric follow-up
        to a prior substantive answer.
    """
    state["expanded_query"] = None
    if state.get("route_mode") != "standard":
        return state

    if not llm.available():
        return state

    query = state["query"]
    input_lang = state.get("input_language", "en")
    sub_hist = _substantive_history(state.get("history") or [])

    needs_followup_rewrite = bool(sub_hist) and (
        len(query.split()) <= 10 or bool(_ANAPHORA_RE.search(query))
    )
    needs_bilingual_rewrite = input_lang in ("bn", "banglish")

    if not needs_followup_rewrite and not needs_bilingual_rewrite:
        return state

    hist_block = ""
    if sub_hist:
        turns = "\n".join(
            f"{m['role'].upper()}: {m['content'][:320]}" for m in sub_hist[-4:]
        )
        hist_block = f"Recent conversation:\n{turns}\n\n"
    prior_docs = state.get("previous_docs") or []
    if prior_docs:
        doc_lines = "\n".join(
            f"[{d['index']}] {d['title_en']}" for d in prior_docs[:8] if d.get("title_en")
        )
        if doc_lines:
            hist_block += f"Documents currently under discussion:\n{doc_lines}\n\n"

    try:
        result = await llm.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Rewrite the user's latest message into a standalone, concise "
                        "English keyword search query for Bangladeshi university documents "
                        "(notices, fees, routines, syllabi, hall/campus rules). "
                        "If it is a follow-up, carry over the exact subject/document from "
                        "the recent conversation. Preserve course codes, numbers, dates, "
                        "and office names. Output ONLY the search query — no quotes."
                    ),
                },
                {
                    "role": "user",
                    "content": f"{hist_block}Latest message: {query}",
                },
            ],
            tier="fast",
            temperature=0.0,
            max_tokens=56,
            timeout=12.0,
        )
        candidate = result.text.strip().strip('"').splitlines()[0][:200]
        if candidate and candidate.lower() != query.lower():
            state["expanded_query"] = candidate
    except Exception as exc:  # noqa: BLE001 - optional step
        log.info("query expansion skipped: %s", exc)

    return state


async def retrieve_node(state: AgentState) -> AgentState:
    route_mode = state.get("route_mode", "standard")

    # --- Fast Path 0: Natural general / casual chat OR unknown named uploader ----
    if route_mode in ("general_chat", "uploader_missing"):
        state["hits"] = []
        state["grouped_sources"] = []
        state["citations"] = []
        state["top_score"] = 0.0
        state["dense_margin"] = 0.0
        state["dense_top_score"] = 0.0
        state["title_matched"] = False
        log.info("%s: skipped search (0ms)", route_mode)
        return state

    # --- Fast Path 1a: User selected a specific prior document (#1, title match) ---
    if route_mode == "followup_single_doc" and state.get("selected_prior_doc_id"):
        target_doc = state["selected_prior_doc_id"]
        assert target_doc is not None
        hits = await fetch_document_chunks(target_doc, max_chunks=8)
        grouped, citations = group_hits_by_page(hits)
        state["hits"] = hits
        state["grouped_sources"] = grouped
        state["citations"] = citations
        state["top_score"] = 1.0 if hits else 0.0
        state["dense_margin"] = 1.0 if hits else 0.0
        state["dense_top_score"] = 1.0 if hits else 0.0
        state["title_matched"] = bool(hits)
        log.info(
            "followup_single_doc: loaded %d chunks for doc=%s (0ms embed)",
            len(hits),
            target_doc,
        )
        return state

    # --- Fast Path 1b: Conversational transform / elaboration follow-up -----
    if route_mode == "followup_transform":
        prior_pages = state.get("previous_doc_pages") or []
        prior_ids = state.get("previous_chunk_ids") or []
        # Reload ALL previously cited documents fairly (per-page cap inside SQL)
        # so multi-document answers (e.g. 8 recent notices) NEVER drop doc #8!
        hits = (
            await fetch_hits_by_doc_pages(prior_pages, max_total_chunks=32)
            if prior_pages
            else await fetch_hits_by_chunk_ids(prior_ids)
        )
        unique_docs = list(dict.fromkeys(h.document_id for h in hits))
        if len(unique_docs) == 1:
            full_doc = await fetch_document_chunks(unique_docs[0], max_chunks=14)
            if full_doc:
                hits = full_doc
        grouped, citations = group_hits_by_page(hits)
        state["hits"] = hits
        state["grouped_sources"] = grouped
        state["citations"] = citations
        state["top_score"] = 1.0
        state["dense_margin"] = 1.0
        state["dense_top_score"] = 1.0
        state["title_matched"] = True
        log.info(
            "followup_transform: reused %d chunks -> %d citations (0ms embed)",
            len(hits),
            len(citations),
        )
        return state

    # --- Fast Path 2: Recency / latest updates & Uploader Overview ----------
    if route_mode in ("recency", "uploader_overview"):
        hits = await fetch_recent_hits(
            category_ids=state.get("category_ids") or [],
            department_id=state.get("department_id"),
            document_kinds=state.get("document_kinds") or [],
            include_community=state.get("include_community", True),
            uploader_id=state.get("uploader_id"),
            limit=max(settings.final_context_chunks, 8),
        )
        # When summarizing a specific Teacher/Staff member's uploads (1-3 docs),
        # expand their documents so the summary covers abstract, methods & key points
        # instead of only page-1 title chunks!
        if route_mode == "uploader_overview" and hits:
            doc_ids = list(dict.fromkeys(h.document_id for h in hits))
            if len(doc_ids) <= 3:
                per_doc = 12 if len(doc_ids) == 1 else 4
                expanded_hits: list[Hit] = []
                for did in doc_ids:
                    doc_chunks = await fetch_document_chunks(did, max_chunks=per_doc)
                    if doc_chunks:
                        expanded_hits.extend(doc_chunks)
                if expanded_hits:
                    hits = expanded_hits

        grouped, citations = group_hits_by_page(hits)
        state["hits"] = hits
        state["grouped_sources"] = grouped
        state["citations"] = citations
        state["top_score"] = 1.0 if hits else 0.0
        state["dense_margin"] = 1.0 if hits else 0.0
        state["dense_top_score"] = 1.0 if hits else 0.0
        state["title_matched"] = bool(hits)
        log.info("%s: fetched %d chunks -> %d citations (0ms embed)", route_mode, len(hits), len(citations))
        return state

    # --- Standard Hybrid Retrieval + Single-Pass Embedding ------------------
    query = state["query"]
    expanded = state.get("expanded_query")
    input_lang = state.get("input_language", "en")

    # Avoid slow double-embedding when an English follow-up was rewritten into a
    # single clean standalone query; keep both legs for Bengali/Banglish so both
    # native script FTS and English vectors contribute (embedded in 1 batch!).
    if expanded and input_lang == "en":
        queries = [expanded]
    elif expanded:
        queries = [query, expanded]
    else:
        queries = [query]

    pool_limit = max(settings.retrieval_candidates, settings.rerank_candidates)
    started = time.perf_counter()
    hits = await hybrid_search(
        queries,
        category_ids=state.get("category_ids") or [],
        department_id=state.get("department_id"),
        document_kinds=state.get("document_kinds") or [],
        include_community=state.get("include_community", True),
        uploader_id=state.get("uploader_id"),
        limit=pool_limit,
        per_query_limit=pool_limit,
    )
    search_seconds = time.perf_counter() - started
    pool_size = len(hits)

    dense_sorted = sorted(hits, key=lambda hit: hit.dense_score, reverse=True)
    dense_document_id = dense_sorted[0].document_id if dense_sorted else None
    dense_margin = 0.0
    if dense_sorted:
        best_other = next(
            (
                hit.dense_score
                for hit in dense_sorted
                if hit.document_id != dense_document_id
            ),
            0.0,
        )
        dense_margin = dense_sorted[0].dense_score - best_other

    # Fixed shortlist: dense top-3 are ALWAYS force-included!
    shortlist = build_rerank_shortlist(
        hits,
        dense_sorted,
        limit=settings.rerank_candidates,
        force_dense_top=3,
    )

    # Keep active conversation documents in the shortlist on follow-up turns so
    # the reranker can always score the document(s) currently under discussion.
    prior_pages = state.get("previous_doc_pages") or []
    if prior_pages and len(prior_pages) <= 3 and (
        _ANAPHORA_RE.search(query) or len(query.split()) <= 10
    ):
        prior_hits = await fetch_hits_by_doc_pages(
            prior_pages, max_total_chunks=4, per_page_limit=2
        )
        seen_ids = {h.chunk_id for h in shortlist}
        for ph in prior_hits:
            if ph.chunk_id not in seen_ids:
                shortlist.append(ph)
                seen_ids.add(ph.chunk_id)

    rerank_query = expanded or query
    if expanded and input_lang == "banglish":
        rerank_query = f"{query} ({expanded})"

    rerank_started = time.perf_counter()
    hits = await rerank(rerank_query, shortlist, top_n=settings.final_context_chunks)
    rerank_seconds = time.perf_counter() - rerank_started
    log.info(
        "retrieved: pool=%d shortlist=%d search=%.2fs rerank=%.2fs",
        pool_size,
        len(shortlist),
        search_seconds,
        rerank_seconds,
    )

    true_top_score = max((h.score for h in hits), default=0.0)

    if (
        hits
        and true_top_score < settings.rerank_t_high
        and dense_margin >= settings.rerank_min_margin
        and dense_document_id is not None
        and hits[0].document_id != dense_document_id
    ):
        for index, hit in enumerate(hits):
            if hit.document_id == dense_document_id:
                if index:
                    hits.insert(0, hits.pop(index))
                break

    title_matched = bool(hits and _query_matches_title(query, hits[0]))

    # Full-document expansion: when the user asks for details/explanation of a
    # specific notice OR one document dominates cleanly, pull sibling chunks so
    # dates, tables, and signatures on the same document are never truncated!
    # P-003: Do NOT attach unrelated low-scoring documents as noise sources.
    if hits and (
        title_matched
        or (_DETAIL_INTENT_RE.search(query) and (true_top_score >= settings.rerank_t_low or dense_margin >= 0.04))
        or dense_margin >= 0.08
    ):
        lead_doc = hits[0].document_id
        lead_score = max(hits[0].score, true_top_score)
        siblings = await fetch_document_chunks(lead_doc, max_chunks=6)
        if siblings:
            for sib in siblings:
                sib.score = lead_score
                sib.reranked = hits[0].reranked
            if title_matched:
                # User named a specific document — only include other docs if genuinely high-scoring
                other_hits = [
                    h
                    for h in hits
                    if h.document_id != lead_doc and h.score >= settings.rerank_t_high
                ][:1]
            else:
                other_hits = [
                    h
                    for h in hits
                    if h.document_id != lead_doc
                    and h.score >= max(settings.rerank_t_high, lead_score - 0.30)
                ][:2]
            hits = siblings + other_hits

    grouped, citations = group_hits_by_page(hits)

    state["hits"] = hits
    state["grouped_sources"] = grouped
    state["citations"] = citations
    state["top_score"] = true_top_score
    state["dense_margin"] = dense_margin
    state["dense_top_score"] = dense_sorted[0].dense_score if dense_sorted else 0.0
    state["dense_document_id"] = dense_document_id
    state["title_matched"] = title_matched
    return state


async def grade_node(state: AgentState) -> AgentState:
    """Calibrated confidence gate (fast — avoids redundant YES/NO LLM round-trips)."""
    route_mode = state.get("route_mode", "standard")
    hits = state.get("hits") or []

    if route_mode == "general_chat":
        state["verdict"] = "conversational"
        return state

    if route_mode == "uploader_missing":
        state["verdict"] = "no_evidence"
        return state

    if route_mode in ("followup_transform", "followup_single_doc"):
        state["verdict"] = "grounded" if (hits or _substantive_history(state.get("history") or [])) else "no_evidence"
        return state

    if route_mode in ("recency", "uploader_overview"):
        state["verdict"] = "grounded" if hits else "no_evidence"
        return state

    if not hits:
        state["verdict"] = "no_evidence"
        return state

    top = state.get("top_score", 0.0)
    reranked = bool(any(h.reranked for h in hits))
    t_low = settings.rerank_t_low if reranked else settings.t_low
    t_high = settings.rerank_t_high if reranked else settings.t_high
    dense_top = state.get("dense_top_score", 0.0)
    dense_margin = state.get("dense_margin", 0.0)

    if not reranked:
        # Fast no-reranker production mode: enforce cosine similarity floor so
        # unrelated missing topics still trigger honest refusals & Knowledge Gaps.
        # gemini-embedding-001 produces higher baseline cosine scores (~0.55–0.65
        # even between unrelated academic docs) than local Qwen/BGE models.
        try:
            is_gemini = active_embedding_backend() == "gemini"
        except Exception:  # noqa: BLE001
            is_gemini = False

        if dense_top > 0.0:
            grounded_floor = 0.72 if is_gemini else 0.56
            hybrid_dense_floor = 0.66 if is_gemini else 0.48
            title_dense_floor = 0.58 if is_gemini else 0.44
            weak_dense_floor = 0.64 if is_gemini else 0.45

            if (
                dense_top >= grounded_floor
                or (top >= t_high and dense_top >= hybrid_dense_floor)
                or (state.get("title_matched") and dense_top >= title_dense_floor)
            ):
                state["verdict"] = "grounded"
                return state
            if dense_top >= weak_dense_floor and top >= t_low:
                state["verdict"] = "weak"
                return state
            state["verdict"] = "no_evidence"
            return state
        if top >= t_high or state.get("title_matched"):
            state["verdict"] = "grounded"
            return state
        state["verdict"] = "weak" if top >= t_low else "no_evidence"
        return state

    if top >= t_high or (state.get("title_matched") and top >= 0.08):
        state["verdict"] = "grounded"
        return state

    if top >= t_low:
        state["verdict"] = "weak"
        return state

    dense_rescue = (
        (
            (dense_top >= settings.rerank_dense_floor and dense_margin >= settings.rerank_min_margin)
            or dense_top >= 0.56
        )
        and any(hit.document_id == state.get("dense_document_id") for hit in hits)
    )
    state["verdict"] = "weak" if dense_rescue else "no_evidence"
    return state


async def refuse_node(state: AgentState) -> AgentState:
    named_uploader = state.get("missing_uploader_name") or (
        state.get("uploader_name") if state.get("route_mode") == "uploader_overview" else None
    )
    if named_uploader:
        if state.get("language") in ("bn", "banglish"):
            state["refusal"] = (
                f"আর্কাইভে **{named_uploader}**-এর আপলোড করা কোনো অনুমোদিত ডকুমেন্ট এখনো "
                "পাওয়া যায়নি। বিষয়টি স্বয়ংক্রিয়ভাবে **অ্যাডমিন ও সংশ্লিষ্ট স্টাফদের** কাছে "
                "নোটিফিকেশন হিসেবে পাঠানো হয়েছে — ডকুমেন্টটি আপলোড হলেই আপনি সাথে সাথে "
                "নোটিফিকেশন পাবেন।"
            )
        else:
            state["refusal"] = (
                f"I couldn't find any approved documents uploaded by **{named_uploader}** "
                "in the university archive yet. I've automatically notified **University "
                "Staff & Administrators** — you'll get a bell notification as soon as it "
                "is uploaded."
            )
    else:
        state["refusal"] = REFUSALS.get(state["language"], REFUSALS["en"])
    state["messages"] = []
    # Never show contradictory "Verified Sources" cards beneath a refusal!
    state["citations"] = []
    state["grouped_sources"] = []
    state["hits"] = []
    return state


async def compose_node(state: AgentState) -> AgentState:
    verdict = state.get("verdict", "no_evidence")
    if verdict == "no_evidence":
        return await refuse_node(state)

    now_context = smalltalk.format_current_datetime_context()

    route_mode = state.get("route_mode", "standard")
    if route_mode == "general_chat":
        system = (
            "You are UnVerse, a warm, friendly, sharp bilingual AI assistant for a "
            "Bangladeshi university. Right now the user is having a casual conversation "
            "or asking a general-knowledge, study, coding, or writing question — not "
            "looking up a specific official notice.\n\n"
            f"Current real-world date & time: {now_context}\n\n"
            "Rules:\n"
            "1. Respond naturally, warmly, and concisely in a helpful conversational tone.\n"
            "2. Always use the exact current date & time above if the user asks about "
            "today's date, day of the week, or current time.\n"
            "3. Remember and use details from the conversation history below.\n"
            "4. STRICT INSTITUTIONAL GUARD: Never invent or guess official university "
            "facts (fees, exam rooms, dates, deadlines, Wi-Fi passwords, office policies, "
            "or circulars). If they ask for an official university policy or figure, "
            "politely explain you need to check the official archive for that and ask "
            "them to mention the topic/course/notice name.\n"
            "5. Do NOT fabricate bracketed citations like [1] in general chat.\n"
            f"6. {answer_language_instruction(state['language'])}"
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for turn in (state.get("history") or [])[-6:]:
            role = turn.get("role")
            content = (turn.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content[:2200]})
        messages.append({"role": "user", "content": state["query"]})
        state["messages"] = messages
        return state

    grouped = state.get("grouped_sources") or []
    if not grouped and state.get("hits"):
        grouped, citations = group_hits_by_page(state["hits"])
        state["grouped_sources"] = grouped
        state["citations"] = citations

    extra_guidance = ""
    if route_mode == "uploader_overview":
        extra_guidance = (
            "\nThe user has explicitly scoped this chat to a specific Teacher or Staff member's "
            "uploaded documents and is asking for a summary, overview, or explanation of what they "
            "uploaded. Provide a clear, well-structured summary of EVERY document represented in the "
            "numbered sources below — covering its title, main topic/purpose, key details or sections, "
            "and dates (if stated), citing each fact accurately with [1], [2], etc. "
            "Do NOT emit [[NO_EVIDENCE]] unless the sources are genuinely empty."
        )
    elif route_mode == "recency":
        extra_guidance = (
            "\nThe user is asking what latest updates, notices, or documents are available in the archive. "
            "The numbered sources below are already ordered by most recently uploaded first. "
            "Present them in the EXACT same numbered order (1 -> [1], 2 -> [2], ..., N -> [N]) so "
            "list numbers always match citation numbers! Include each document's title, effective date "
            "(if stated), and a concise takeaway, citing each with [1], [2], etc. "
            "At the end, briefly mention they can ask for details about any item by number or name."
        )
    elif route_mode == "followup_transform":
        extra_guidance = (
            "\nThe user is following up on the EXACT documents from our conversation below "
            "(such as translating, summarizing, simplifying, or asking for full details). "
            "Cover EVERY relevant numbered source below — do NOT drop earlier documents or "
            "switch to only one document unless the user asked for a specific one. "
            "When asked for details ('details', 'in detail', 'bistarito', 'information gula'), "
            "provide thorough concrete facts (dates, fees, rooms, rules, deadlines, offices) "
            "from each numbered source with inline citations [1], [2], etc."
        )
    elif route_mode == "followup_single_doc":
        extra_guidance = (
            "\nThe user asked specifically about the document below from our ongoing conversation. "
            "Provide a complete, well-structured answer with all key dates, numbers, fees, rules, "
            "and contact details from this document, citing it with [1]."
        )
    elif verdict == "weak":
        extra_guidance = (
            "\nThe retrieved excerpts may only partially cover the question. Answer "
            "whatever IS clearly stated in the sources with citations, and briefly mention "
            "anything not covered instead of guessing."
        )

    def _source_block(entry: dict[str, Any]) -> str:
        i = entry["index"]
        hit: Hit = entry["hit"]
        content: str = entry["content"]
        title = hit.title_en + (f" / {hit.title_bn}" if hit.title_bn else "")
        authority = (
            "Student Contributed"
            if hit.trust_level == "COMMUNITY"
            else f"Official ({hit.uploader_role or 'University'})"
        )
        meta_parts = [f"page {hit.page_number}", f"Authority: {authority}"]
        if hit.uploader_name:
            meta_parts.append(f"Uploaded by: {hit.uploader_name}")
        if hit.effective_from:
            meta_parts.append(f"Effective: {hit.effective_from}")
        if hit.document_kind and hit.document_kind != "OTHER":
            meta_parts.append(f"Kind: {hit.document_kind.replace('_', ' ').title()}")
        if hit.section_title:
            meta_parts.append(f"Section: {hit.section_title}")
        return f"[{i}] {title} — {' · '.join(meta_parts)}\n{content}"

    sources = "\n\n".join(_source_block(entry) for entry in grouped)

    system = (
        "You are UnVerse, a friendly, sharp bilingual knowledge assistant for a "
        "Bangladeshi university. You help students, teachers, staff, and admins.\n\n"
        f"Current real-world date & time: {now_context}\n\n"
        "Core rules:\n"
        "1. Base all university facts ONLY on the numbered sources below (and the prior "
        "verified conversation). Never invent dates, fees, room numbers, or policies.\n"
        "2. Place an inline citation marker like [1] immediately after factual statements "
        "(dates, fees, rooms, course codes, deadlines, rules). Never cite an index higher "
        "than the highest source number provided.\n"
        "3. Copy numbers, dates, course codes, and room names accurately from the sources. "
        "Use the exact current date, day of the week, and tomorrow's weekday above whenever the "
        "user asks about 'today' (আজ/ajke), 'tomorrow' (কাল/কালকে/klk), 'yesterday', or whether "
        "a class routine / exam / deadline applies right now.\n"
        "4. Conflict priority: if two official sources conflict, treat the source with the "
        "LATER `Effective` date as current truth, state it clearly first, and briefly note "
        "what changed. If a source is `Student Contributed`, mention it is peer-contributed.\n"
        "5. STRICT MISSING-INFORMATION RULE: If the numbered sources below do NOT actually "
        "contain information that answers the user's core question (for example, the sources "
        "are about fees or a different course when the user asked about failing/retaking a "
        f"course), start your response with the exact marker `{NO_EVIDENCE_SENTINEL}` on the "
        "very first character, followed by a concise, helpful 2-3 sentence message in the "
        "user's language explaining that this official policy/information is not yet uploaded "
        "in the university archive and that **University Staff & Administrators have been "
        "automatically notified** so the user will receive an alert once it is uploaded. "
        "Do NOT dump, list, or cite unrelated sources ([1], [2], ...) when the answer is "
        "missing! Only summarize partial details if a source genuinely covers the same topic "
        "and merely omits one minor detail.\n"
        "6. Write naturally and helpfully using clean Markdown (short paragraphs, bullets, "
        "or tables for fee/schedule data). Bold the direct answer.\n"
        f"7. {answer_language_instruction(state['language'])}"
        f"{extra_guidance}\n\n"
        f"Sources:\n{sources}"
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in (state.get("history") or [])[-6:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:2200]})
    messages.append({"role": "user", "content": state["query"]})

    state["messages"] = messages
    return state


# ---------------------------------------------------------------------------
# Graph assembly (LangGraph with true conditional edge + sequential fallback)
# ---------------------------------------------------------------------------

_compiled = None
_use_langgraph: bool | None = None


def _can_use_langgraph() -> bool:
    global _use_langgraph
    if _use_langgraph is None:
        try:
            import langgraph.graph  # type: ignore  # noqa: F401

            _use_langgraph = True
        except ImportError:
            _use_langgraph = False
    return _use_langgraph


def _route_after_grade(state: AgentState) -> str:
    return "refuse" if state.get("verdict") == "no_evidence" else "compose"


def _build_langgraph():
    from langgraph.graph import END, StateGraph  # type: ignore

    graph = StateGraph(AgentState)
    graph.add_node("detect", detect_node)
    graph.add_node("expand", expand_node)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("grade", grade_node)
    graph.add_node("refuse", refuse_node)
    graph.add_node("compose", compose_node)

    graph.set_entry_point("detect")
    graph.add_edge("detect", "expand")
    graph.add_edge("expand", "retrieve")
    graph.add_edge("retrieve", "grade")
    graph.add_conditional_edges(
        "grade",
        _route_after_grade,
        {"refuse": "refuse", "compose": "compose"},
    )
    graph.add_edge("refuse", END)
    graph.add_edge("compose", END)
    return graph.compile()


async def _run_sequential(state: AgentState) -> AgentState:
    state = await detect_node(state)
    state = await expand_node(state)
    state = await retrieve_node(state)
    state = await grade_node(state)
    if _route_after_grade(state) == "refuse":
        return await refuse_node(state)
    return await compose_node(state)


def small_talk_plan(query: str, *, preferred_lang: str = "auto") -> Plan | None:
    """A greeting is answered directly; it never becomes a search query."""
    detected = detect_language(query)
    language = preferred_lang if preferred_lang in ("bn", "en") else detected
    direct = smalltalk.reply(query, language)
    if direct is None:
        return None
    return Plan(
        query=query.strip(),
        language=language,
        verdict="conversational",
        top_score=0.0,
        answer=direct,
    )


async def prepare(
    query: str,
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    uploader_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    preferred_lang: str = "auto",
    history: list[dict[str, str]] | None = None,
    previous_chunk_ids: list[UUID] | None = None,
    previous_doc_pages: list[tuple[UUID, int]] | None = None,
    previous_docs: list[dict[str, Any]] | None = None,
) -> Plan:
    """Run the RAG decision graph and return a Plan for the router to stream."""
    global _compiled

    quick = small_talk_plan(query, preferred_lang=preferred_lang)
    if quick is not None:
        return quick

    state: AgentState = {
        "query": query.strip(),
        "preferred_lang": preferred_lang,
        "history": list(history or []),
        "previous_chunk_ids": list(previous_chunk_ids or []),
        "previous_doc_pages": list(previous_doc_pages or []),
        "previous_docs": list(previous_docs or []),
        "category_ids": category_ids or [],
        "department_id": department_id,
        "uploader_id": uploader_id,
        "document_kinds": list(document_kinds or []),
        "include_community": include_community,
        "verdict": "no_evidence",
        "top_score": 0.0,
    }

    if _can_use_langgraph():
        if _compiled is None:
            _compiled = _build_langgraph()
            log.info("LangGraph pipeline compiled")
        result = await _compiled.ainvoke(state)
    else:
        result = await _run_sequential(state)

    return Plan(
        query=result["query"],
        language=result.get("language", "en"),
        verdict=result.get("verdict", "no_evidence"),
        top_score=result.get("top_score", 0.0),
        citations=result.get("citations", []),
        messages=result.get("messages", []),
        refusal=result.get("refusal"),
        error=result.get("error"),
        expanded_query=result.get("expanded_query"),
        dense_margin=result.get("dense_margin", 0.0),
        dense_top_score=result.get("dense_top_score", 0.0),
        hits=result.get("hits", []),
    )


# ---------------------------------------------------------------------------
# Cached + extractive answers
# ---------------------------------------------------------------------------

async def cached_answer(
    query: str,
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    uploader_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    language: str = "en",
    model_id: str = "",
) -> Plan | None:
    if (
        smalltalk.classify(query) is not None
        or smalltalk.is_datetime_query(query)
        or is_recency_query(query)
        or (uploader_id is None and is_general_chat(query))
    ):
        return None
    mode = "llm" if llm.available() else "extractive"
    entry = await answer_cache.get(
        query,
        category_ids=category_ids,
        department_id=department_id,
        uploader_id=uploader_id,
        document_kinds=document_kinds,
        include_community=include_community,
        lang=language,
        mode=mode,
        model_id=model_id if mode == "llm" else "extractive",
    )
    if entry is None:
        return None

    return Plan(
        query=query,
        language=language,
        verdict="cached",
        top_score=1.0,
        citations=entry["citations"],
        messages=[],
        answer=entry["answer"],
    )


def extractive_answer(plan: Plan) -> str:
    """Honest, cited passage fallback when TokenHarbor is unconfigured or down."""
    if plan.verdict == "no_evidence":
        return plan.refusal or REFUSALS.get(plan.language, REFUSALS["en"])
    if plan.verdict == "conversational" and plan.answer:
        return plan.answer
    if not plan.citations:
        return REFUSALS.get(plan.language, REFUSALS["en"])

    if plan.verdict == "weak":
        intro = (
            "**AI synthesis is currently unavailable, and these excerpts may only "
            "partially match your question.** Verify directly in the linked source:"
        )
    else:
        intro = (
            "**AI synthesis is currently unavailable, so here are the matching "
            "official passages** — verbatim and cited:"
        )

    lines = [intro, ""]
    for item in plan.citations[:4]:
        title = item["title_en"]
        if item.get("title_bn"):
            title += f" / {item['title_bn']}"
        eff = f" · Effective {item['effective_from']}" if item.get("effective_from") else ""
        lines.append(
            f"**[{item['index']}] {title}** — page {item['page_number']}{eff}"
        )
        lines.append(f"> {item['snippet']}")
        lines.append("")
    lines.append(
        "_Confirm time-sensitive details with the relevant office. "
        "Click any citation pill or source card to inspect the original page._"
    )
    return "\n".join(lines)


async def remember(
    query: str,
    answer: str,
    plan: Plan,
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    uploader_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    mode: str | None = None,
    model_id: str = "",
) -> None:
    if plan.verdict not in ("grounded", "weak") or is_recency_query(query):
        return
    if not answer.strip():
        return
    if mode is None:
        mode = "llm" if llm.available() else "extractive"
    await answer_cache.put(
        query,
        answer,
        plan.citations,
        category_ids=category_ids,
        department_id=department_id,
        uploader_id=uploader_id,
        document_kinds=document_kinds,
        include_community=include_community,
        lang=plan.language,
        mode=mode,
        model_id=model_id if mode == "llm" else "extractive",
    )
