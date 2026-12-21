"""PDF einlesen: Text direkt auslesen, bei Scans per OCR."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

from app.pdf.ocr import OcrUnavailable, detect_rotation, ocr_image_data
from app.settings import Settings


@dataclass
class PageContent:
    number: int          # 1-basiert
    text: str
    method: str          # 'text' | 'ocr' | 'ocr_failed' | 'empty'
    words: list | None = field(default=None, compare=False, repr=False)   # Scan: Woerter mit Lage (PDF-Punkte)
    rotate: int = 0      # Scan quer/kopfueber: so weit (Grad, Uhrzeigersinn) drehen, damit der Text aufrecht steht


class PdfProblem(RuntimeError):
    """Passwortgeschuetzt, beschaedigt usw."""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def decode_pua(text: str) -> str:
    """Text aus 'privaten' Unicode-Zeichen zurueckholen.

    Manche Banken/Rechnungsprogramme (z. B. PDF/A aus HP Exstream) speichern die Schrift so, dass jedes
    Zeichen im privaten Bereich liegt: 'S' als U+E053 statt U+0053. Am Bildschirm sieht es richtig aus,
    herauskopiert erscheinen nur Kaestchen oder Punkte. Die Verschiebung um 0xE000 (bzw. 0xF000 bei
    Symbol-Schriften) wird hier rueckgaengig gemacht.
    """
    if not any("\ue000" <= c <= "\uf8ff" for c in text):
        return text
    out = []
    for c in text:
        o = ord(c)
        if 0xE020 <= o <= 0xE0FF:
            out.append(chr(o - 0xE000))
        elif 0xF020 <= o <= 0xF0FF:
            out.append(chr(o - 0xF000))
        else:
            out.append(c)
    return "".join(out)


def unreadable_share(text: str) -> float:
    """Anteil nicht lesbarer Zeichen (privater Bereich, Ersatzzeichen) an allen sichtbaren Zeichen."""
    vis = [c for c in text if not c.isspace()]
    if not vis:
        return 0.0
    bad = sum(1 for c in vis if "\ue000" <= c <= "\uf8ff" or c == "\ufffd" or ord(c) < 32)
    return bad / len(vis)


_LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
                            "\ufb05": "st", "\ufb06": "st"})


def page_words_decoded(page) -> list[tuple]:
    """Woerter wie page.get_text('words'), privater Zeichenbereich entschluesselt und an (neuen) Leerzeichen
    in einzelne Woerter geteilt (die x-Lage wird anteilig aufgeteilt)."""
    out = []
    for w in page.get_text("words"):
        t = decode_pua(w[4])
        if any("\ufb00" <= c <= "\ufb06" for c in t):   # Ligaturen (ff, fi, fl ...) als einzelne Buchstaben
            t = t.translate(_LIGATURES)
        if t == w[4] or " " not in t.strip():
            out.append((*w[:4], t.strip() or t, *w[5:]))
            continue
        x0, x1, n = w[0], w[2], max(len(t), 1)
        pos = 0
        for part in t.split(" "):
            if part:
                a = x0 + (x1 - x0) * pos / n
                b = x0 + (x1 - x0) * (pos + len(part)) / n
                out.append((a, w[1], b, w[3], part, *w[5:]))
            pos += len(part) + 1
    return out


def page_text_by_lines(page) -> str:
    """Text zeilenweise nach optischer Position zusammensetzen.

    PDFs speichern Beschriftung und Wert oft getrennt (erst alle Labels, dann alle
    Werte). Hier werden Woerter mit gleicher Hoehe zu einer Zeile verbunden, sodass
    'Rechnungsdatum' und '01.12.2026' wieder nebeneinander stehen.
    """
    words = page_words_decoded(page)  # (x0, y0, x1, y1, text, block, line, word_no)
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


def text_rotation(page) -> int:
    """Seite mit Textebene, aber quer/kopfueber (z. B. Scan, den der Scanner schon erkannt hat): aus der
    Schreibrichtung der Zeilen, wie weit (Grad, Uhrzeigersinn) die Seite gedreht werden muss. 0 = aufrecht."""
    votes: dict[int, int] = {}
    try:
        for b in page.get_text("dict").get("blocks", []):
            for line in b.get("lines", []):
                n = sum(len(s.get("text", "").strip()) for s in line.get("spans", []))
                if not n:
                    continue
                c, s = line.get("dir", (1, 0))
                deg = 0 if c > 0.7 else 180 if c < -0.7 else 90 if s < -0.7 else 270 if s > 0.7 else None
                if deg is not None:
                    votes[deg] = votes.get(deg, 0) + n
    except Exception:
        return 0
    total = sum(votes.values())
    if total < 20:
        return 0
    deg, n = max(votes.items(), key=lambda kv: kv[1])
    if deg == 0 or n < 0.6 * total:
        return (360 - page.rotation) % 360 if page.rotation and votes.get(0, 0) >= 0.6 * total else 0
    return (deg - page.rotation) % 360


def is_scan(page) -> bool:
    """Seite ist im Wesentlichen ein Bild (Scan), evtl. mit unsichtbarer Textebene des Scanners?"""
    try:
        area = abs(page.rect)
        if not area:
            return False
        covered = 0.0
        for info in page.get_image_info():
            r = fitz.Rect(info.get("bbox", (0, 0, 0, 0))) & page.rect
            covered = max(covered, abs(r))
        return covered >= 0.6 * area
    except Exception:
        return False


def read_pdf(path: str | Path, settings: Settings | None = None,
             use_ocr: bool = True, progress=None) -> list[PageContent]:
    """Text aller Seiten (bei Bedarf per Texterkennung). progress(seite, seiten) nach jeder Seite."""
    settings = settings or Settings.load()
    from app import formats
    if formats.kind(path) not in (None, "pdf"):    # Mail, Office, Text, Bild: ueber die Vorschau-PDF
        try:
            path = formats.preview_pdf(path)
        except formats.FormatProblem as e:
            raise PdfProblem(str(e)) from e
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
        if unreadable_share(text) > 0.3:          # Schrift ohne brauchbare Zeichen -> wie ein Scan behandeln
            text = ""
        scan_rot = 0
        if len(text.strip()) >= settings.min_text_chars:
            rot = text_rotation(page) if getattr(settings, "ocr_drehen", True) else 0
            if rot or not (use_ocr and getattr(settings, "ocr_drehen", True) and is_scan(page)):
                pages.append(PageContent(page.number + 1, text, "text", None, rot))
                continue
            # Scan mit Textebene des Scanners, die waagrecht liegt: hat der Scanner die Seite ungedreht (kopfueber/
            # quer) gelesen, ist diese Textebene Kauderwelsch -> Lage am Bild pruefen und dann selbst lesen
            pix = page.get_pixmap(dpi=settings.ocr_dpi)
            from PIL import Image
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            try:
                scan_rot = detect_rotation(img, settings)
            except Exception:
                scan_rot = 0
            from app import debuglog
            debuglog.log("Scan mit Textebene: Lage am Bild geprueft", seite=page.number + 1, drehen=scan_rot)
            if not scan_rot:
                pages.append(PageContent(page.number + 1, text, "text", None, 0))
                continue
            text = ""
        if not use_ocr:
            pages.append(PageContent(page.number + 1, text, "empty" if not text.strip() else "text"))
            continue
        if not scan_rot:
            pix = page.get_pixmap(dpi=settings.ocr_dpi)
            from PIL import Image
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        try:
            # Scan quer oder kopfueber? Dann das Bild aufrecht drehen; die Woerter gelten fuer die gedrehte Seite
            rot = scan_rot or (detect_rotation(img, settings) if getattr(settings, "ocr_drehen", True) else 0)
            if rot:
                img = img.rotate(-rot, expand=True)      # PIL dreht gegen den Uhrzeigersinn
            ocr_text, px = ocr_image_data(img, settings)     # Text und Lage in einem Durchgang
            method = "ocr" if ocr_text.strip() else "empty"
            from app.pdf.tables import Word
            f = 72.0 / settings.ocr_dpi
            words = [Word(x0 * f, y0 * f, x1 * f, y1 * f, t) for x0, y0, x1, y1, t in px]
            pages.append(PageContent(page.number + 1, ocr_text, method, words, rot))
        except OcrUnavailable:
            pages.append(PageContent(page.number + 1, text, "ocr_failed"))
    doc.close()
    if progress:
        progress(total, total)
    return pages
