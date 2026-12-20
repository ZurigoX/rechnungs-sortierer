"""Bezahlt-Stempel auf der ersten Seite eines PDFs.

Der Stempel ist eine Anmerkung (FreeText): roter Rahmen, roter Text 'Bezahlt: 2026.12.24' und darunter der
Benutzername. Er wird in jedem PDF-Programm angezeigt und mitgedruckt, laesst sich aber wieder entfernen oder
ersetzen (die Seite selbst bleibt unveraendert).

Lage 'automatisch': die erste Stelle, unter der nichts Sichtbares liegt (Pixelbild der Seite - auch Scans,
Bilder, Linien - plus Text, OCR-Woerter, Bilder und Zeichnungen): oben rechts, oben links, unten rechts,
unten links, dann am oberen/unteren Rand entlang, dann irgendwo. Gibt es keine, die Ecke, die am wenigsten
verdeckt (Placement.free = False, Hinweis in .note). Sonst fest: eine Ecke oder 'x,y' aus der Vorschau.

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
WIDTH, HEIGHT, MARGIN = 175.0, 30.0, 24.0      # Mindestbreite; Hoehe fuer eine Zeile
LINE = 17.0                                    # jede weitere Zeile (Benutzername)
FONT = 14
RED = (0.80, 0.05, 0.05)
POSITIONS = ["automatisch", "oben rechts", "oben links", "unten rechts", "unten links"]
INK_SHARE = 0.003                              # so viel 'Farbe' darf unter dem Stempel liegen (Scan-Kruemel)


def default_user() -> str:
    """Windows-Benutzer (USERNAME), sonst der Anmeldename."""
    name = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not name:
        try:
            name = os.getlogin()
        except OSError:
            name = ""
    return name.strip()


def user_name(setting: str | None) -> str:
    """Name im Stempel: Einstellung 'stempel_name' (leer = Windows-Benutzer, '-' = kein Name)."""
    s = (setting or "").strip()
    if s == "-":
        return ""
    return s or default_user()


def normalize_date(text: str) -> str:
    """'24.12.2026', '2026-12-24', '2026.12.24', '1.2.26', '25. Dezember 2026', 'Dec 25, 2026' ... -> '2026.12.24'.

    Steht mehr Text dabei (aus dem PDF markiert: 'bezahlt am 25. Dezember 2026'), gilt das erste Datum darin.
    '' wenn kein gueltiges Datum."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return ""
    m = re.fullmatch(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})", t)
        if not m:
            return _date_in_text(t)
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
    return _checked(y, mo, d)


def _checked(y: int, mo: int, d: int) -> str:
    try:
        import datetime
        datetime.date(y, mo, d)
    except ValueError:
        return ""
    return f"{y:04d}.{mo:02d}.{d:02d}"


def _date_in_text(text: str) -> str:
    """Erstes Datum in einem Text - auch ausgeschrieben (de/en/fr/it), wie bei den anderen Datumsfeldern."""
    from app.recognition.fields import dates_in_line
    for _pos, iso, _word in dates_in_line(text):
        iso = iso.split("/")[0]
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso)
        if m:
            out = _checked(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if out:
                return out
    return ""


_PAID = re.compile(r"(bezahlt|beglichen|dankend erhalten|zahlung erhalten|betrag erhalten|zahlungseingang|"
                   r"\bpaid\b|pay[ée]e?\b|pagato)", re.I)
_NOT_PAID = re.compile(r"(\bbis\b|zahlbar|f[äa]llig|sp[äa]testens|\bdue\b|until|innert|innerhalb|noch nicht|"
                       r"nicht bezahlt|unpaid|\bzu bezahlen|bitte)", re.I)


def find_paid_date(text: str) -> str:
    """Vorschlag aus dem Text: 'Bezahlt am 25. Dezember 2026', 'Betrag dankend erhalten: 03.11.2026' ...
    (nicht: 'zahlbar bis', 'bitte bezahlen bis'). '' = nichts gefunden."""
    for line in (text or "").splitlines():
        m = _PAID.search(line)
        if not m or _NOT_PAID.search(line):
            continue
        d = _date_in_text(line[m.end():m.end() + 40])
        if d:
            return d
    return ""


def text_for(date: str, user: str = "") -> str:
    return f"Bezahlt: {date}" + (f"\n{user}" if user else "")


def size_for(text: str) -> tuple[float, float]:
    """Breite und Hoehe des Stempels fuer diesen Text."""
    lines = text.split("\n")
    w = max(pymupdf.get_text_length(ln, fontname="helv", fontsize=FONT) for ln in lines) + 30
    return max(WIDTH, w), HEIGHT + LINE * (len(lines) - 1)


def _remove(page) -> int:
    n = 0
    for a in list(page.annots() or []):
        info = a.info or {}
        if info.get("subject") == SUBJECT or info.get("title") == AUTHOR and "Bezahlt" in (info.get("content") or ""):
            page.delete_annot(a)
            n += 1
    return n


class Placement:
    """Wo der Stempel steht. free=False: kein freier Platz gefunden (verdeckt evtl. etwas). Wahr, wenn gesetzt."""

    def __init__(self, rect=None, where: str = "", free: bool = True):
        self.rect, self.where, self.free = rect, where, free

    def __bool__(self) -> bool:
        return self.rect is not None

    @property
    def note(self) -> str:
        if not self or self.free:
            return ""
        return (f"Bezahlt-Stempel: kein freier Platz auf Seite 1 – {self.where} gesetzt (verdeckt evtl. etwas; "
                "Ort wählbar beim Feld «Bezahlt»)")


def _corners(page, w: float, h: float) -> dict[str, pymupdf.Rect]:
    r = page.rect
    return {"oben rechts": pymupdf.Rect(r.x1 - MARGIN - w, r.y0 + MARGIN, r.x1 - MARGIN, r.y0 + MARGIN + h),
            "oben links": pymupdf.Rect(r.x0 + MARGIN, r.y0 + MARGIN, r.x0 + MARGIN + w, r.y0 + MARGIN + h),
            "unten rechts": pymupdf.Rect(r.x1 - MARGIN - w, r.y1 - MARGIN - h, r.x1 - MARGIN, r.y1 - MARGIN),
            "unten links": pymupdf.Rect(r.x0 + MARGIN, r.y1 - MARGIN - h, r.x0 + MARGIN + w, r.y1 - MARGIN)}


def _where(page, c) -> str:
    r = page.rect
    cy, cx = (c.y0 + c.y1) / 2 - r.y0, (c.x0 + c.x1) / 2 - r.x0
    v = "oben" if cy < r.height / 3 else ("unten" if cy > r.height * 2 / 3 else "Mitte")
    hz = "links" if cx < r.width / 3 else ("rechts" if cx > r.width * 2 / 3 else "Mitte")
    return f"freie Stelle {v} {hz}" if v != hz else "freie Stelle Mitte"


def _candidates(page, w: float, h: float):
    """Moeglichst oben: von oben nach unten, jede Zeile von links nach rechts (Issue 2026.12.20)."""
    r = page.rect
    m, step = MARGIN / 2, 12.0
    xs = [r.x0 + m + k * step for k in range(int(max(0.0, r.width - 2 * m - w) / step) + 1)]
    right = r.x1 - m - w
    if xs and right - xs[-1] > 1:                     # auch ganz rechts buendig probieren
        xs.append(right)
    y = r.y0 + m
    while y + h <= r.y1 - m + 0.01:
        for x in xs:
            c = pymupdf.Rect(x, y, x + w, y + h)
            yield _where(page, c), c
        y += step


def _obstacles(page, extra=()) -> list:
    """Text (auch unsichtbarer OCR-Text), Bilder und Zeichnungen - ausser Flaechen fast so gross wie die Seite
    (Hintergrund, eingescannte Seite: dort entscheidet das Pixelbild bzw. die OCR-Woerter)."""
    area = abs(page.rect)
    rot = page.rotation_matrix                  # Angaben des PDFs sind ungedreht; hier zaehlt die Ansicht
    out = []
    try:
        out += [pymupdf.Rect(w[:4]) * rot for w in page.get_text("words")]
    except Exception:
        pass
    try:
        out += [pymupdf.Rect(i["bbox"]) * rot for i in page.get_image_info()]
    except Exception:
        pass
    try:
        for d in page.get_drawings():
            rc = pymupdf.Rect(d["rect"]) * rot
            rc.x0, rc.y0, rc.x1, rc.y1 = rc.x0 - 1, rc.y0 - 1, rc.x1 + 1, rc.y1 + 1   # Linien haben keine Flaeche
            out.append(rc)
    except Exception:
        pass
    for e in extra or ():
        try:
            out.append(pymupdf.Rect(e.x0, e.y0, e.x1, e.y1) if hasattr(e, "x0") else pymupdf.Rect(e))
        except Exception:
            pass
    return [o for o in out if abs(o) < area * 0.6]


class _Ink:
    """Pixelbild der Seite (grau, ca. 50 dpi): wie viel 'Farbe' liegt in einem Bereich? Erkennt alles Sichtbare -
    Text, Bilder, Linien, eingescannte Seiten."""

    SCALE = 0.7

    def __init__(self, page):
        self.ok = False
        try:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(self.SCALE, self.SCALE), colorspace=pymupdf.csGRAY,
                                  alpha=False)
        except Exception:
            return
        self.w, self.h, self.stride, self.data = pix.width, pix.height, pix.stride, pix.samples
        self.x0, self.y0 = page.rect.x0, page.rect.y0
        # Papierfarbe: haeufigster Grauwert (Scans sind selten reinweiss); Farbe = deutlich dunkler
        from collections import Counter
        bg = Counter(self.data[::7]).most_common(1)[0][0] if self.data else 255
        limit = max(0, min(bg, 255) - 28)
        self.table = bytes(1 if v < limit else 0 for v in range(256))
        self.ok = True

    def share(self, rect) -> float:
        if not self.ok:
            return 0.0
        s = self.SCALE
        x0 = max(0, int((rect.x0 - self.x0) * s))
        x1 = min(self.w, int((rect.x1 - self.x0) * s) + 1)
        y0 = max(0, int((rect.y0 - self.y0) * s))
        y1 = min(self.h, int((rect.y1 - self.y0) * s) + 1)
        if x1 <= x0 or y1 <= y0:
            return 1.0
        dark = 0
        for y in range(y0, y1):
            row = self.data[y * self.stride + x0: y * self.stride + x1]
            dark += row.translate(self.table).count(1)
        return dark / ((x1 - x0) * (y1 - y0))


def place(page, w: float, h: float, position: str = "automatisch", extra=()) -> Placement:
    """Ort fuer den Stempel. position: 'automatisch' (freie Stelle suchen: von oben nach unten, jede Zeile von
    links nach rechts - also moeglichst oben), eine Ecke, oder 'x,y' (Punkte, linke obere Ecke - in der Vorschau
    gewaehlt)."""
    pos = (position or "automatisch").strip()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", pos)
    if m:
        r = page.rect
        x = min(max(float(m.group(1)), r.x0), r.x1 - w)
        y = min(max(float(m.group(2)), r.y0), r.y1 - h)
        return Placement(pymupdf.Rect(x, y, x + w, y + h), "an der gewählten Stelle")
    corners = _corners(page, w, h)
    if pos in corners:
        return Placement(corners[pos], pos)
    obstacles = _obstacles(page, extra)
    ink = _Ink(page)
    for name, c in _candidates(page, w, h):
        test = pymupdf.Rect(c.x0 - 3, c.y0 - 3, c.x1 + 3, c.y1 + 3)
        if ink.share(test) > INK_SHARE:
            continue
        if any(test.intersects(o) for o in obstacles):
            continue
        return Placement(c, name)
    # nirgends frei: die Ecke, die am wenigsten verdeckt
    best = min(corners.items(), key=lambda kv: ink.share(kv[1]) if ink.ok else
               sum(1 for o in obstacles if kv[1].intersects(o)))
    return Placement(best[1], best[0], free=False)


def _free_rect(page) -> pymupdf.Rect:                       # aeltere Aufrufe/Tests
    return place(page, WIDTH, HEIGHT).rect


def apply(doc, date: str, user: str = "", position: str = "automatisch", extra=()) -> Placement:
    """Stempel auf Seite 1 setzen (vorhandenen ersetzen); date '' = entfernen.

    user: zweite Zeile (Benutzername); extra: weitere Hindernisse (OCR-Woerter bei Scans).
    Liefert den Ort (wahr, wenn gesetzt; .note: Hinweis, wenn kein freier Platz)."""
    if not doc.page_count:
        return Placement()
    page = doc[0]
    _remove(page)
    if not date:
        return Placement()
    text = text_for(date, user)
    w, h = size_for(text)
    where = place(page, w, h, position, extra)
    # Rahmen in der Textfarbe (rot); eine eigene Rahmenfarbe ginge nur mit Rich-Text
    # gedrehte Seite (z. B. quer gescannt, aufrecht abgelegt): Lage umrechnen, Text mitdrehen
    a = page.add_freetext_annot(where.rect * page.derotation_matrix, text, fontsize=FONT, fontname="helv",
                                text_color=RED, fill_color=(1, 1, 1), border_width=2, align=1, opacity=0.95,
                                rotate=page.rotation)
    a.set_info(title=AUTHOR, subject=SUBJECT, content=text)
    a.set_flags(pymupdf.PDF_ANNOT_IS_PRINT)
    a.update()
    return where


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


def stamp_file(path: str | Path, date: str, user: str = "", position: str = "automatisch",
               extra=()) -> Placement:
    """Stempel in einer bestehenden PDF-Datei setzen/entfernen (sicher: erst Kopie, dann ersetzen)."""
    path = Path(path)
    doc = pymupdf.open(stream=path.read_bytes(), filetype="pdf")
    try:
        where = apply(doc, date, user, position, extra)
        tmp = path.with_suffix(".stempel.tmp")
        doc.save(str(tmp), garbage=3, deflate=True)
    finally:
        doc.close()
    os.replace(tmp, path)
    return where
