"""
Adaptive image preprocessing & multi-engine OCR adapter.

Tiered visual extraction strategy:
  1. Adaptive preprocessing: EXIF orient -> shadow/illumination flattening
     (critical for phone noticeboard photos) -> contrast boost -> smart resize.
  2. Fast local OCR:
     - Single-pass Tesseract 5 (`image_to_data` reconstructs lines + word
       confidence in ONE invocation instead of running Tesseract twice).
     - RapidOCR (pure pip ONNX Runtime — works on Windows with zero system
       binaries for clean Latin/numeric documents).
     - EasyOCR fallback when installed.
  3. TokenHarbor Vision VLM escalation (orchestrated by ``pipeline.py``):
     - Always used when local OCR is missing, confidence is below threshold,
       the page is Bijoy/broken-CMap/Bengali-heavy, or ``extraction_mode == 'accurate'``.
"""

from __future__ import annotations

import io
import logging
import re
import threading

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from app.config import settings
from app.ingestion.script_health import assess_text_health

log = logging.getLogger(__name__)

_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")
_CJK_RE = re.compile(r"[\u4E00-\u9FFF]")

_rapid_engine = None
_rapid_lock = threading.Lock()
_easy_reader = None
_easy_lock = threading.Lock()


class OcrError(Exception):
    pass


# ---------------------------------------------------------------------------
# Adaptive Preprocessing (Pillow + NumPy — no OpenCV required)
# ---------------------------------------------------------------------------

def preprocess_for_ocr(data: bytes) -> Image.Image:
    """Flatten shadows, boost contrast, and normalize resolution for local OCR."""
    try:
        image = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise OcrError(f"Could not open image: {exc}") from exc

    image = ImageOps.exif_transpose(image)
    if image.mode not in ("L", "RGB"):
        image = image.convert("RGB")

    gray = ImageOps.grayscale(image)

    # Smart resize: upscale small photos to >= 1200px wide, cap huge phone
    # photos at 2600px longest edge so OCR stays crisp and fast.
    width, height = gray.size
    if width < 1200:
        scale = 1200 / max(1, width)
        gray = gray.resize((1200, max(1, int(height * scale))), Image.LANCZOS)
    elif max(width, height) > 2600:
        scale = 2600 / max(width, height)
        gray = gray.resize((int(width * scale), int(height * scale)), Image.LANCZOS)

    # Shadow / uneven lighting flattening via background division:
    # divide pixel luminance by a wide blurred background estimate.
    arr = np.asarray(gray, dtype=np.float32)
    bg = np.asarray(gray.filter(ImageFilter.GaussianBlur(radius=35)), dtype=np.float32)
    normalized = np.clip((arr / np.maximum(bg, 1.0)) * 245.0, 0, 255).astype(np.uint8)
    flat = Image.fromarray(normalized, mode="L")
    flat = ImageOps.autocontrast(flat, cutoff=1)
    return flat.filter(ImageFilter.SHARPEN)


def prepare_for_vision(data: bytes, *, max_edge: int = 2048) -> tuple[bytes, str]:
    """
    Prepare a clean RGB image for TokenHarbor Vision VLM (`gpt-6-luna`).

    Preserves color (official stamps, red-ink notice edits, highlighted headers)
    while bounding pixel dimensions so VLM requests stay fast and sharp.
    """
    try:
        image = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise OcrError(f"Could not open image for vision: {exc}") from exc

    image = ImageOps.exif_transpose(image)
    if image.mode != "RGB":
        image = image.convert("RGB")

    w, h = image.size
    longest = max(w, h)
    if longest > max_edge:
        scale = max_edge / longest
        image = image.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

    image = ImageOps.autocontrast(image, cutoff=0.5)
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue(), "image/jpeg"


# ---------------------------------------------------------------------------
# Engine 1: Single-Pass Tesseract 5 (ben+eng)
# ---------------------------------------------------------------------------

def _tesseract_available() -> bool:
    try:
        import pytesseract  # type: ignore

        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001
        return False


def _run_tesseract(image: Image.Image) -> tuple[str, float]:
    """Single-pass Tesseract: reconstructs lines AND word confidence together."""
    import pytesseract  # type: ignore
    from pytesseract import Output  # type: ignore

    config = "--oem 3 --psm 6"
    data = pytesseract.image_to_data(
        image,
        lang=settings.tesseract_langs,
        config=config,
        output_type=Output.DICT,
    )

    lines_map: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []

    n = len(data.get("text", []))
    for i in range(n):
        word = (data["text"][i] or "").strip()
        if not word:
            continue
        key = (
            int(data["block_num"][i]),
            int(data["par_num"][i]),
            int(data["line_num"][i]),
        )
        lines_map.setdefault(key, []).append(word)
        conf_raw = str(data["conf"][i])
        if conf_raw not in ("-1", ""):
            try:
                val = float(conf_raw)
                if val >= 0:
                    confidences.append(val)
            except ValueError:
                pass

    out_lines: list[str] = []
    last_par: tuple[int, int] | None = None
    for (block, par, _line), words in lines_map.items():
        if last_par is not None and (block, par) != last_par:
            out_lines.append("")
        out_lines.append(" ".join(words))
        last_par = (block, par)

    text = "\n".join(out_lines).strip()
    confidence = (
        max(0.0, min(1.0, (sum(confidences) / len(confidences)) / 100.0))
        if confidences
        else (0.4 if text else 0.0)
    )
    return text, confidence


# ---------------------------------------------------------------------------
# Engine 2: RapidOCR (ONNX Runtime, zero system binary)
# ---------------------------------------------------------------------------

def _get_rapid_ocr():
    global _rapid_engine
    if _rapid_engine is not None:
        return _rapid_engine
    with _rapid_lock:
        if _rapid_engine is None:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            log.info("loading RapidOCR ONNX engine")
            _rapid_engine = RapidOCR()
    return _rapid_engine


def _rapidocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # type: ignore  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _run_rapidocr(image: Image.Image) -> tuple[str, float]:
    engine = _get_rapid_ocr()
    result, _elapsed = engine(np.array(image.convert("RGB")))
    if not result:
        return "", 0.0

    # Sort detected boxes top-to-bottom, left-to-right for reading order
    items: list[tuple[float, float, str, float]] = []
    for box, text, score in result:
        cleaned = str(text or "").strip()
        if not cleaned:
            continue
        ys = [pt[1] for pt in box]
        xs = [pt[0] for pt in box]
        items.append((min(ys), min(xs), cleaned, float(score)))

    items.sort(key=lambda it: (round(it[0] / 18.0), it[1]))
    lines = [it[2] for it in items]
    scores = [it[3] for it in items]
    confidence = sum(scores) / len(scores) if scores else 0.0
    return "\n".join(lines), max(0.0, min(1.0, confidence))


# ---------------------------------------------------------------------------
# Engine 3: EasyOCR (optional torch fallback)
# ---------------------------------------------------------------------------

def _get_easy_reader():
    global _easy_reader
    if _easy_reader is not None:
        return _easy_reader
    with _easy_lock:
        if _easy_reader is None:
            import easyocr  # type: ignore

            log.info("loading EasyOCR (bn, en)")
            _easy_reader = easyocr.Reader(["bn", "en"], gpu=False, verbose=False)
    return _easy_reader


def _run_easyocr(image: Image.Image) -> tuple[str, float]:
    reader = _get_easy_reader()
    results = reader.readtext(np.array(image), detail=1, paragraph=False)
    lines: list[str] = []
    scores: list[float] = []
    for _box, text, score in results:
        if text and str(text).strip():
            lines.append(str(text).strip())
            scores.append(float(score))
    confidence = sum(scores) / len(scores) if scores else 0.0
    return "\n".join(lines), max(0.0, min(1.0, confidence))


# ---------------------------------------------------------------------------
# Public API & Escalation Gate
# ---------------------------------------------------------------------------

def resolve_engine(requested: str | None = None) -> str:
    req = (requested or settings.ocr_engine or "auto").lower()
    if req in ("tesseract", "rapidocr", "easyocr", "vision"):
        return req
    if _tesseract_available():
        return "tesseract"
    if _rapidocr_available():
        return "rapidocr"
    return "easyocr"


def ocr_image(data: bytes, *, engine: str | None = None) -> tuple[str, str, float]:
    """
    Run local OCR and return ``(text, engine_used, confidence 0..1)``.

    Raises ``OcrError`` only when no local OCR engine can run (caller can still
    escalate directly to TokenHarbor Vision VLM).
    """
    chosen = resolve_engine(engine)
    if chosen == "vision":
        raise OcrError("OCR_ENGINE=vision skips local OCR")

    image = preprocess_for_ocr(data)

    if chosen == "tesseract" and _tesseract_available():
        try:
            text, conf = _run_tesseract(image)
            return text, "tesseract", conf
        except Exception as exc:  # noqa: BLE001
            log.warning("tesseract failed, trying fallback: %s", exc)

    if chosen in ("rapidocr", "auto", "tesseract") and _rapidocr_available():
        try:
            text, conf = _run_rapidocr(image)
            return text, "rapidocr", conf
        except Exception as exc:  # noqa: BLE001
            log.warning("rapidocr failed, trying easyocr: %s", exc)

    try:
        text, conf = _run_easyocr(image)
        return text, "easyocr", conf
    except ImportError as exc:
        raise OcrError(
            "No local OCR engine available (Tesseract/RapidOCR/EasyOCR)."
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise OcrError(f"OCR failed: {exc}") from exc


def should_escalate_to_vision(
    text: str,
    *,
    engine_used: str,
    confidence: float,
    extraction_mode: str = "standard",
    visual_reason: str = "",
) -> tuple[bool, str]:
    """Decide whether a visual page should be transcribed by TokenHarbor Vision VLM."""
    if extraction_mode == "accurate":
        return True, "accurate-mode"
    if visual_reason in ("legacy-bijoy-font", "bijoy-mojibake", "broken-bengali-shaping"):
        return True, visual_reason
    if engine_used in ("ocr-unavailable", "pending-visual") or not text.strip():
        return True, "no-local-ocr-text"

    # P-029: RapidOCR default weights only cover Chinese + English (ZERO Bengali!).
    # Always escalate if CJK hallucinations appear, on photographed/embedded notices
    # (which frequently contain Bengali tables alongside an English header), or when
    # confidence/length is low.
    if engine_used == "rapidocr":
        if len(_CJK_RE.findall(text)) >= 2:
            return True, "rapidocr-cjk-misread-bengali"
        if (
            visual_reason in ("uploaded-image", "large-embedded-image", "scanned-or-sparse-text")
            and (settings.ocr_engine or "auto").lower() != "rapidocr"
        ):
            return True, "rapidocr-no-bengali-support"
        if confidence < 0.85 or len(text.strip()) < 60:
            return True, f"rapidocr-low-confidence({confidence:.2f})"

    has_bengali = bool(_BENGALI_RE.search(text))
    threshold = (
        settings.vision_fallback_confidence_bn
        if has_bengali
        else settings.vision_fallback_confidence
    )
    if confidence < threshold:
        return True, f"low-confidence({confidence:.2f}<{threshold:.2f})"

    health = assess_text_health(text)
    if not health.healthy:
        return True, f"ocr-health:{health.reason}"

    return False, "local-ocr-sufficient"
