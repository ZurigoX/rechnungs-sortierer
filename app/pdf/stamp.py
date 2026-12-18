"""Bezahlt-Stempel auf der ersten Seite eines PDFs.

Der Stempel ist eine Anmerkung (FreeText): roter Rahmen, roter Text 'Bezahlt: 2026.12.24'. Er wird in jedem
PDF-Programm angezeigt und mitgedruckt, laesst sich aber wieder entfernen oder ersetzen (die Seite selbst
bleibt unveraendert). Lage: oben rechts; steht dort Text, oben links, sonst unten rechts bzw. links.

    apply(doc, "2026.12.24")       # offenes pymupdf-Dokument (z. B. beim Ablegen, vor dem Speichern)
    stamp_file(path, "2026.12.24") # bereits abgelegte Datei
    apply(doc, "")                 # Stempel entfernen
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pymupdf

SUBJECT = "Bezahlt-Stempel"
AUTHOR = "Rechnungs-Sortierer"
WIDTH, HEIGHT, MARGIN = 175.0, 30.0, 24.0
RED = (0.80, 0.05, 0.05)


def normalize_date(text: str) -> str:
    """'24.12.2026', '2026-12-24', '2026.12.24' -> '2026.12.24' ('' wenn kein gueltiges Datum)."""
    t = (text or "").strip()
    m = re.fullmatch(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})", t)
        if not m:
            return ""
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
    try:
        import datetime
        datetime.date(y, mo, d)
    except ValueError:
        return ""
    return f"{y:04d}.{mo:02d}.{d:02d}"


def text_for(date: str) -> str:
    return f"Bezahlt: {date}"


def _remove(page) -> int:
    n = 0
    for a in list(page.annots() or []):
        info = a.info or {}
        if info.get("subject") == SUBJECT or info.get("title") == AUTHOR and "Bezahlt" in (info.get("content") or ""):
            page.delete_annot(a)
            n += 1
    return n


def _free_rect(page) -> pymupdf.Rect:
    r = page.rect
    cands = [pymupdf.Rect(r.x1 - MARGIN - WIDTH, r.y0 + MARGIN, r.x1 - MARGIN, r.y0 + MARGIN + HEIGHT),
             pymupdf.Rect(r.x0 + MARGIN, r.y0 + MARGIN, r.x0 + MARGIN + WIDTH, r.y0 + MARGIN + HEIGHT),
             pymupdf.Rect(r.x1 - MARGIN - WIDTH, r.y1 - MARGIN - HEIGHT, r.x1 - MARGIN, r.y1 - MARGIN),
             pymupdf.Rect(r.x0 + MARGIN, r.y1 - MARGIN - HEIGHT, r.x0 + MARGIN + WIDTH, r.y1 - MARGIN)]
    try:
        words = [pymupdf.Rect(w[:4]) for w in page.get_text("words")]
    except Exception:
        words = []
    for c in cands:
        if not any(c.intersects(w) for w in words):
            return c
    return cands[0]


def apply(doc, date: str) -> bool:
    """Stempel auf Seite 1 setzen (vorhandenen ersetzen); date '' = entfernen. True = Stempel gesetzt."""
    if not doc.page_count:
        return False
    page = doc[0]
    _remove(page)
    if not date:
        return False
    rect = _free_rect(page)
    # Rahmen in der Textfarbe (rot); eine eigene Rahmenfarbe ginge nur mit Rich-Text
    a = page.add_freetext_annot(rect, text_for(date), fontsize=14, fontname="helv", text_color=RED,
                                fill_color=(1, 1, 1), border_width=2, align=1, opacity=0.95)
    a.set_info(title=AUTHOR, subject=SUBJECT, content=text_for(date))
    a.set_flags(pymupdf.PDF_ANNOT_IS_PRINT)
    a.update()
    return True


def read(doc) -> str:
    """Datum eines vorhandenen Stempels ('' = keiner)."""
    if not doc.page_count:
        return ""
    page = doc[0]                       # Seite festhalten, solange die Anmerkungen gelesen werden
    for a in page.annots() or []:
        if (a.info or {}).get("subject") == SUBJECT:
            m = re.search(r"\d{4}\.\d{2}\.\d{2}", a.info.get("content") or "")
            return m.group(0) if m else ""
    return ""


def stamp_file(path: str | Path, date: str) -> None:
    """Stempel in einer bestehenden PDF-Datei setzen/entfernen (sicher: erst Kopie, dann ersetzen)."""
    path = Path(path)
    doc = pymupdf.open(stream=path.read_bytes(), filetype="pdf")
    try:
        apply(doc, date)
        tmp = path.with_suffix(".stempel.tmp")
        doc.save(str(tmp), garbage=3, deflate=True)
    finally:
        doc.close()
    os.replace(tmp, path)
