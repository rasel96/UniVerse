"""
Small-talk & live date/time short-circuit.

The retrieval gate is deliberately permissive so that short Banglish questions
("Mirpur bus koto tay chole?") still reach their document. A greeting or a
direct question about the current date/time ("ekhon koita baje?", "what is
today's date?") is not a document question: answer it directly with real
Bangladesh Standard Time (UTC+6) and keep it out of retrieval, the answer
cache, and the knowledge-gap log.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

_BST = timezone(timedelta(hours=6))

_BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
_BN_DAYS = [
    "সোমবার",
    "মঙ্গলবার",
    "বুধবার",
    "বৃহস্পতিবার",
    "শুক্রবার",
    "শনিবার",
    "রবিবার",
]
_BN_MONTHS = [
    "",
    "জানুয়ারি",
    "ফেব্রুয়ারি",
    "মার্চ",
    "এপ্রিল",
    "মে",
    "জুন",
    "জুলাই",
    "আগস্ট",
    "সেপ্টেম্বর",
    "অক্টোবর",
    "নভেম্বর",
    "ডিসেম্বর",
]

_SPACE = re.compile(r"\s+")
_STRIP = re.compile(r"[^\w\u0980-\u09FF\s]+", re.UNICODE)

# Direct real-world current date/time queries (EN / BN / Banglish)
_DATETIME_QUERY_RE = re.compile(
    r"(?:\b(?:what(?:'s|s|\s+is)?\s+(?:the\s+)?(?:current\s+)?(?:date|time|day)|"
    r"current\s+(?:date|time|date\s+and\s+time)|"
    r"(?:time|date)\s+(?:right\s+)?now|"
    r"(?:do\s+you\s+know\s+)?today(?:'s|s)?\s+(?:date|day)|"
    r"what\s+day\s+is\s+(?:it|today)|"
    r"which\s+(?:day|date|month|year)\s+is\s+(?:it|today)|"
    r"tell\s+me\s+(?:the\s+)?(?:current\s+)?(?:time|date)|"
    r"(?:ekhon|akhon|ekhn)\s+(?:koita|koyta|koto|kota|ki)\s*(?:baje|somoy|shomoy|time)|"
    r"(?:ekhon|akhon|ekhn)\s+(?:time|somoy|shomoy)\s+koto|"
    r"(?:koita|koyta|kota)\s+baje|"
    r"(?:somoy|shomoy|time)\s+koto|"
    r"(?:aj|ajke|aaj|ajker)\s+(?:koto\s+tarikh|ki\s+bar|ki\s+tarikh|tarikh\s+koto|date\s+koto|kon\s+bar|(?:date|tarikh)\s+(?:ki|koto|jano|bolo))|"
    r"(?:tarikh|date)\s+(?:koto|jano)\b|"
    r"(?:aj|ajke|ajker)\s+(?:date|tarikh)\b)\b|"
    r"এখন\s*(?:কয়টা|কয়টা|কত)\s*(?:বাজে|সময়|সময়)|"
    r"(?:কয়টা|কয়টা)\s*বাজে|"
    r"বর্তমান\s*(?:সময়|সময়|তারিখ)|"
    r"আজ(?:কে|কের)?\s*(?:কত\s*তারিখ|তারিখ\s*(?:কত|কী|কি|জানো|জানেন)|কী\s*বার|কি\s*বার|কোন\s*বার))",
    re.IGNORECASE,
)

# Never treat university event schedules/timings/deadlines as "current clock time"
_EVENT_TIME_GUARD_RE = re.compile(
    r"(?:\b(?:exam|exams|midterm|final|class|classes|routine|schedule|bus|shuttle|"
    r"transport|library|office|canteen|hall|hostel|fee|tuition|deadline|submission|"
    r"registration|admission|holiday|eid|puja|vacation|course|semester|notice|"
    r"circular|result|lab|quiz|viva|defense|opening|closing|open|close|start|end|"
    r"porikkha|parikkha|bhorti|chuti|beton|khule|bondho)\b|"
    r"পরীক্ষা|ক্লাস|রুটিন|বাস|লাইব্রেরি|অফিস|ফি|বেতন|ভর্তি|ছুটি|নোটিশ|সেমিস্টার|খোলা|বন্ধ)",
    re.IGNORECASE,
)

_GREETING = {
    # English
    "hi", "hi there", "hello", "hello there", "hey", "hey there", "yo",
    "good morning", "good afternoon", "good evening", "good night",
    # Banglish
    "salam", "salaam", "assalamu alaikum", "assalamualaikum",
    "assalamu alaikum wa rahmatullah", "kemon acho", "kemon achen",
    "kmn acho", "kmn achen", "ki obostha", "valo acho", "bhalo acho",
    # Bengali
    "আসসালামু আলাইকুম", "আসসালামুয়ালাইকুম", "ওয়ালাইকুম আসসালাম",
    "হ্যালো", "হাই", "শুভ সকাল", "শুভ সন্ধ্যা", "কেমন আছেন", "কেমন আছো",
    "কি খবর", "কী খবর",
}

_THANKS = {
    "thanks", "thank you", "thank u", "thx", "many thanks",
    "dhonnobad", "dhonyobad", "onek dhonnobad",
    "ধন্যবাদ", "অনেক ধন্যবাদ", "থ্যাংকস", "থ্যাংক ইউ",
}

_BYE = {
    "bye", "goodbye", "good bye", "see you", "take care",
    "allah hafez", "khoda hafez", "আল্লাহ হাফেজ", "বিদায়",
}

_HELP = {
    "help", "who are you", "what can you do", "what do you do",
    "tumi ke", "apni ke", "ki korte paro", "ki korte paren",
    "তুমি কে", "আপনি কে", "কি করতে পারো", "কী করতে পারো", "সাহায্য",
}

_ACK = {"ok", "okay", "k", "hmm", "hmmm", "test", "testing"}

_REPLIES: dict[str, dict[str, str]] = {
    "greeting": {
        "en": (
            "Hi! I'm UnVerse, the university's official document assistant. "
            "Ask me about fees, exam schedules, notices, transcripts, or campus "
            "facilities — in Bangla, English, or Banglish."
        ),
        "bn": (
            "আসসালামু আলাইকুম! আমি UnVerse — বিশ্ববিদ্যালয়ের অফিসিয়াল ডকুমেন্ট "
            "সহকারী। ফি, পরীক্ষার রুটিন, নোটিশ, ট্রান্সক্রিপ্ট বা ক্যাম্পাস সুবিধা "
            "নিয়ে বাংলা, ইংরেজি বা Banglish-এ জিজ্ঞাসা করুন।"
        ),
    },
    "thanks": {
        "en": (
            "You're welcome! Ask me anything else about fees, exams, routines, "
            "or campus services."
        ),
        "bn": (
            "আপনাকে স্বাগতম! ফি, পরীক্ষা, রুটিন বা ক্যাম্পাস সেবা নিয়ে আরও কিছু "
            "জানতে চাইলে জিজ্ঞাসা করুন।"
        ),
    },
    "bye": {
        "en": "Goodbye! Come back whenever you need something from the official documents.",
        "bn": "বিদায়! অফিসিয়াল ডকুমেন্ট থেকে কিছু জানতে চাইলে আবার আসুন।",
    },
    "help": {
        "en": (
            "I answer from verified university documents and campus profiles. Try: "
            "“What is the CSE semester fee?”, “CSE 301 exam kobe?”, or "
            "“লাইব্রেরি কখন খোলা থাকে?”"
        ),
        "bn": (
            "আমি বিশ্ববিদ্যালয়ের যাচাইকৃত অফিসিয়াল ডকুমেন্ট থেকে উত্তর দিই। যেমন "
            "জিজ্ঞাসা করতে পারেন: “সিএসই সেমিস্টার ফি কত?”, “সিএসই ৩০১ পরীক্ষা "
            "কবে?”, “লাইব্রেরি কখন খোলা থাকে?”"
        ),
    },
    "ack": {
        "en": (
            "I'm here. Ask me a question about fees, exams, notices, or campus "
            "services whenever you're ready."
        ),
        "bn": (
            "আমি প্রস্তুত। ফি, পরীক্ষা, নোটিশ বা ক্যাম্পাস সেবা নিয়ে যখন খুশি "
            "জিজ্ঞাসা করুন।"
        ),
    },
}

_GROUPS: tuple[tuple[str, set[str]], ...] = (
    ("greeting", _GREETING),
    ("thanks", _THANKS),
    ("bye", _BYE),
    ("help", _HELP),
    ("ack", _ACK),
)


def current_bst_now() -> datetime:
    """Return the current live time in Bangladesh Standard Time (UTC+6)."""
    return datetime.now(_BST)


def format_current_datetime_context(now: datetime | None = None) -> str:
    """Formatted real-time clock + relative day string injected into every LLM prompt."""
    dt = now or current_bst_now()
    tomorrow = dt + timedelta(days=1)
    yesterday = dt - timedelta(days=1)
    hour12 = dt.strftime("%I").lstrip("0") or "12"
    time_12 = f"{hour12}:{dt.strftime('%M %p')}"
    return (
        f"Today is {dt.strftime('%A, %d %B %Y')} "
        f"(tomorrow is {tomorrow.strftime('%A, %d %B %Y')}; "
        f"yesterday was {yesterday.strftime('%A, %d %B %Y')}) · "
        f"Current time: {time_12} ({dt.strftime('%H:%M')} Bangladesh Standard Time, UTC+6)"
    )


def is_datetime_query(text: str) -> bool:
    """True for direct questions about the current clock time or today's date."""
    q = (text or "").strip()
    if not q or len(q.split()) > 14:
        return False
    if _EVENT_TIME_GUARD_RE.search(q):
        return False
    return bool(_DATETIME_QUERY_RE.search(q))


def _bn_period(hour: int) -> str:
    if 5 <= hour < 12:
        return "সকাল"
    if 12 <= hour < 16:
        return "দুপুর"
    if 16 <= hour < 19:
        return "বিকাল"
    if 19 <= hour < 21:
        return "সন্ধ্যা"
    return "রাত"


def reply_datetime(text: str, language: str, *, now: datetime | None = None) -> str | None:
    """Answer direct live date/time queries in EN or BN/Banglish (BST, UTC+6)."""
    if not is_datetime_query(text):
        return None
    dt = now or current_bst_now()
    hour12_int = dt.hour % 12 or 12
    minute_str = dt.strftime("%M")
    ampm = dt.strftime("%p")

    if language in ("bn", "banglish"):
        day_bn = _BN_DAYS[dt.weekday()]
        month_bn = _BN_MONTHS[dt.month]
        date_bn = f"{dt.day} {month_bn} {dt.year}".translate(_BN_DIGITS)
        time_bn = f"{_bn_period(dt.hour)} {hour12_int}:{minute_str}".translate(_BN_DIGITS)
        return (
            f"এখন বাংলাদেশ সময় (BST, UTC+6) অনুযায়ী **{time_bn}** "
            f"({hour12_int}:{minute_str} {ampm}), এবং আজ **{day_bn}, {date_bn}**।"
        )

    return (
        f"The current time in Bangladesh (BST, UTC+6) is "
        f"**{hour12_int}:{minute_str} {ampm}** on **{dt.strftime('%A, %d %B %Y')}**."
    )


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower().strip()
    return _SPACE.sub(" ", _STRIP.sub(" ", text)).strip()


def classify(text: str) -> str | None:
    """Return the small-talk kind, or None when this is a real question."""
    query = normalize(text)
    if not query:
        return None
    for kind, phrases in _GROUPS:
        if query in phrases:
            return kind
    return None


def reply(text: str, language: str) -> str | None:
    """Return a direct reply for small talk or live date/time, or None to run retrieval."""
    dt_ans = reply_datetime(text, language)
    if dt_ans is not None:
        return dt_ans
    kind = classify(text)
    if kind is None:
        return None
    lang = "bn" if language in ("bn", "banglish") else "en"
    return _REPLIES[kind][lang]
