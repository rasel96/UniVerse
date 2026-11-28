"""
Universal file-type sniffer & container security guard.

Validates extension, container magic bytes, OOXML internal structure (DOCX,
PPTX, XLSX), zip-bomb decompression limits, and UTF/NUL safety for plain text
formats. Extension alone is never trusted.
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass

# Extension -> (DB file_format enum value, canonical extension)
EXTENSION_MAP: dict[str, tuple[str, str]] = {
    ".pdf": ("PDF", ".pdf"),
    ".docx": ("DOCX", ".docx"),
    ".pptx": ("PPTX", ".pptx"),
    ".xlsx": ("XLSX", ".xlsx"),
    ".csv": ("CSV", ".csv"),
    ".txt": ("TXT", ".txt"),
    ".md": ("MD", ".md"),
    ".markdown": ("MD", ".md"),
    ".html": ("HTML", ".html"),
    ".htm": ("HTML", ".html"),
    ".json": ("JSON", ".json"),
    ".jpg": ("IMAGE_JPG", ".jpg"),
    ".jpeg": ("IMAGE_JPG", ".jpg"),
    ".png": ("IMAGE_PNG", ".png"),
    ".webp": ("IMAGE_WEBP", ".webp"),
    ".tif": ("IMAGE_TIFF", ".tiff"),
    ".tiff": ("IMAGE_TIFF", ".tiff"),
    ".bmp": ("IMAGE_BMP", ".bmp"),
    ".heic": ("IMAGE_HEIC", ".heic"),
    ".heif": ("IMAGE_HEIC", ".heif"),
}

IMAGE_FILE_TYPES: frozenset[str] = frozenset(
    {"IMAGE_JPG", "IMAGE_PNG", "IMAGE_WEBP", "IMAGE_TIFF", "IMAGE_BMP", "IMAGE_HEIC"}
)

TEXT_FILE_TYPES: frozenset[str] = frozenset({"TXT", "MD", "CSV", "HTML", "JSON"})

OOXML_REQUIRED_MEMBER: dict[str, str] = {
    "DOCX": "word/document.xml",
    "PPTX": "ppt/presentation.xml",
    "XLSX": "xl/workbook.xml",
}

MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "PDF": (b"%PDF-",),
    "IMAGE_JPG": (b"\xff\xd8\xff",),
    "IMAGE_PNG": (b"\x89PNG\r\n\x1a\n",),
    "IMAGE_WEBP": (b"RIFF",),
    "IMAGE_TIFF": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
    "IMAGE_BMP": (b"BM",),
    "DOCX": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    "PPTX": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    "XLSX": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
}

_HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
_MAX_ZIP_UNCOMPRESSED_BYTES = 150 * 1024 * 1024  # 150 MB zip-bomb cap
_MAX_ZIP_ENTRIES = 4000


@dataclass(frozen=True)
class SniffedFile:
    file_type: str
    extension: str
    ok: bool
    reason: str | None = None


def _check_text_bytes(data: bytes, file_type: str, *, is_full: bool = True) -> str | None:
    if not data:
        return "File is empty"
    # UTF-16 legitimately contains NUL bytes; allow BOM-prefixed UTF-16.
    has_utf16_bom = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not has_utf16_bom and b"\x00" in data[:8192]:
        return f"Binary content detected; file is not a valid {file_type.lower()} document"

    decoded: str | None = None
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1252"):
        try:
            decoded = data[:65536].decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        return "File text encoding could not be decoded (expected UTF-8 or UTF-16)"

    # P-033: Reject non-NUL binary payloads decoded permissively as CP1252
    sample = decoded[:8192]
    if sample:
        ctrl = sum(1 for ch in sample if ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
        if ctrl / len(sample) > 0.05:
            return f"Binary control bytes detected; file is not a valid {file_type.lower()} document"

    if file_type == "JSON" and is_full and len(data) > 0:
        try:
            full_text = data.decode("utf-8-sig")
            json.loads(full_text)
        except Exception:  # noqa: BLE001
            return "File does not contain valid JSON"
    return None


def _check_ooxml_zip(data: bytes, file_type: str) -> str | None:
    """Verify OOXML archive structure and guard against zip bombs when full bytes are given."""
    if len(data) <= 256:
        # Caller passed only a short header slice; magic check already succeeded.
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                return "Archive contains too many internal entries"
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
                return "Archive exceeds safe decompressed size limit"
            required = OOXML_REQUIRED_MEMBER.get(file_type)
            names = {info.filename for info in infos}
            if required and required not in names:
                return f"ZIP archive is not a valid {file_type} document"
    except zipfile.BadZipFile:
        return f"Corrupted or invalid {file_type} archive"
    return None


def sniff_file_type(filename: str, data: bytes, *, is_full: bool = True) -> SniffedFile:
    """
    Decide the real file kind from extension, magic bytes, and structural checks.

    Accepts either a leading header slice (``is_full=False``) or the full file
    payload (``is_full=True``, preferred, since full bytes also validate JSON
    syntax, OOXML archive members, and zip-bomb bounds).
    """
    lowered = (filename or "").strip().lower()
    dot = lowered.rfind(".")
    if dot == -1:
        return SniffedFile("TXT", ".txt", False, "File must have an extension")

    ext = lowered[dot:]
    mapped = EXTENSION_MAP.get(ext)
    if mapped is None:
        supported = ", ".join(sorted(EXTENSION_MAP.keys()))
        return SniffedFile(
            "TXT",
            ext,
            False,
            f"Unsupported file type {ext!r}. Supported: {supported}",
        )

    file_type, canonical_ext = mapped
    head = data[:64]

    if file_type in TEXT_FILE_TYPES:
        err = _check_text_bytes(data, file_type, is_full=is_full)
        if err:
            return SniffedFile(file_type, canonical_ext, False, err)
        return SniffedFile(file_type, canonical_ext, True)

    if file_type == "IMAGE_HEIC":
        if len(head) < 12 or head[4:8] != b"ftyp" or head[8:12] not in _HEIC_BRANDS:
            return SniffedFile(file_type, canonical_ext, False, "Not a valid HEIC/HEIF image")
        return SniffedFile(file_type, canonical_ext, True)

    signatures = MAGIC_SIGNATURES.get(file_type, ())
    if signatures and not any(head.startswith(sig) for sig in signatures):
        return SniffedFile(
            file_type,
            canonical_ext,
            False,
            f"File contents do not look like a valid {file_type.lower()}",
        )

    if file_type == "IMAGE_WEBP" and head[8:12] != b"WEBP":
        return SniffedFile(file_type, canonical_ext, False, "Not a valid WEBP image")

    if file_type in OOXML_REQUIRED_MEMBER:
        err = _check_ooxml_zip(data, file_type)
        if err:
            return SniffedFile(file_type, canonical_ext, False, err)

    return SniffedFile(file_type, canonical_ext, True)
