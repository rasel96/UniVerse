"""
Bengali & English digital-text integrity / legacy Bijoy PDF health detector.

Why this exists:
  Bangladeshi university PDFs frequently use legacy ANSI Bengali fonts
  (SutonnyMJ, Bijoy, Tonny, Boishakhi) or broken ToUnicode CMaps. PyMuPDF
  extracts hundreds of gibberish Latin/PUA characters from those pages, so a
  naive ``len(text) >= 30`` check thinks the page is clean digital text and
  silently indexes total nonsense.

  Routing any unhealthy page to 300 DPI rendering + Visual OCR / Vision VLM
  completely eliminates Bijoy mojibake without brittle per-font lookup tables.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MIN_DIGITAL_TEXT_CHARS = 30

_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")
_PUA_RE = re.compile(r"[\uE000-\uF8FF]")
_CJK_RE = re.compile(r"[\u4E00-\u9FFF]")

# Known legacy ANSI / Bijoy font families (lowercased substrings)
_BIJOY_FONT_MARKERS: tuple[str, ...] = (
    "sutonny",
    "bijoy",
    "tonny",
    "boishakhi",
    "proshika",
    "sulekha",
    "borno",
    "kongs",
    "rupashi",
    "chandrabati",
    "dhansiri",
    "moinamoti",
    "elora",
)
_SOFT_BIJOY_MARKERS: tuple[str, ...] = ("omj", "mj")

# High-frequency extended-Latin characters produced when Bijoy ANSI bytes are
# decoded as Windows-1252 / Latin-1 without a Unicode CMap.
_MOJIBAKE_CHARS = frozenset("‡†©ª¨¯°±²³´µ¶·¸¹º»¼½¾¿ïæÕÖÜÝÞßÒÓÔ×ØÙÚÛ¡¢£¤¥¦§")

# Dependent Bengali vowel signs (kar) that should never start a word after
# whitespace; broken PDF CMaps frequently detach pre-base ি / ে / ৈ.
_ORPHAN_KAR_RE = re.compile(r"(?:^|\s)[\u09BE-\u09CC\u09D7\u09CD]")

# Fraction of page area covered by embedded raster images that suggests the
# page contains an embedded notice photo or screenshot of a fee table.
_LARGE_IMAGE_AREA_RATIO = 0.35


@dataclass
class PageHealth:
    healthy: bool
    reason: str
    score: float  # 0.0 (unreadable) .. 1.0 (clean digital text)
    is_bijoy: bool = False
    has_bengali: bool = False
    warnings: list[str] = field(default_factory=list)


def assess_text_health(
    text: str,
    *,
    font_names: list[str] | None = None,
    embedded_image_ratio: float = 0.0,
) -> PageHealth:
    """Evaluate whether extracted text is clean Unicode or needs visual OCR/VLM."""
    stripped = (text or "").strip()
    warnings: list[str] = []

    if len(stripped) < MIN_DIGITAL_TEXT_CHARS:
        return PageHealth(
            healthy=False,
            reason="scanned-or-sparse-text",
            score=0.0,
            warnings=["Insufficient selectable text; routed to visual extraction."],
        )

    non_ws = [ch for ch in stripped if not ch.isspace()]
    total = max(1, len(non_ws))

    # 1. Font audit for legacy Bijoy / ANSI Bengali encodings (P-034)
    lowered_fonts = [f.lower() for f in (font_names or [])]
    strict_bijoy_hit = any(
        marker in fname
        for fname in lowered_fonts
        for marker in _BIJOY_FONT_MARKERS
    )
    soft_bijoy_hit = any(
        fname.endswith(marker) or f"-{marker}" in fname
        for fname in lowered_fonts
        for marker in _SOFT_BIJOY_MARKERS
    )

    # 2. Replacement characters, Private Use Area, and spurious CJK glyphs (P-029)
    replacement_ratio = stripped.count("\ufffd") / total
    pua_ratio = len(_PUA_RE.findall(stripped)) / total
    cjk_count = len(_CJK_RE.findall(stripped))
    cjk_ratio = cjk_count / total

    # 3. Bijoy mojibake density
    mojibake_count = sum(1 for ch in non_ws if ch in _MOJIBAKE_CHARS)
    mojibake_ratio = mojibake_count / total

    # 4. Bengali script health (detached vowel signs / broken conjuncts)
    bengali_chars = len(_BENGALI_RE.findall(stripped))
    bengali_ratio = bengali_chars / total
    has_bengali = bengali_chars >= 8 or bengali_ratio >= 0.08
    orphan_kars = len(_ORPHAN_KAR_RE.findall(stripped))
    orphan_kar_ratio = orphan_kars / max(1, bengali_chars) if bengali_chars else 0.0

    # Score penalty model
    score = 1.0
    is_bijoy = False

    # P-034: catch BOTH pure-Bijoy PDFs AND mixed Unicode-letterhead + Bijoy-body PDFs!
    if (strict_bijoy_hit and (not has_bengali or mojibake_ratio >= 0.008 or bengali_ratio < 0.25)) or (
        soft_bijoy_hit and mojibake_ratio >= 0.008
    ):
        is_bijoy = True
        return PageHealth(
            healthy=False,
            reason="legacy-bijoy-font",
            score=0.1,
            is_bijoy=True,
            has_bengali=has_bengali,
            warnings=["Detected legacy Bijoy/ANSI Bengali font; routed to 300 DPI visual extraction."],
        )

    if cjk_count >= 4 and cjk_ratio >= 0.03:
        return PageHealth(
            healthy=False,
            reason="spurious-cjk-ocr",
            score=0.2,
            has_bengali=has_bengali,
            warnings=["Detected unexpected CJK characters (likely Bengali misread); routed to Vision."],
        )

    if mojibake_ratio >= 0.035:
        is_bijoy = True
        return PageHealth(
            healthy=False,
            reason="bijoy-mojibake",
            score=max(0.0, 1.0 - mojibake_ratio * 10),
            is_bijoy=True,
            has_bengali=has_bengali,
            warnings=[f"High mojibake ratio ({mojibake_ratio:.1%}); routed to visual extraction."],
        )

    if replacement_ratio >= 0.02 or pua_ratio >= 0.03:
        return PageHealth(
            healthy=False,
            reason="broken-unicode-cmap",
            score=max(0.0, 1.0 - (replacement_ratio + pua_ratio) * 8),
            has_bengali=has_bengali,
            warnings=["Broken PDF Unicode mapping detected; routed to visual extraction."],
        )

    if has_bengali and orphan_kars >= 5 and orphan_kar_ratio >= 0.06:
        return PageHealth(
            healthy=False,
            reason="broken-bengali-shaping",
            score=max(0.0, 1.0 - orphan_kar_ratio * 5),
            has_bengali=True,
            warnings=["Detached Bengali vowel signs detected; routed to visual extraction."],
        )

    # Embedded screenshot/photo occupying >35% of page with relatively short text
    if embedded_image_ratio >= _LARGE_IMAGE_AREA_RATIO and len(stripped) < 400:
        return PageHealth(
            healthy=False,
            reason="large-embedded-image",
            score=0.4,
            has_bengali=has_bengali,
            warnings=[
                f"Page has a large embedded image ({embedded_image_ratio:.0%} area); "
                "routed to visual extraction so pictured text/tables are not missed."
            ],
        )

    if mojibake_ratio > 0.01:
        score -= 0.2
        warnings.append("Minor extended-Latin artifacts observed.")

    return PageHealth(
        healthy=True,
        reason="clean-digital",
        score=round(max(0.0, min(1.0, score)), 3),
        is_bijoy=is_bijoy,
        has_bengali=has_bengali,
        warnings=warnings,
    )


def assess_pdf_page(page, raw_text: str) -> PageHealth:
    """Inspect a PyMuPDF Page object for fonts, text integrity, and image coverage."""
    font_names: list[str] = []
    try:
        for font in page.get_fonts(full=False):
            # tuple format: (xref, ext, type, basefont, name, encoding)
            if len(font) >= 4 and font[3]:
                font_names.append(str(font[3]))
    except Exception:  # noqa: BLE001
        pass

    image_ratio = 0.0
    try:
        page_area = float(page.rect.width * page.rect.height)
        if page_area > 0:
            covered = 0.0
            for img in page.get_image_info(xrefs=False):
                bbox = img.get("bbox")
                if bbox and len(bbox) == 4:
                    w = max(0.0, float(bbox[2]) - float(bbox[0]))
                    h = max(0.0, float(bbox[3]) - float(bbox[1]))
                    covered += w * h
            image_ratio = min(1.0, covered / page_area)
    except Exception:  # noqa: BLE001
        pass

    return assess_text_health(
        raw_text,
        font_names=font_names,
        embedded_image_ratio=image_ratio,
    )
