"""Text extraction for Vklass news attachments (PDF, docx, plain text).

Extraction is defensive: inputs are untrusted files, sizes are capped by the caller,
and anything that cannot be parsed returns a reason instead of raising.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any
from xml.etree import ElementTree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_DOCX_XML = 20 * 1024 * 1024  # uncompressed document.xml cap (zip bomb guard)


def extract_text(data: bytes, name: str, content_type: str = "") -> dict[str, Any]:
    """Return ``{"format", "text"}`` or ``{"format", "text": "", "error"}``."""

    kind = _kind(data, name, content_type)
    try:
        if kind == "pdf":
            return {"format": "pdf", "text": _pdf_text(data)}
        if kind == "docx":
            return {"format": "docx", "text": _docx_text(data)}
        if kind == "text":
            return {"format": "text", "text": data.decode("utf-8", errors="replace")}
    except Exception as error:  # noqa: BLE001 - untrusted files: report, never raise
        return {
            "format": kind,
            "text": "",
            "error": f"could not read file ({type(error).__name__})",
        }
    return {"format": kind, "text": "", "error": "unsupported file type for text extraction"}


def _kind(data: bytes, name: str, content_type: str) -> str:
    lowered = name.lower()
    if data.startswith(b"%PDF") or lowered.endswith(".pdf") or content_type == "application/pdf":
        return "pdf"
    if lowered.endswith(".docx") or "wordprocessingml" in content_type:
        return "docx"
    if lowered.endswith((".txt", ".csv")) or content_type.startswith("text/"):
        return "text"
    return lowered.rsplit(".", 1)[-1] if "." in lowered else "unknown"


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return _tidy("\n\n".join(page for page in pages if page))


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > _MAX_DOCX_XML:
            raise ValueError("document.xml is too large")
        root = ElementTree.fromstring(archive.read(info))  # noqa: S314 - stdlib parser, no DTDs
    paragraphs = []
    for paragraph in root.iter(f"{_W}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag in (f"{_W}tab",):
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        paragraphs.append("".join(parts))
    return _tidy("\n".join(paragraphs))


def _tidy(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
