"""PDF einlesen: Text direkt auslesen, bei Scans per OCR."""
from __future__ import annotations

import hashlib
import re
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


def page_text_by_lines(page) -> str:
    """Text zeilenweise nach optischer Position zusammensetzen.

    PDFs speichern Beschriftung und Wert oft getrennt (erst alle Labels, dann alle
    Werte). Hier werden Woerter mit gleicher Hoehe zu einer Zeile verbunden, sodass
    'Rechnungsdatum' und '01.12.2026' wieder nebeneinander stehen.
    """
    words = page.get_text("words")  # (x0, y0, x1, y1, text, block, line, word_no)
    if not words:
        return ""
    words = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list[tuple]] = []
    cur_yc = cur_h = None
    for w in words:
        yc, h = (w[1] + w[3]) / 2, max(w[3] - w[1], 1.0)
        if cur_yc is not None and abs(yc - cur_yc) <= 0.6 * min(h, cur_h):
            lines[-1].append(w)
        else:
            lines.append([w])
            cur_yc, cur_h = yc, h
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        parts = [ln[0][4]]
        for prev, w in zip(ln, ln[1:]):
            gap = w[0] - prev[2]
            parts.append(("  " if gap > 1.5 * max(w[3] - w[1], 1.0) else " ") + w[4])
        out.append(_join_spaced("".join(parts)))
    return "\n".join(out)


_SPACED = re.compile(r"(?<![^\s])(?:[A-ZÄÖÜ0-9] ){3,}[A-ZÄÖÜ](?![^\s])")


def _join_spaced(line: str) -> str:
    """Gesperrt gesetzte Titel zusammenziehen: 'S T E U E R R E C H N U N G' -> 'STEUERRECHNUNG'."""
    return _SPACED.sub(lambda m: m.group(0).replace(" ", ""), line)


def read_pdf(path: str | Path, settings: Settings | None = None,
             use_ocr: bool = True, progress=None) -> list[PageContent]:
    """Text aller Seiten (bei Bedarf per Texterkennung). progress(seite, seiten) nach jeder Seite."""
    settings = settings or Settings.load()
    try:
        doc = fitz.open(str(path))
    except Exception as e:
        raise PdfProblem(f"PDF nicht lesbar: {e}") from e
    if doc.needs_pass:
        raise PdfProblem("PDF ist passwortgeschuetzt")

    pages: list[PageContent] = []
    total = doc.page_count
    for page in doc:
        if progress:
            progress(len(pages), total)          # Seite len(pages)+1 wird jetzt gelesen
        text = page_text_by_lines(page)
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
    if progress:
        progress(total, total)
    return pages
