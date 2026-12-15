"""PDF einlesen: Text direkt auslesen, bei Scans per OCR."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

from app.pdf.ocr import OcrUnavailable, ocr_image
from app.settings import Settings


@dataclass
class PageContent:
    number: int          # 1-basiert
    text: str
    method: str          # 'text' | 'ocr' | 'ocr_failed' | 'empty'


class PdfProblem(RuntimeError):
    """Passwortgeschuetzt, beschaedigt usw."""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_pdf(path: str | Path, settings: Settings | None = None,
             use_ocr: bool = True) -> list[PageContent]:
    settings = settings or Settings.load()
    try:
        doc = fitz.open(str(path))
    except Exception as e:
        raise PdfProblem(f"PDF nicht lesbar: {e}") from e
    if doc.needs_pass:
        raise PdfProblem("PDF ist passwortgeschuetzt")

    pages: list[PageContent] = []
    for page in doc:
        text = page.get_text("text") or ""
        if len(text.strip()) >= settings.min_text_chars:
            pages.append(PageContent(page.number + 1, text, "text"))
            continue
        if not use_ocr:
            pages.append(PageContent(page.number + 1, text, "empty" if not text.strip() else "text"))
            continue
        pix = page.get_pixmap(dpi=settings.ocr_dpi)
        from PIL import Image
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        try:
            ocr_text = ocr_image(img, settings)
            method = "ocr" if ocr_text.strip() else "empty"
            pages.append(PageContent(page.number + 1, ocr_text, method))
        except OcrUnavailable:
            pages.append(PageContent(page.number + 1, text, "ocr_failed"))
    doc.close()
    return pages
