"""
Universal multi-format bilingual text & visual extractor.

Supports:
  * PDF   — PyMuPDF4LLM layout+table extraction on clean digital pages;
            automatic 300 DPI visual routing for scanned, Bijoy/ANSI,
            broken-CMap, or image-heavy pages (and all pages in `accurate` mode)
  * DOCX  — Body paragraphs, headings, merged-cell Markdown tables,
            headers & footers, plus embedded images routed to OCR/Vision
  * PPTX  — Slide-by-slide Markdown, tables, speaker notes, embedded images
  * XLSX  — Sheet-by-sheet Markdown tables (evaluated formula values)
  * CSV   — Delimiter-sniffed Markdown table
  * HTML  — Semantic cleanup (BeautifulSoup) -> Markdown
  * TXT / MD / JSON — Multi-encoding safe extraction
  * Images (JPG, PNG, WEBP, TIFF incl. multi-frame, BMP, HEIC/HEIF)
          — Emits ``method='pending-visual'`` so every uploaded photo flows
            through the unified off-loop OCR + TokenHarbor Vision VLM stage.
"""

from __future__ import annotations

import csv
import hashlib
import html as html_lib
import io
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import settings
from app.ingestion.script_health import assess_pdf_page

log = logging.getLogger(__name__)

_MIN_EMBEDDED_IMAGE_PX = 140
_MAX_EMBEDDED_IMAGES_PER_DOC = 12
_MAX_XLSX_ROWS = 5000
_MAX_XLSX_COLS = 50


@dataclass
class ExtractedPage:
    page_number: int
    markdown: str
    method: str  # pymupdf4llm | pymupdf | pending-visual | tesseract | rapidocr | easyocr | vision | docx | pptx | xlsx | csv | html | text | json
    confidence: float = 1.0
    has_tables: bool = False
    needs_vision: bool = False
    visual_reason: str = ""
    image_bytes: bytes | None = None
    image_mime: str = "image/png"
    meta: dict[str, Any] = field(default_factory=dict)

    def is_blank(self) -> bool:
        return not self.markdown.strip()


class ExtractionError(Exception):
    pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("File is not valid UTF-8, UTF-16, or CP1252 text")


def _rows_to_markdown_table(rows: list[list[str]]) -> str:
    cleaned = [
        [str(cell or "").replace("\n", " ").replace("|", "\\|").strip() for cell in row]
        for row in rows
    ]
    cleaned = [r for r in cleaned if any(cell for cell in r)]
    if not cleaned:
        return ""

    width = max(len(r) for r in cleaned)
    if width == 0:
        return ""
    padded = [r + [""] * (width - len(r)) for r in cleaned]
    header = "| " + " | ".join(padded[0]) + " |"
    divider = "| " + " | ".join(["---"] * width) + " |"
    body = "\n".join("| " + " | ".join(r) + " |" for r in padded[1:])
    return "\n".join(x for x in (header, divider, body) if x)


def _clean_pdf_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    out: list[str] = []
    blank = 0
    for line in lines:
        if not line.strip():
            blank += 1
            if blank > 2:
                continue
        else:
            blank = 0
        out.append(line)
    cleaned = "\n".join(out)
    cleaned = re.sub(r"(\w)-\n(\w)", r"\1\2", cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Plain text, Markdown, JSON, CSV, HTML
# ---------------------------------------------------------------------------

def extract_text(data: bytes, *, method: str = "text") -> list[ExtractedPage]:
    text = _decode_text(data).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ExtractionError("Text document is empty")
    return [
        ExtractedPage(
            page_number=1,
            markdown=text,
            method=method,
            has_tables="|" in text,
        )
    ]


def extract_json(data: bytes) -> list[ExtractedPage]:
    raw = _decode_text(data).strip()
    if not raw:
        raise ExtractionError("JSON document is empty")
    try:
        parsed = json.loads(raw)
        formatted = json.dumps(parsed, ensure_ascii=False, indent=2)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Invalid JSON document: {exc}") from exc
    return [ExtractedPage(page_number=1, markdown=formatted, method="json")]


def extract_csv(data: bytes) -> list[ExtractedPage]:
    raw = _decode_text(data).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        raise ExtractionError("CSV file is empty")

    sample = raw[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    rows = list(csv.reader(io.StringIO(raw), dialect))
    table = _rows_to_markdown_table(rows)
    if not table:
        raise ExtractionError("CSV contains no readable rows")
    return [
        ExtractedPage(
            page_number=1,
            markdown=table,
            method="csv",
            has_tables=True,
        )
    ]


def extract_html(data: bytes) -> list[ExtractedPage]:
    raw = _decode_text(data)
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
            tag.decompose()
        cleaned_html = str(soup.body or soup)
    except ImportError:
        cleaned_html = re.sub(
            r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.IGNORECASE | re.DOTALL
        )

    try:
        from markdownify import markdownify  # type: ignore

        md = markdownify(cleaned_html, heading_style="ATX")
    except ImportError:
        md = html_lib.unescape(re.sub(r"<[^>]+>", " ", cleaned_html))

    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    if not md:
        raise ExtractionError("HTML document contains no readable text")
    return [
        ExtractedPage(
            page_number=1,
            markdown=md,
            method="html",
            has_tables="|" in md,
        )
    ]


# ---------------------------------------------------------------------------
# DOCX (body + headers/footers + tables + embedded images)
# ---------------------------------------------------------------------------

def _docx_table_to_markdown(tbl) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    rows: list[list[str]] = []
    for tr in tbl.findall(f"{ns}tr"):
        cells: list[str] = []
        for tc in tr.findall(f"{ns}tc"):
            text = " ".join(
                (t.text or "").strip()
                for t in tc.iter(f"{ns}t")
                if (t.text or "").strip()
            )
            cells.append(text)
        if cells:
            rows.append(cells)
    return _rows_to_markdown_table(rows)


def _extract_embedded_images_from_zip(
    data: bytes, prefix: str, *, start_page: int
) -> list[ExtractedPage]:
    """Pull large embedded images from OOXML packages (word/media/, ppt/media/)."""
    import zipfile
    from PIL import Image  # type: ignore

    pages: list[ExtractedPage] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            media_names = sorted(
                name
                for name in zf.namelist()
                if name.startswith(prefix)
                and name.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"))
            )
            page_num = start_page
            seen_hashes: set[str] = set()
            for name in media_names:
                if len(pages) >= _MAX_EMBEDDED_IMAGES_PER_DOC:
                    break
                raw_img = zf.read(name)
                digest = hashlib.sha256(raw_img).hexdigest()
                if digest in seen_hashes:
                    continue
                seen_hashes.add(digest)
                try:
                    with Image.open(io.BytesIO(raw_img)) as im:
                        w, h = im.size
                        if w < _MIN_EMBEDDED_IMAGE_PX or h < _MIN_EMBEDDED_IMAGE_PX:
                            continue
                        buf = io.BytesIO()
                        im.convert("RGB").save(buf, format="PNG")
                        png_bytes = buf.getvalue()
                except Exception:  # noqa: BLE001
                    continue

                pages.append(
                    ExtractedPage(
                        page_number=page_num,
                        markdown="",
                        method="pending-visual",
                        confidence=0.0,
                        needs_vision=True,
                        visual_reason=f"embedded-image:{Path(name).name}",
                        image_bytes=png_bytes,
                        image_mime="image/png",
                        meta={"source_media": name},
                    )
                )
                page_num += 1
    except Exception as exc:  # noqa: BLE001
        log.debug("embedded image scan skipped: %s", exc)
    return pages


def extract_docx(data: bytes) -> list[ExtractedPage]:
    try:
        import docx  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("DOCX support requires python-docx") from exc

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not read DOCX: {exc}") from exc

    blocks: list[str] = []

    # Include unique header/footer notices (e.g. memo numbers, dates, office names)
    seen_hf: set[str] = set()
    for section in document.sections:
        for container in (section.header, section.footer):
            if container is None:
                continue
            for p in container.paragraphs:
                txt = (p.text or "").strip()
                if txt and txt not in seen_hf:
                    seen_hf.add(txt)
                    blocks.append(txt)

    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    # P-031: Track explicit page breaks & traverse w:sdt content controls + text boxes
    page_blocks: list[list[str]] = [[]]
    if blocks:
        page_blocks[0].extend(blocks)

    def _has_page_break(el) -> bool:
        for br in el.iter(f"{ns}br"):
            if br.get(f"{ns}type") == "page":
                return True
        return el.find(f".//{ns}lastRenderedPageBreak") is not None

    def _walk_docx_nodes(container) -> None:
        for child in container.iterchildren():
            tag = child.tag.split("}")[-1]
            if tag == "sdt":
                sdt_content = child.find(f"{ns}sdtContent")
                if sdt_content is not None:
                    _walk_docx_nodes(sdt_content)
                continue
            if tag == "p":
                if _has_page_break(child) and page_blocks[-1]:
                    page_blocks.append([])
                text = "".join(
                    node.text or "" for node in child.iter() if node.tag.endswith("}t")
                )
                if not text.strip():
                    continue
                style = ""
                ppr = child.find(f"{ns}pPr")
                if ppr is not None:
                    pstyle = ppr.find(f"{ns}pStyle")
                    if pstyle is not None:
                        style = (pstyle.get(f"{ns}val") or "").lower()
                if "heading" in style or "title" in style:
                    level = "##" if "1" in style or "title" in style else "###"
                    page_blocks[-1].append(f"{level} {text.strip()}")
                else:
                    page_blocks[-1].append(text.strip())
            elif tag == "tbl":
                table_md = _docx_table_to_markdown(child)
                if table_md:
                    page_blocks[-1].append(table_md)

    _walk_docx_nodes(document.element.body)

    pages: list[ExtractedPage] = []
    for pnum, pblocks in enumerate(page_blocks, start=1):
        markdown = "\n\n".join(b for b in pblocks if b.strip())
        if markdown.strip():
            pages.append(
                ExtractedPage(
                    page_number=pnum,
                    markdown=markdown,
                    method="docx",
                    has_tables="|" in markdown,
                )
            )

    embedded = _extract_embedded_images_from_zip(data, "word/media/", start_page=1)
    # Keep embedded images on page 1 (or page 2+ if main body exists)
    for img_page in embedded:
        img_page.page_number = 1
        pages.append(img_page)

    if not pages:
        raise ExtractionError("DOCX contains no readable text or images")
    return pages


# ---------------------------------------------------------------------------
# PPTX (slides + tables + speaker notes + embedded images)
# ---------------------------------------------------------------------------

def extract_pptx(data: bytes) -> list[ExtractedPage]:
    try:
        from pptx import Presentation  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("PPTX support requires python-pptx") from exc

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not read PPTX: {exc}") from exc

    pages: list[ExtractedPage] = []
    seen_img_hashes: set[str] = set()
    extracted_images = 0

    def _walk_shapes(shapes, slide_idx: int, title_text: str, parts: list[str]) -> bool:
        nonlocal extracted_images
        found_table = False
        for shape in shapes:
            # P-031: recurse into grouped shapes
            if hasattr(shape, "shapes"):
                if _walk_shapes(shape.shapes, slide_idx, title_text, parts):
                    found_table = True
                continue
            if getattr(shape, "has_table", False):
                rows = [
                    [cell.text.strip() for cell in row.cells]
                    for row in shape.table.rows
                ]
                md_table = _rows_to_markdown_table(rows)
                if md_table:
                    parts.append(md_table)
                    found_table = True
            elif getattr(shape, "has_text_frame", False):
                txt = (shape.text_frame.text or "").strip()
                if txt and txt != title_text:
                    parts.append(txt)
            elif getattr(shape, "shape_type", None) == 13:  # PICTURE
                if extracted_images >= _MAX_EMBEDDED_IMAGES_PER_DOC:
                    continue
                try:
                    blob = shape.image.blob
                    digest = hashlib.sha256(blob).hexdigest()
                    if digest in seen_img_hashes:
                        continue
                    seen_img_hashes.add(digest)
                    from PIL import Image  # type: ignore

                    with Image.open(io.BytesIO(blob)) as im:
                        if im.width >= _MIN_EMBEDDED_IMAGE_PX and im.height >= _MIN_EMBEDDED_IMAGE_PX:
                            buf = io.BytesIO()
                            im.convert("RGB").save(buf, format="PNG")
                            pages.append(
                                ExtractedPage(
                                    page_number=slide_idx,
                                    markdown="",
                                    method="pending-visual",
                                    confidence=0.0,
                                    needs_vision=True,
                                    visual_reason=f"pptx-slide-{slide_idx}-image",
                                    image_bytes=buf.getvalue(),
                                    image_mime="image/png",
                                )
                            )
                            extracted_images += 1
                except Exception:  # noqa: BLE001
                    pass
        return found_table

    for slide_idx, slide in enumerate(prs.slides, start=1):
        if slide_idx > settings.max_pages_per_doc:
            break
        parts: list[str] = []

        title_text = ""
        if slide.shapes.title and slide.shapes.title.text:
            title_text = slide.shapes.title.text.strip()
            if title_text:
                parts.append(f"## Slide {slide_idx}: {title_text}")

        has_tables = _walk_shapes(slide.shapes, slide_idx, title_text, parts)

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            if notes:
                parts.append(f"### Speaker Notes\n{notes}")

        body = "\n\n".join(p for p in parts if p.strip())
        if body:
            pages.append(
                ExtractedPage(
                    page_number=slide_idx,
                    markdown=body,
                    method="pptx",
                    has_tables=has_tables,
                )
            )

    if not pages:
        raise ExtractionError("PPTX contains no readable slides")
    return pages


# ---------------------------------------------------------------------------
# XLSX (sheet-by-sheet GFM tables, evaluated values)
# ---------------------------------------------------------------------------

def extract_xlsx(data: bytes) -> list[ExtractedPage]:
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("XLSX support requires openpyxl") from exc

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:
        raise ExtractionError(f"Could not read XLSX: {exc}") from exc

    pages: list[ExtractedPage] = []
    try:
        for sheet_idx, sheet_name in enumerate(wb.sheetnames, start=1):
            if sheet_idx > settings.max_pages_per_doc:
                break
            ws = wb[sheet_name]
            rows: list[list[str]] = []
            truncated = False
            for raw_row in ws.iter_rows(max_col=_MAX_XLSX_COLS, values_only=True):
                vals = ["" if v is None else str(v).strip() for v in raw_row]
                if any(vals):
                    if len(rows) >= _MAX_XLSX_ROWS:
                        truncated = True
                        break
                    rows.append(vals)
            table_md = _rows_to_markdown_table(rows)
            if not table_md:
                continue
            warnings = (
                [f"Sheet '{sheet_name}' truncated at {_MAX_XLSX_ROWS} rows."]
                if truncated
                else []
            )
            pages.append(
                ExtractedPage(
                    page_number=sheet_idx,
                    markdown=f"## Sheet: {sheet_name}\n\n{table_md}",
                    method="xlsx",
                    has_tables=True,
                    meta={"sheet": sheet_name, "rows": len(rows), "warnings": warnings},
                )
            )
    finally:
        wb.close()

    if not pages:
        raise ExtractionError("XLSX workbook contains no readable cells")
    return pages


# ---------------------------------------------------------------------------
# PDF (PyMuPDF4LLM layout+tables + Bijoy/Scan 300 DPI Visual Routing)
# ---------------------------------------------------------------------------

_PDF_MARKDOWN_BATCH = 16


def _page_has_table_drawings(page) -> bool:
    """Fast (<0.5ms) check for vector lines/rects that could form a PDF table."""
    try:
        return len(page.get_drawings()) >= 4
    except Exception:  # noqa: BLE001
        return True


def _batch_pymupdf4llm_markdown(
    document,
    page_indices: list[int],
    *,
    detect_tables: bool,
) -> dict[int, str]:
    """
    Extract Markdown for digital PDF pages in bounded 16-page batches so we
    avoid re-running document-wide layout analysis N times (15x faster on Render
    Free's 0.1 vCPU while keeping RAM flat on 100+ page PDFs).
    """
    if not page_indices:
        return {}

    to_markdown = None
    try:
        # Prefer classic deterministic C-backed pymupdf_rag (skips heavy neural
        # layout/OCR overhead introduced in pymupdf4llm 2.0 on already-verified digital pages)
        from pymupdf4llm.helpers import pymupdf_rag  # type: ignore

        to_markdown = pymupdf_rag.to_markdown
    except Exception:  # noqa: BLE001
        try:
            import pymupdf4llm  # type: ignore

            to_markdown = pymupdf4llm.to_markdown
        except Exception:  # noqa: BLE001
            return {}

    results: dict[int, str] = {}
    for start in range(0, len(page_indices), _PDF_MARKDOWN_BATCH):
        chunk_indices = page_indices[start : start + _PDF_MARKDOWN_BATCH]
        kwargs: dict[str, Any] = {
            "pages": chunk_indices,
            "page_chunks": True,
        }
        if not detect_tables:
            kwargs["table_strategy"] = None

        raw_chunks = None
        try:
            raw_chunks = to_markdown(document, **kwargs)
        except TypeError:
            # Older pymupdf4llm versions may not accept table_strategy=None
            kwargs.pop("table_strategy", None)
            try:
                raw_chunks = to_markdown(document, **kwargs)
            except Exception as exc:  # noqa: BLE001
                log.debug("pymupdf4llm batch fallback: %s", exc)
        except Exception as exc:  # noqa: BLE001
            log.debug("pymupdf4llm batch fallback: %s", exc)

        if isinstance(raw_chunks, list) and len(raw_chunks) == len(chunk_indices):
            for idx, item in zip(chunk_indices, raw_chunks):
                md = item.get("text", "") if isinstance(item, dict) else str(item or "")
                if isinstance(md, str) and len(md.strip()) >= 20:
                    results[idx] = md.strip()

    return results


def _extract_pdf_page_fallback(page, raw_text: str, *, detect_tables: bool) -> tuple[str, str, bool]:
    """Native PyMuPDF fallback when batched pymupdf4llm returns empty/short output."""
    table_blocks: list[str] = []
    if detect_tables:
        try:
            found = page.find_tables()
            for tbl in getattr(found, "tables", []) or []:
                extracted = tbl.extract()
                if extracted:
                    md_table = _rows_to_markdown_table(extracted)
                    if md_table:
                        table_blocks.append(md_table)
        except Exception:  # noqa: BLE001
            pass

    cleaned = _clean_pdf_text(raw_text)
    if table_blocks:
        combined = cleaned + "\n\n" + "\n\n".join(table_blocks)
        return combined.strip(), "pymupdf", True
    return cleaned, "pymupdf", False


def render_pdf_page_png(data: bytes, page_number: int, *, dpi: int = 300) -> bytes:
    """Render a single 1-indexed PDF page to PNG bytes on demand (P-028)."""
    try:
        import pymupdf  # type: ignore
    except ImportError:
        import fitz as pymupdf  # type: ignore

    document = pymupdf.open(stream=data, filetype="pdf")
    try:
        if page_number < 1 or page_number > len(document):
            raise ExtractionError(f"PDF page {page_number} out of range (1..{len(document)})")
        pixmap = document[page_number - 1].get_pixmap(dpi=dpi)
        return pixmap.tobytes("png")
    finally:
        document.close()


def extract_pdf(
    data: bytes,
    *,
    dpi: int = 300,
    extraction_mode: str = "standard",
    render_visual: bool = False,
    max_pages: int | None = None,
) -> list[ExtractedPage]:
    try:
        import pymupdf  # type: ignore
    except ImportError:
        try:
            import fitz as pymupdf  # type: ignore
        except ImportError as exc:
            raise ExtractionError("PDF support requires PyMuPDF") from exc

    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtractionError(f"Could not open PDF: {exc}") from exc

    pages: list[ExtractedPage] = []
    try:
        limit = settings.max_pages_per_doc
        if max_pages is not None and max_pages > 0:
            limit = min(limit, max_pages)
        total_pages = min(len(document), limit)

        # Pass 1: fast C-level text & script health scan across all pages
        scanned: list[tuple[int, Any, str, Any, bool]] = []
        digital_prose_indices: list[int] = []
        digital_table_indices: list[int] = []
        for index in range(1, total_pages + 1):
            page = document[index - 1]
            raw_text = page.get_text("text") or ""
            health = assess_pdf_page(page, raw_text)
            force_visual = extraction_mode == "accurate" or not health.healthy
            scanned.append((index, page, raw_text, health, force_visual))
            if not force_visual:
                if _page_has_table_drawings(page):
                    digital_table_indices.append(index - 1)
                else:
                    digital_prose_indices.append(index - 1)

        # Pass 2: batched Markdown extraction (separating table pages from fast prose pages)
        batch_md: dict[int, str] = {}
        if digital_prose_indices:
            batch_md.update(
                _batch_pymupdf4llm_markdown(document, digital_prose_indices, detect_tables=False)
            )
        if digital_table_indices:
            batch_md.update(
                _batch_pymupdf4llm_markdown(document, digital_table_indices, detect_tables=True)
            )
        table_index_set = set(digital_table_indices)

        for index, page, raw_text, health, force_visual in scanned:
            if not force_visual:
                page_idx = index - 1
                md = batch_md.get(page_idx)
                if md is not None:
                    markdown, method, has_tables = md, "pymupdf4llm", ("|" in md)
                else:
                    markdown, method, has_tables = _extract_pdf_page_fallback(
                        page,
                        raw_text,
                        detect_tables=(page_idx in table_index_set),
                    )
                pages.append(
                    ExtractedPage(
                        page_number=index,
                        markdown=markdown,
                        method=method,
                        confidence=health.score,
                        has_tables=has_tables,
                        meta={
                            "script_health": health.reason,
                            "has_bengali": health.has_bengali,
                            "warnings": health.warnings,
                        },
                    )
                )
                continue

            # P-028: Do not buffer all 150 300-DPI PNGs in RAM upfront unless explicitly requested.
            image_bytes: bytes | None = None
            if render_visual:
                try:
                    pixmap = page.get_pixmap(dpi=dpi)
                    image_bytes = pixmap.tobytes("png")
                except Exception as exc:  # noqa: BLE001
                    log.warning("could not render PDF page %s: %s", index, exc)
                    if raw_text.strip():
                        pages.append(
                            ExtractedPage(
                                page_number=index,
                                markdown=_clean_pdf_text(raw_text),
                                method="pymupdf",
                                confidence=health.score,
                            )
                        )
                    continue

            reason = "accurate-mode" if extraction_mode == "accurate" else health.reason
            pages.append(
                ExtractedPage(
                    page_number=index,
                    markdown=_clean_pdf_text(raw_text) if health.healthy else "",
                    method="pending-visual",
                    confidence=0.0,
                    needs_vision=True,
                    visual_reason=reason,
                    image_bytes=image_bytes,
                    image_mime="image/png",
                    meta={
                        "script_health": health.reason,
                        "is_bijoy": health.is_bijoy,
                        "has_bengali": health.has_bengali,
                        "warnings": health.warnings,
                        "render_from_pdf": image_bytes is None,
                    },
                )
            )
    finally:
        document.close()

    if not pages:
        raise ExtractionError("PDF has no pages")
    return pages


# ---------------------------------------------------------------------------
# Images (JPG, PNG, WEBP, BMP, multi-page TIFF, HEIC/HEIF)
# ---------------------------------------------------------------------------

def extract_image(data: bytes, *, file_type: str = "IMAGE_PNG") -> list[ExtractedPage]:
    """
    Convert any supported image (including multi-frame TIFF and iPhone HEIC)
    into ``pending-visual`` ExtractedPage(s) so ALL image inputs go through the
    unified off-event-loop OCR + TokenHarbor Vision VLM pipeline.
    """
    if file_type == "IMAGE_HEIC":
        try:
            import pillow_heif  # type: ignore

            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise ExtractionError("HEIC/HEIF support requires pillow-heif") from exc

    from PIL import Image, ImageOps, ImageSequence  # type: ignore

    try:
        image = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not open image: {exc}") from exc

    pages: list[ExtractedPage] = []
    for frame_idx, frame in enumerate(ImageSequence.Iterator(image), start=1):
        if frame_idx > settings.max_pages_per_doc:
            break
        oriented = ImageOps.exif_transpose(frame.copy())
        if oriented.mode not in ("RGB", "L"):
            oriented = oriented.convert("RGB")
        buf = io.BytesIO()
        oriented.save(buf, format="PNG")
        pages.append(
            ExtractedPage(
                page_number=frame_idx,
                markdown="",
                method="pending-visual",
                confidence=0.0,
                needs_vision=True,
                visual_reason="uploaded-image",
                image_bytes=buf.getvalue(),
                image_mime="image/png",
                meta={"dimensions": f"{oriented.width}x{oriented.height}"},
            )
        )

    if not pages:
        raise ExtractionError("Image contained no readable frames")
    return pages


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def extract(
    data: bytes,
    file_type: str,
    *,
    dpi: int | None = None,
    extraction_mode: str = "standard",
    max_pages: int | None = None,
) -> list[ExtractedPage]:
    render_dpi = dpi or settings.ocr_render_dpi
    match file_type:
        case "TXT":
            return extract_text(data, method="text")
        case "MD":
            return extract_text(data, method="md")
        case "JSON":
            return extract_json(data)
        case "CSV":
            return extract_csv(data)
        case "HTML":
            return extract_html(data)
        case "DOCX":
            return extract_docx(data)
        case "PPTX":
            return extract_pptx(data)
        case "XLSX":
            return extract_xlsx(data)
        case "PDF":
            return extract_pdf(
                data,
                dpi=render_dpi,
                extraction_mode=extraction_mode,
                max_pages=max_pages,
            )
        case (
            "IMAGE_JPG"
            | "IMAGE_PNG"
            | "IMAGE_WEBP"
            | "IMAGE_TIFF"
            | "IMAGE_BMP"
            | "IMAGE_HEIC"
        ):
            return extract_image(data, file_type=file_type)
        case _:
            raise ExtractionError(f"Unsupported file type: {file_type}")


def extract_path(path: Path, file_type: str) -> list[ExtractedPage]:
    return extract(path.read_bytes(), file_type)
