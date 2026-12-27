"""Document validation, text extraction (PDF via PyMuPDF, DOCX via python-docx), and OCR fallback."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
}
MAX_BYTES = 25 * 1024 * 1024  # 25 MB


def validate_upload(filename: str, data: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Supported formats: PDF, DOCX, PNG, JPG/JPEG.")
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > MAX_BYTES:
        raise ValueError("File exceeds the 25 MB upload limit.")
    kind = ALLOWED_EXTENSIONS[ext]
    if kind == "pdf" and not data.startswith(b"%PDF"):
        raise ValueError("File signature does not match a valid PDF document.")
    if kind == "docx" and not data.startswith(b"PK"):
        raise ValueError("File signature does not match a valid DOCX archive.")
    if kind == "image" and not (data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8")):
        raise ValueError("File signature does not match a valid PNG or JPEG image.")
    return kind


def ocr_image(image: Any) -> str:
    try:
        import pytesseract

        return pytesseract.image_to_string(image).strip()
    except Exception as e:
        raise RuntimeError(f"OCR unavailable (ensure Tesseract is installed on PATH): {e}")


def extract_document(path: str, kind: str) -> dict[str, Any]:
    """
    Extract text, headings, and tables while preserving structure.
    Never silently skips unreadable pages; reports every page warning explicitly.
    Returns dict: {text, page_count, status, note, pages_needing_ocr}
    """
    notes: list[str] = []

    if kind == "docx":
        import docx
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        doc = docx.Document(path)
        parts: list[str] = []
        # Walk body children in exact document order so tables stay attached to their questions!
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                p = Paragraph(child, doc)
                txt = p.text.strip()
                if not txt:
                    continue
                style_name = (p.style.name or "") if p.style else ""
                if style_name.startswith("Heading"):
                    parts.append(f"## {txt}")
                else:
                    parts.append(txt)
            elif isinstance(child, CT_Tbl):
                table = Table(child, doc)
                rows = []
                for row in table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        rows.append("| " + " | ".join(cells) + " |")
                if rows:
                    parts.append("\n".join(rows))
        full_text = "\n\n".join(parts).strip()
        return {
            "text": full_text,
            "page_count": max(1, len(doc.sections)),
            "status": "ok" if full_text else "empty",
            "note": "" if full_text else "DOCX contained no readable text. Please review or paste text manually.",
            "ocr_used": False,
        }

    if kind == "pdf":
        import pymupdf
        from PIL import Image

        doc = pymupdf.open(path)
        page_count = len(doc)
        pages_text: list[str] = []
        ocr_used = False
        failed_pages: list[int] = []

        for idx, page in enumerate(doc, start=1):
            text = (page.get_text("text") or "").strip()
            if len(text) < 20:
                try:
                    pix = page.get_pixmap(dpi=200)
                    img = Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_text = ocr_image(img)
                    ocr_used = True
                    if ocr_text:
                        text = ocr_text
                        notes.append(f"Page {idx}: extracted via OCR")
                    else:
                        failed_pages.append(idx)
                        notes.append(f"Page {idx}: scanned page returned no text after OCR")
                except RuntimeError as e:
                    failed_pages.append(idx)
                    notes.append(f"Page {idx}: unreadable scanned page ({e})")
            pages_text.append(text if text else f"[Page {idx}: text could not be extracted — review manually]")

        doc.close()
        full_text = "\n\n".join(pages_text).strip()
        if failed_pages and len(failed_pages) == page_count:
            status = "failed"
        elif failed_pages:
            status = "partial"
        elif full_text:
            status = "ok"
        else:
            status = "empty"

        return {
            "text": full_text,
            "page_count": page_count,
            "status": status,
            "note": "; ".join(notes),
            "ocr_used": ocr_used,
        }

    # Image (PNG / JPG)
    from PIL import Image

    try:
        img = Image.open(path)
        text = ocr_image(img)
        if text:
            return {
                "text": text,
                "page_count": 1,
                "status": "ok",
                "note": "Extracted via OCR",
                "ocr_used": True,
            }
        return {
            "text": "",
            "page_count": 1,
            "status": "empty",
            "note": "OCR completed but detected no readable text. Enter or correct text manually.",
            "ocr_used": True,
        }
    except RuntimeError as e:
        return {
            "text": "",
            "page_count": 1,
            "status": "failed",
            "note": str(e),
            "ocr_used": False,
        }
