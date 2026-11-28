"""
Contextual hierarchical chunker (Bengali + English aware).

Key guarantees:
  * Preserves ``section_title`` / heading path ACROSS page breaks.
  * Never splits a Markdown table mid-row — oversized tables split by row
    groups with repeated header + separator lines.
  * Recursively splits oversized paragraphs (> target_tokens) on Bengali dari
    (``।``), English sentence boundaries (``. ! ?``), newlines, and token
    windows so no chunk ever silently truncates inside an embedding model.
  * Prepends a compact zero-cost Contextual Retrieval Header to each chunk
    (Document Title, Kind, Category, Department, Course, Effective Date, Page,
    Section) so isolated table rows and fragments remain highly retrievable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.config import settings
from app.ingestion.extract import ExtractedPage

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# Sentence splitter aware of both Bengali dari (। / ॥) and English (. ! ?)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[।॥.!?])\s+")
_BENGALI_WORD_RE = re.compile(r"[\u0980-\u09FF]+")

_encoder = None
_encoder_failed = False


def count_tokens(text: str) -> int:
    """
    Script-aware token counter for Bengali + English.

    English BPE tokenizers (``cl100k_base``) split every 3-byte UTF-8 Bengali
    character into 2-3 tokens, inflating a 350-word 1-page Bengali notice into
    ~3,500 fake tokens and shredding it into 9 tiny fragments. We therefore
    count Bengali words at ~1.4 tokens/word (matching Qwen3 / SentencePiece
    multilingual tokenizers) and use ``tiktoken`` for the non-Bengali portion.
    """
    global _encoder, _encoder_failed
    if not text:
        return 0

    if not _encoder_failed and _encoder is None:
        try:
            import tiktoken  # type: ignore

            _encoder = tiktoken.get_encoding("cl100k_base")
        except Exception:  # noqa: BLE001
            _encoder_failed = True

    bn_words = _BENGALI_WORD_RE.findall(text)
    if bn_words:
        bn_tokens = int(len(bn_words) * 1.45)
        non_bn = _BENGALI_WORD_RE.sub(" ", text).strip()
        if non_bn:
            if _encoder is not None:
                latin_tokens = len(_encoder.encode(non_bn))
            else:
                latin_tokens = max(1, int(len(non_bn) / 3.8))
        else:
            latin_tokens = 0
        # Enforce a character-based floor so dense symbol/table lines stay bounded.
        return max(1, bn_tokens + latin_tokens, int(len(text) / 6.5))

    if _encoder is not None:
        return len(_encoder.encode(text))
    return max(1, int(len(text) / 3.5))


@dataclass(frozen=True)
class ChunkContext:
    """Document-level metadata woven into every chunk's retrieval header."""

    title_en: str = ""
    title_bn: str | None = None
    category_name: str | None = None
    document_kind: str | None = None
    department_code: str | None = None
    course_code: str | None = None
    effective_from: str | None = None

    def header_line(self, *, page_number: int, section_title: str | None) -> str:
        parts: list[str] = []
        if self.title_en:
            title = self.title_en
            if self.title_bn:
                title += f" / {self.title_bn}"
            parts.append(title)
        if self.document_kind and self.document_kind != "OTHER":
            parts.append(self.document_kind.replace("_", " ").title())
        if self.category_name:
            parts.append(self.category_name)
        if self.department_code:
            parts.append(f"Dept: {self.department_code}")
        if self.course_code:
            parts.append(f"Course: {self.course_code}")
        if self.effective_from:
            parts.append(f"Effective: {self.effective_from}")
        parts.append(f"Page {page_number}")
        if section_title:
            parts.append(f"Section: {section_title[:120]}")
        return f"[{' | '.join(parts)}]" if parts else ""


@dataclass
class Block:
    kind: str  # heading | paragraph | table
    text: str
    level: int = 0


@dataclass
class Chunk:
    index: int
    page_number: int
    section_title: str | None
    markdown: str
    token_count: int


def _parse_blocks(markdown: str) -> list[Block]:
    lines = markdown.replace("\r\n", "\n").split("\n")
    blocks: list[Block] = []
    i = 0

    while i < len(lines):
        line = lines[i]

        if not line.strip():
            i += 1
            continue

        heading = HEADING_RE.match(line)
        if heading:
            blocks.append(
                Block("heading", heading.group(2).strip(), len(heading.group(1)))
            )
            i += 1
            continue

        if line.lstrip().startswith("|"):
            table: list[str] = []
            while i < len(lines):
                candidate = lines[i]
                if candidate.lstrip().startswith("|"):
                    table.append(candidate.rstrip())
                    i += 1
                elif (
                    not candidate.strip()
                    and i + 1 < len(lines)
                    and lines[i + 1].lstrip().startswith("|")
                ):
                    table.append("")
                    i += 1
                else:
                    break
            blocks.append(Block("table", "\n".join(table).strip()))
            continue

        paragraph: list[str] = []
        while i < len(lines):
            candidate = lines[i]
            if (
                not candidate.strip()
                or HEADING_RE.match(candidate)
                or candidate.lstrip().startswith("|")
            ):
                break
            paragraph.append(candidate.rstrip())
            i += 1
        text = "\n".join(paragraph).strip()
        if text:
            blocks.append(Block("paragraph", text))

    return blocks


def _split_table(block: Block, target_tokens: int) -> list[Block]:
    """Split an oversized Markdown table by row groups, repeating the header."""
    rows = [r for r in block.text.split("\n") if r.strip()]
    if len(rows) <= 3:
        return [block]

    header = rows[:2]
    body = rows[2:]
    header_tokens = count_tokens("\n".join(header))

    out: list[Block] = []
    current: list[str] = []
    current_tokens = header_tokens

    for row in body:
        row_tokens = count_tokens(row)
        if current and current_tokens + row_tokens > target_tokens:
            out.append(Block("table", "\n".join(header + current)))
            current = []
            current_tokens = header_tokens
        current.append(row)
        current_tokens += row_tokens

    if current:
        out.append(Block("table", "\n".join(header + current)))
    return out


def _split_long_paragraph(block: Block, target_tokens: int) -> list[Block]:
    """Recursively split an oversized paragraph on lines, Bengali/EN sentences, or words."""
    if count_tokens(block.text) <= target_tokens:
        return [block]

    # Split first by single newlines, then by Bengali/English sentences.
    units: list[str] = []
    for line in block.text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if count_tokens(line) <= target_tokens:
            units.append(line)
        else:
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(line) if s.strip()]
            for sent in sentences:
                if count_tokens(sent) <= target_tokens:
                    units.append(sent)
                else:
                    # Hard word-level split for extremely long unbroken runs
                    words = sent.split()
                    buf: list[str] = []
                    for word in words:
                        candidate = " ".join(buf + [word])
                        if buf and count_tokens(candidate) > target_tokens:
                            units.append(" ".join(buf))
                            buf = [word]
                        else:
                            buf.append(word)
                    if buf:
                        units.append(" ".join(buf))

    out: list[Block] = []
    acc: list[str] = []
    acc_tokens = 0
    for unit in units:
        u_tokens = count_tokens(unit)
        if acc and acc_tokens + u_tokens > target_tokens:
            out.append(Block("paragraph", " ".join(acc)))
            acc = []
            acc_tokens = 0
        acc.append(unit)
        acc_tokens += u_tokens

    if acc:
        out.append(Block("paragraph", " ".join(acc)))
    return out or [block]


def chunk_pages(
    pages: list[ExtractedPage],
    *,
    target_tokens: int | None = None,
    overlap_tokens: int | None = None,
    context: ChunkContext | None = None,
) -> list[Chunk]:
    target = target_tokens or settings.chunk_tokens
    overlap = overlap_tokens or settings.chunk_overlap

    # Reserve token budget for the contextual header when present.
    body_budget = max(120, target - (45 if context else 0))

    chunks: list[Chunk] = []
    index = 0
    # Persist active section across page breaks so page 2+ keeps its heading!
    active_section: str | None = None

    for page in pages:
        if not page.markdown.strip():
            continue

        blocks = _parse_blocks(page.markdown)
        expanded: list[Block] = []
        for block in blocks:
            if block.kind == "table" and count_tokens(block.text) > body_budget:
                expanded.extend(_split_table(block, body_budget))
            elif block.kind == "paragraph" and count_tokens(block.text) > body_budget:
                expanded.extend(_split_long_paragraph(block, body_budget))
            else:
                expanded.append(block)

        chunk_section: str | None = active_section
        current: list[Block] = []
        current_tokens = 0

        def flush() -> None:
            nonlocal index, current, current_tokens, chunk_section
            body = "\n\n".join(b.text for b in current if b.text.strip()).strip()
            if body:
                sec = chunk_section or active_section
                prefix = (
                    context.header_line(page_number=page.page_number, section_title=sec)
                    if context is not None
                    else ""
                )
                full_md = f"{prefix}\n{body}" if prefix else body
                chunks.append(
                    Chunk(
                        index=index,
                        page_number=page.page_number,
                        section_title=sec[:300] if sec else None,
                        markdown=full_md,
                        token_count=count_tokens(full_md),
                    )
                )
                index += 1
            current = []
            current_tokens = 0
            chunk_section = None

        for block in expanded:
            if block.kind == "heading":
                if current_tokens >= body_budget * 0.6:
                    flush()
                active_section = block.text[:300]
                if not current:
                    chunk_section = active_section
                current.append(block)
                current_tokens += count_tokens(block.text)
                continue

            block_tokens = count_tokens(block.text)

            if current and current_tokens + block_tokens > body_budget:
                tail = _overlap_tail(current, overlap)
                flush()
                current = list(tail)
                current_tokens = sum(count_tokens(b.text) for b in tail)
                heading_in_tail = next(
                    (b.text[:300] for b in tail if b.kind == "heading"), None
                )
                chunk_section = heading_in_tail or active_section

            if not current:
                chunk_section = active_section

            current.append(block)
            current_tokens += block_tokens

        flush()

    return chunks


def _overlap_tail(blocks: list[Block], overlap_tokens: int) -> list[Block]:
    """Return trailing blocks whose combined size is roughly ``overlap_tokens``."""
    tail: list[Block] = []
    total = 0
    for block in reversed(blocks):
        if block.kind == "heading":
            break
        size = count_tokens(block.text)
        if total + size > overlap_tokens and tail:
            break
        tail.insert(0, block)
        total += size
        if total >= overlap_tokens:
            break
    return tail
