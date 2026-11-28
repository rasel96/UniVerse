"""
Language detection for BN / EN / Banglish.

Runs on every message at zero cost. Script ratio decides Bengali; an
unambiguous romanised-Bengali lexicon catches Banglish WITHOUT misclassifying
ordinary English university questions ("What is the CSE semester fee?").
"""

from __future__ import annotations

import re

_BENGALI = re.compile(r"[\u0980-\u09FF]")
_LATIN_WORD = re.compile(r"[A-Za-z']+")

# Unambiguous romanised Bengali words (NO ordinary English domain nouns like
# "semester", "fee", "class", "routine", "form", "department", "teacher", etc.).
_STRONG_BANGLISH: frozenset[str] = frozenset({
    "ami", "amar", "amake", "amader", "apni", "apnar", "tumi", "tomar",
    "kemon", "kemne", "kmn", "kothay", "kothae", "kokhon", "kokhono", "kobe",
    "keno", "kano", "kivabe", "kibhabe", "korte", "korbo", "korle", "kore",
    "korechi", "korben", "hobe", "hoy", "hoyeche", "hoyni", "ache", "achhe",
    "nai", "nei", "chilo", "theke", "jonno", "janno", "koto", "kotoja",
    "taka", "bhai", "dada", "apu", "khuji", "dekhte", "bolen", "bolo",
    "kii", "hae", "lagbe", "dorkar", "somoy", "shomoy", "klass",
    "porikkha", "porikha", "rutin", "borti", "bhorti", "vorti", "semestar",
    "chole", "jabe", "dite", "nibo", "shuru", "shesh", "bondho", "khola",
    "harano", "harale", "tarikh", "shokal", "bikal", "bortoman", "notun",
    "purono", "chhuti", "chuti", "beton", "britti", "jorimana", "ekhon",
    "akhon", "ajke", "moddhe", "porjonto", "kotha", "bhalo", "valo",
    "obostha", "dhonnobad", "dhonyobad", "onek", "salam", "salaam",
    "assalamu", "alaikum", "assalamualaikum", "hafez", "khoda", "tay",
})

# Short romanised Bengali particles that occasionally appear in English
# acronyms/abbreviations; require at least two Banglish tokens together.
_SOFT_BANGLISH: frozenset[str] = frozenset({
    "ki", "na", "er", "ta", "te", "tk", "kal", "aj", "din", "pore",
})

_ALL_BANGLISH = _STRONG_BANGLISH | _SOFT_BANGLISH


def detect_language(text: str) -> str:
    """Return 'bn', 'en', or 'banglish'."""
    if not text or not text.strip():
        return "en"

    bengali_chars = len(_BENGALI.findall(text))
    letters = sum(1 for ch in text if ch.isalpha())
    if letters and bengali_chars / letters >= 0.25:
        return "bn"

    words = [w.lower() for w in _LATIN_WORD.findall(text)]
    if not words:
        return "en"

    strong_hits = sum(1 for w in words if w in _STRONG_BANGLISH)
    total_hits = sum(1 for w in words if w in _ALL_BANGLISH)

    # One unmistakable Banglish word (e.g. "kobe", "koto", "korle", "dhonnobad")
    if strong_hits >= 1:
        return "banglish"
    # Or at least two soft particles with meaningful ratio (e.g. "CSE 301 er ki?")
    if total_hits >= 2 and (total_hits / len(words)) >= 0.15:
        return "banglish"
    return "en"


def language_name(code: str) -> str:
    return {"bn": "Bengali", "en": "English", "banglish": "Banglish"}.get(code, "English")


def answer_language_instruction(code: str) -> str:
    """Instruction fragment for the synthesis system prompt."""
    if code == "bn":
        return (
            "Answer in Bengali (বাংলা). Keep document names, course codes, and "
            "numbers exactly as they appear in the sources."
        )
    if code == "banglish":
        return (
            "The user wrote in Banglish (romanised Bengali). Answer in natural "
            "Bengali script (বাংলা); keep official English terms, course codes, "
            "and room numbers as written in the documents."
        )
    return "Answer in clear, concise English."
