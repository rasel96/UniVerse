from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.ingestion.chunker import ChunkContext, chunk_pages  # noqa: E402
from app.ingestion.detect import sniff_file_type  # noqa: E402
from app.ingestion.extract import ExtractedPage, extract  # noqa: E402
from app.ingestion.normalize import canonicalize_bengali, normalize_markdown  # noqa: E402
from app.ingestion.script_health import assess_text_health  # noqa: E402


# ---------------------------------------------------------------------------
# 1. File sniffer & security guards
# ---------------------------------------------------------------------------

def test_sniffer_rejects_binary_disguised_as_txt() -> None:
    res = sniff_file_type("notice.txt", b"MZ\x90\x00\x03\x00\x00\x00fake-exe")
    assert not res.ok


def test_sniffer_rejects_fake_pdf_and_fake_docx() -> None:
    assert not sniff_file_type("syllabus.pdf", b"not a pdf at all").ok

    # Valid ZIP but missing word/document.xml
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("evil.txt", "hello" * 80)
    assert not sniff_file_type("fake.docx", buf.getvalue()).ok


def test_sniffer_accepts_multiformat_text_and_images() -> None:
    assert sniff_file_type("notes.md", b"# Heading\n\nBody text").ok
    assert sniff_file_type("fees.csv", b"Dept,Fee\nCSE,45500\n").ok
    assert sniff_file_type("photo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).ok
    assert sniff_file_type("scan.tiff", b"II*\x00" + b"\x00" * 32).ok
    assert sniff_file_type("iphone.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 20).ok


# ---------------------------------------------------------------------------
# 2. Bijoy & Bengali script health gate
# ---------------------------------------------------------------------------

def test_script_health_flags_bijoy_font_and_mojibake() -> None:
    bijoy = assess_text_health(
        "evsjv‡`k wek¦we`¨vjq †bvwUk †evW© cix¶vi mgqm~wP 2026",
        font_names=["SutonnyMJ"],
    )
    assert not bijoy.healthy
    assert bijoy.is_bijoy

    clean_bn = assess_text_health(
        "সিএসই ৩০১ ফাইনাল পরীক্ষা আগামী ১২ মে ২০২৬ সকাল ৯:৩০ টায় কক্ষ ৩০৫-এ অনুষ্ঠিত হবে।",
        font_names=["NotoSansBengali-Regular"],
    )
    assert clean_bn.healthy
    assert clean_bn.has_bengali


# ---------------------------------------------------------------------------
# 3. Bengali normalization & table repair
# ---------------------------------------------------------------------------

def test_bengali_nukta_canonicalization_and_table_repair() -> None:
    # Decomposed ব + nukta -> র (\u09b0), য + nukta -> য় (\u09df)
    decomposed = "প\u09ac\u09bcীক্ষা সম\u09af\u09bcসূচি"
    precomposed = "প\u09b0ীক্ষা সম\u09dfসূচি"
    assert canonicalize_bengali(decomposed) == precomposed
    assert canonicalize_bengali(precomposed) == precomposed

    messy = (
        "| Dept | Fee |\n"
        "| CSE | 45,500 | Extra |\n"
        + ("Repeated line\n" * 8)
    )
    cleaned, warnings = normalize_markdown(messy)
    assert "| --- | --- | --- |" in cleaned
    assert warnings  # repetition loop trimmed
    assert cleaned.count("Repeated line") < 8


# ---------------------------------------------------------------------------
# 4. Multi-format extraction (DOCX, PPTX, XLSX, CSV, HTML, PNG)
# ---------------------------------------------------------------------------

def test_extract_docx_with_header_table_and_bengali() -> None:
    import docx

    doc = docx.Document()
    doc.sections[0].header.paragraphs[0].text = "Memo: REG/2026/11"
    doc.add_heading("Semester Fee Notice", level=1)
    doc.add_paragraph("সিএসই সেমিস্টার ফি ৪৫,৫০০ টাকা।")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Program"
    tbl.cell(0, 1).text = "Fee"
    tbl.cell(1, 0).text = "BSc CSE"
    tbl.cell(1, 1).text = "45,500"
    buf = io.BytesIO()
    doc.save(buf)

    pages = extract(buf.getvalue(), "DOCX")
    assert len(pages) == 1
    assert "Memo: REG/2026/11" in pages[0].markdown
    assert "| Program | Fee |" in pages[0].markdown
    assert "৪৫,৫০০" in pages[0].markdown


def test_extract_pptx_slides_and_notes() -> None:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Lecture 01: Neural Networks"
    slide.placeholders[1].text = "Backpropagation updates weights via gradient descent."
    slide.notes_slide.notes_text_frame.text = "Important for midterm question 2."
    buf = io.BytesIO()
    prs.save(buf)

    pages = extract(buf.getvalue(), "PPTX")
    assert len(pages) == 1
    assert pages[0].page_number == 1
    assert "Neural Networks" in pages[0].markdown
    assert "Speaker Notes" in pages[0].markdown
    assert "midterm question 2" in pages[0].markdown


def test_extract_xlsx_and_html_and_image_routing() -> None:
    import openpyxl
    from PIL import Image

    # XLSX
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fees"
    ws.append(["Department", "Tuition"])
    ws.append(["CSE", 45500])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    xpages = extract(xbuf.getvalue(), "XLSX")
    assert xpages[0].method == "xlsx"
    assert "## Sheet: Fees" in xpages[0].markdown
    assert "| CSE | 45500 |" in xpages[0].markdown

    # HTML strips scripts
    html = b"<html><body><script>alert(1)</script><h1>Library</h1><p>Open 8 AM</p></body></html>"
    hpages = extract(html, "HTML")
    assert "alert(1)" not in hpages[0].markdown
    assert "Open 8 AM" in hpages[0].markdown

    # Uploaded image routes to pending-visual so Vision VLM escalation runs!
    ibuf = io.BytesIO()
    Image.new("RGB", (300, 200), color="white").save(ibuf, format="PNG")
    ipages = extract(ibuf.getvalue(), "IMAGE_PNG")
    assert ipages[0].method == "pending-visual"
    assert ipages[0].needs_vision is True
    assert ipages[0].image_bytes is not None


# ---------------------------------------------------------------------------
# 5. Contextual chunker: cross-page sections & oversized paragraph splitting
# ---------------------------------------------------------------------------

def test_chunker_splits_oversized_paragraphs_and_preserves_cross_page_sections() -> None:
    long_bn = " ".join(
        [f"বিজ্ঞপ্তি নং {i}: সিএসই ফাইনাল পরীক্ষা কক্ষ ৩০৫-এ অনুষ্ঠিত হবে।" for i in range(120)]
    )
    pages = [
        ExtractedPage(page_number=1, markdown=f"## Exam Notice\n\n{long_bn}", method="text"),
        ExtractedPage(page_number=2, markdown="Bring your student ID card.", method="text"),
    ]
    ctx = ChunkContext(
        title_en="Room Change Notice",
        category_name="Room Change",
        document_kind="OFFICIAL_NOTICE",
        course_code="CSE-301",
        effective_from="2026-05-07",
    )
    chunks = chunk_pages(pages, target_tokens=220, overlap_tokens=30, context=ctx)

    # Oversized paragraph MUST be split into multiple bounded chunks
    assert len(chunks) >= 4
    # Contextual header injected cleanly
    assert chunks[0].markdown.startswith("[Room Change Notice |")
    assert "Effective: 2026-05-07" in chunks[0].markdown
    # Page 2 inherits "Exam Notice" section heading across page break!
    page2_chunks = [c for c in chunks if c.page_number == 2]
    assert page2_chunks and page2_chunks[0].section_title == "Exam Notice"
