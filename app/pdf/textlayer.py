"""Abgelegte PDFs durchsuchbar machen.

1. Schriften mit Zeichen im privaten Unicode-Bereich (z. B. Bank-PDF/A, 'S' als U+E053): die
   Zuordnungstabelle der Schrift (ToUnicode) wird korrigiert. Aussehen unveraendert, aber Text kopieren
   und suchen liefert danach lesbaren Text.
2. Seiten, die per Texterkennung gelesen werden mussten (Scans, unlesbare Schrift): der erkannte Text wird
   unsichtbar ueber das Bild gelegt (wie bei "durchsuchbaren PDFs" aus dem Scanner).
"""
from __future__ import annotations

import re

import pymupdf

_HEX = re.compile(r"<([0-9A-Fa-f]+)>")
_BFCHAR = re.compile(r"beginbfchar(.*?)endbfchar", re.S)
_BFRANGE = re.compile(r"beginbfrange(.*?)endbfrange", re.S)
_PAIR = re.compile(r"(<[0-9A-Fa-f]+>)\s*(<[0-9A-Fa-f]+>)")
_RANGE = re.compile(r"(<[0-9A-Fa-f]+>)\s*(<[0-9A-Fa-f]+>)\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])")


def _fix_unit(u: int) -> int:
    if 0xE020 <= u <= 0xE0FF:
        return u - 0xE000
    if 0xF020 <= u <= 0xF0FF:
        return u - 0xF000
    return u


def _fix_hex(token: str) -> str:
    """'<E053>' -> '<0053>' (UTF-16, je 4 Hex-Stellen)."""
    h = token.strip("<>")
    if len(h) % 4:
        return token
    units = [_fix_unit(int(h[i:i + 4], 16)) for i in range(0, len(h), 4)]
    return "<" + "".join(f"{u:04X}" for u in units) + ">"


def fix_cmap(text: str) -> str:
    """Ziele einer ToUnicode-Tabelle aus dem privaten Bereich zurueckholen (Quellcodes bleiben)."""
    def chars(m):
        return "beginbfchar" + _PAIR.sub(lambda p: p.group(1) + " " + _fix_hex(p.group(2)), m.group(1)) + \
            "endbfchar"

    def ranges(m):
        def one(p):
            dst = p.group(3)
            dst = _HEX.sub(lambda h: _fix_hex(h.group(0)), dst) if dst.startswith("[") else _fix_hex(dst)
            return f"{p.group(1)} {p.group(2)} {dst}"
        return "beginbfrange" + _RANGE.sub(one, m.group(1)) + "endbfrange"
    return _BFRANGE.sub(ranges, _BFCHAR.sub(chars, text))


def _has_pua(text: str) -> bool:
    for tok in _HEX.findall(text):
        if len(tok) % 4 == 0 and any(0xE020 <= int(tok[i:i + 4], 16) <= 0xF0FF for i in range(0, len(tok), 4)):
            return True
    return False


def fix_pua_fonts(doc: pymupdf.Document) -> int:
    """ToUnicode-Tabellen aller Schriften korrigieren. Liefert die Zahl geaenderter Tabellen."""
    seen, n = set(), 0
    for page in doc:
        for f in page.get_fonts(full=True):
            xref = f[0]
            for x in {xref, *_descendants(doc, xref)}:
                kind, val = doc.xref_get_key(x, "ToUnicode")
                if kind != "xref":
                    continue
                tu = int(val.split()[0])
                if tu in seen:
                    continue
                seen.add(tu)
                try:
                    text = doc.xref_stream(tu).decode("latin-1")
                except Exception:
                    continue
                if not _has_pua(text):
                    continue
                new = fix_cmap(text)
                if new != text:
                    doc.update_stream(tu, new.encode("latin-1"))
                    n += 1
    return n


def _descendants(doc, xref: int) -> list[int]:
    kind, val = doc.xref_get_key(xref, "DescendantFonts")
    if kind == "array":
        return [int(x) for x in re.findall(r"(\d+) 0 R", val)]
    return []


def add_text_layer(page: pymupdf.Page, words) -> int:
    """Erkannte Woerter (Lage in PDF-Punkten, wie angezeigt) unsichtbar auf die Seite schreiben."""
    n = 0
    derot = page.derotation_matrix
    for w in words:
        text = str(w.text).strip()
        if not text:
            continue
        h = max(w.y1 - w.y0, 1.0)
        size = max(min(h * 0.9, 72), 3)
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=size) or 1.0
        sx = max((w.x1 - w.x0) / width, 0.05)
        # Lage wie angezeigt (gedrehte Seite) -> Seitenkoordinaten; Breite in Schreibrichtung anpassen
        origin = pymupdf.Point(w.x0, w.y1 - h * 0.18) * derot
        stretch = pymupdf.Matrix(1, sx) if page.rotation in (90, 270) else pymupdf.Matrix(sx, 1)
        try:
            page.insert_text(origin, text, fontsize=size, fontname="helv", render_mode=3,
                             rotate=page.rotation, morph=(origin, stretch))
            n += 1
        except Exception:
            continue
    return n


def needs_text_layer(page: pymupdf.Page, min_chars: int = 30) -> bool:
    from app.pdf.reader import page_text_by_lines, unreadable_share
    text = page_text_by_lines(page)
    if unreadable_share(text) > 0.3:
        return True
    return len(text.strip()) < min_chars and bool(page.get_images())   # Scan: Bild ohne (genug) Text


def make_searchable(doc: pymupdf.Document, settings=None, words_for=None, ocr: bool = True) -> dict:
    """Ganze Ausgabedatei: Schriften reparieren, OCR-Seiten mit Textebene versehen.

    words_for(i) -> erkannte Woerter der Ausgabeseite i (z. B. aus der Sitzung) oder None; ohne Woerter
    wird die Seite hier per Texterkennung gelesen (wenn ocr und Tesseract vorhanden).
    """
    fixed = fix_pua_fonts(doc)
    layered = 0
    min_chars = getattr(settings, "min_text_chars", 30) if settings else 30
    for i, page in enumerate(doc):
        if not needs_text_layer(page, min_chars):
            continue
        words = words_for(i) if words_for else None
        if words is None and ocr and settings is not None:
            from app.pdf.tables import _ocr_words
            words = _ocr_words(page, settings)
        if words and add_text_layer(page, words):
            layered += 1
    return {"schriften": fixed, "seiten": layered}
