"""
Small-talk short-circuit.

The retrieval gate is deliberately permissive so that short Banglish questions
("Mirpur bus koto tay chole?") still reach their document. The same
permissiveness means a bare "hi" clears T_LOW; without an LLM key the extractive
fallback then dumps three unrelated passages, which looks broken to the user.

A greeting is not a document question. Answer it directly and keep it out of
retrieval, the answer cache, and the knowledge-gap log. Detection is exact-match
on a normalised query, so "hi, what is the CSE fee?" still goes to retrieval.
"""

from __future__ import annotations

import re
import unicodedata

_SPACE = re.compile(r"\s+")
_STRIP = re.compile(r"[^\w\u0980-\u09FF\s]+", re.UNICODE)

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
    "dhonnobad", "dhonyobad", "dhonnobad", "onek dhonnobad",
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
            "Hi! I'm UniVerse, the university's official document assistant. "
            "Ask me about fees, exam schedules, notices, transcripts, or campus "
            "facilities — in Bangla, English, or Banglish."
        ),
        "bn": (
            "আসসালামু আলাইকুম! আমি UniVerse — বিশ্ববিদ্যালয়ের অফিসিয়াল ডকুমেন্ট "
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
            "I answer only from official university documents. Try: "
            "“What is the CSE semester fee?”, “CSE 301 exam kobe?”, or "
            "“লাইব্রেরি কখন খোলা থাকে?”"
        ),
        "bn": (
            "আমি শুধু বিশ্ববিদ্যালয়ের অফিসিয়াল ডকুমেন্ট থেকে উত্তর দিই। যেমন "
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
    """Return a direct reply for small talk, or None to run retrieval."""
    kind = classify(text)
    if kind is None:
        return None
    lang = "bn" if language in ("bn", "banglish") else "en"
    return _REPLIES[kind][lang]
