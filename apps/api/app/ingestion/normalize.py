"""
Post-extraction Bengali & English Markdown normalizer and quality verifier.

Handles:
  * Unicode NFC canonicalization
  * Bengali decomposed nukta canonicalization (ব় -> র, ড় -> ড়, ঢ় -> ঢ়, য় -> য়)
  * Whitespace / control-character cleanup (preserving valid ZWJ/ZWNJ inside Bengali words)
  * GFM Markdown table column normalization
  * VLM repetition-loop stripping (protects against runaway vision generations)
"""

from __future__ import annotations

import re
import unicodedata

# Decomposed Bengali nukta sequences -> canonical precomposed Unicode codepoints
_NUKTA_MAP: tuple[tuple[str, str], ...] = (
    ("\u09ac\u09bc", "\u09b0"),  # ব + ় -> র
    ("\u09a1\u09bc", "\u09dc"),  # ড + ় -> ড়
    ("\u09a2\u09bc", "\u09dd"),  # ঢ + ় -> ঢ়
    ("\u09af\u09bc", "\u09df"),  # য + ় -> য়
)

# Stray control characters (keep \n and \t)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Stray ZWJ/ZWNJ at word boundaries (keep inside Bengali conjuncts)
_EDGE_ZW_RE = re.compile(r"(?:^|(?<=\s))[\u200b-\u200d\ufeff]+|[\u200b-\u200d\ufeff]+(?=\s|$)")
_ZERO_WIDTH_SPACE = "\u200b"


def canonicalize_bengali(text: str) -> str:
    """Normalize Bengali Unicode forms so visually identical strings match identically."""
    if not text:
        return ""
    out = unicodedata.normalize("NFC", text)
    for src, dst in _NUKTA_MAP:
        if src in out:
            out = out.replace(src, dst)
    out = out.replace(_ZERO_WIDTH_SPACE, "").replace("\ufeff", "")
    out = _EDGE_ZW_RE.sub("", out)
    out = _CONTROL_RE.sub("", out)
    return out


def _strip_repetition_loops(lines: list[str]) -> tuple[list[str], bool]:
    """Detect and trim pathological repeated consecutive lines from VLM output."""
    cleaned: list[str] = []
    trimmed = False
    prev: str | None = None
    streak = 0

    for line in lines:
        key = line.strip()
        if key and key == prev:
            streak += 1
            if streak >= 4:
                trimmed = True
                continue
        else:
            prev = key if key else None
            streak = 1
        cleaned.append(line)

    return cleaned, trimmed


def _repair_tables(lines: list[str]) -> list[str]:
    """Normalize GFM pipe tables so every row has the same column count."""
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            out.append(lines[i])
            i += 1
            continue

        block: list[str] = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            block.append(lines[i].strip())
            i += 1

        if len(block) < 2:
            out.extend(block)
            continue

        parsed_rows: list[list[str]] = []
        for row in block:
            trimmed = row.strip()
            if trimmed.startswith("|"):
                trimmed = trimmed[1:]
            if trimmed.endswith("|") and not trimmed.endswith("\\|"):
                trimmed = trimmed[:-1]
            # P-030: preserve escaped pipes `\|` inside cells
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", trimmed)]
            parsed_rows.append(cells)

        width = max(len(r) for r in parsed_rows)
        if width < 2:
            out.extend(block)
            continue

        # Ensure second row is a separator; if not, insert one.
        sep_candidate = parsed_rows[1]
        is_sep = all(bool(re.fullmatch(r":?-{2,}:?", c or "---")) for c in sep_candidate)
        if not is_sep:
            parsed_rows.insert(1, ["---"] * width)

        for idx, row in enumerate(parsed_rows):
            padded = row + ([("---" if idx == 1 else "")] * (width - len(row)))
            out.append("| " + " | ".join(padded[:width]) + " |")

    return out


def normalize_markdown(text: str) -> tuple[str, list[str]]:
    """Return ``(clean_markdown, warnings)``."""
    if not text:
        return "", []

    warnings: list[str] = []
    cleaned = canonicalize_bengali(text)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")

    raw_lines = [line.rstrip() for line in cleaned.split("\n")]
    raw_lines, loop_trimmed = _strip_repetition_loops(raw_lines)
    if loop_trimmed:
        warnings.append("Trimmed repetitive lines emitted during visual extraction.")

    raw_lines = _repair_tables(raw_lines)

    # Collapse 3+ blank lines while keeping paragraph breaks.
    collapsed: list[str] = []
    blank = 0
    for line in raw_lines:
        if not line.strip():
            blank += 1
            if blank > 2:
                continue
        else:
            blank = 0
        collapsed.append(line)

    result = "\n".join(collapsed).strip()
    return result, warnings
