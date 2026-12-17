"""Erkennung mit der Lage der Woerter auf der Seite.

1. Gelernte Bereiche je Lieferant: Wo stand die Rechnungsnummer (Datum, Betrag ...) bei diesem Lieferanten?
   Gemerkt wird der Bereich relativ zur Beschriftung daneben ("Anker", z. B. 'Rechnungsnummer') und
   zusaetzlich relativ zur Seite. Beim naechsten Dokument wird zuerst dort gelesen - so stimmt es auch, wenn
   der Scan verschoben oder skaliert ist (Anker) oder die Beschriftung fehlt (Seitenlage).
2. Wert neben oder unter einer Beschriftung: fehlt ein Wert nach der Text-Erkennung, wird er ueber die Lage
   gesucht - rechts daneben auf gleicher Hoehe oder direkt darunter (z. B. Infoblock rechts oben mit
   Beschriftungen in einer und Werten in der naechsten Spalte).

Koordinaten in PDF-Punkten, Ursprung oben links (wie die Woerter aus app.pdf.tables).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TOL = 3.0                 # Punkte Spielraum um einen Bereich


@dataclass
class Layout:
    words: list           # list[Word] (x0, y0, x1, y1, text)
    width: float
    height: float


# ---------------------------------------------------------------- Grundlagen
def _norm(t: str) -> str:
    return re.sub(r"[^\w]", "", t.lower())


def _center_in(w, rect) -> bool:
    cx, cy = (w.x0 + w.x1) / 2, (w.y0 + w.y1) / 2
    return rect[0] <= cx <= rect[2] and rect[1] <= cy <= rect[3]


def region_text(words, rect) -> str:
    """Text der Woerter, deren Mitte im Bereich liegt (zeilenweise, links nach rechts)."""
    from app.pdf.tables import group_lines
    inside = [w for w in words if _center_in(w, rect)]
    return " ".join(" ".join(w.text for w in ln) for ln in group_lines(inside))


def find_phrase(words, phrase: str) -> list[tuple[float, float, float, float]]:
    """Fundstellen einer Wortfolge auf derselben Zeile (Bounding-Boxen)."""
    toks = [_norm(t) for t in phrase.split() if _norm(t)]
    if not toks:
        return []
    out = []
    ws = sorted(words, key=lambda w: (round((w.y0 + w.y1) / 2), w.x0))
    for i, w in enumerate(ws):
        if not _norm(w.text).startswith(toks[0]):
            continue
        seq, j = [w], i + 1
        for t in toks[1:]:
            nxt = next((v for v in ws[j:j + 4] if abs((v.y0 + v.y1) / 2 - (w.y0 + w.y1) / 2) < max(w.y1 - w.y0, 1)
                        and v.x0 >= seq[-1].x0), None)
            if nxt is None or not _norm(nxt.text).startswith(t):
                seq = []
                break
            seq.append(nxt)
            j = ws.index(nxt) + 1
        if seq:
            out.append((min(v.x0 for v in seq), min(v.y0 for v in seq), max(v.x1 for v in seq), max(v.y1 for v in seq)))
    return out


def valid(key: str, value: str) -> bool:
    if not value:
        return False
    if key == "Datum":
        return bool(re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", value))
    if key == "Leistungsdatum":
        return bool(re.match(r"\d{4}\.\d{2}\.\d{2}", value))
    if key == "Betrag":
        return bool(re.fullmatch(r"-?\d+\.\d{2}", value))
    if key == "Nummer":
        return bool(re.search(r"\d", value)) and len(value) <= 40
    return True


def normalize(key: str, text: str) -> str:
    from app.session import normalize_value
    return normalize_value(key, text)


# ---------------------------------------------------------------- 1. gelernte Bereiche
def _anchor_for(lay: Layout, rect) -> tuple[str, tuple] | None:
    """Beschriftung zu einem Wert: Woerter links daneben auf gleicher Hoehe oder direkt darueber
    (das naehere gewinnt; darueber zaehlt dreifach, weil Zeilen enger stehen als Spalten)."""
    x0, y0, x1, y1 = rect
    h = max(y1 - y0, 4)
    cy = (y0 + y1) / 2
    cands = []
    left = [w for w in lay.words if w.x1 <= x0 + 1 and abs((w.y0 + w.y1) / 2 - cy) < h * 0.6
            and x0 - w.x1 < 260 and re.search(r"[^\W\d_]{2,}", w.text)]
    if left:
        left.sort(key=lambda w: -w.x1)
        seq = [left[0]]
        for w in left[1:4]:                         # zusammenhaengende Beschriftung (max. 4 Woerter)
            if seq[-1].x0 - w.x1 < 12:
                seq.append(w)
            else:
                break
        seq.sort(key=lambda w: w.x0)
        cands.append((x0 - seq[-1].x1, seq))
    above = [w for w in lay.words if w.y1 <= y0 + 1 and y0 - w.y1 < h * 2.5
             and min(w.x1, x1) - max(w.x0, x0) > 0 and re.search(r"[^\W\d_]{2,}", w.text)]
    if above:
        lowest = max(w.y1 for w in above)
        line = sorted([w for w in above if abs(w.y1 - lowest) < 3], key=lambda w: w.x0)
        cands.append((max(y0 - lowest, 0) * 3, line))
    if not cands:
        return None
    seq = min(cands, key=lambda c: c[0])[1]
    text = " ".join(w.text for w in seq).strip(" :")
    return text, (seq[0].x0, min(w.y0 for w in seq), seq[-1].x1, max(w.y1 for w in seq))


def zone_from_rect(lay: Layout, rect, page: int = 1) -> dict:
    """Bereich eines Wertes merken: relativ zur Seite und (falls vorhanden) zur Beschriftung daneben."""
    x0, y0, x1, y1 = rect
    zone = {"seite": page, "rel": [round(x0 / lay.width, 4), round(y0 / lay.height, 4),
                                   round(x1 / lay.width, 4), round(y1 / lay.height, 4)]}
    a = _anchor_for(lay, rect)
    if a and len(find_phrase(lay.words, a[0])) == 1:     # Anker muss eindeutig sein
        ax0, ay0, _, _ = a[1]
        zone["anker"] = a[0]
        zone["versatz"] = [round(x0 - ax0, 1), round(y0 - ay0, 1), round(x1 - ax0, 1), round(y1 - ay0, 1)]
    return zone


def locate_value(lay: Layout, key: str, value: str):
    """Wo steht dieser (korrigierte) Wert auf der Seite? Bounding-Box oder None."""
    from app.pdf.tables import group_lines
    if not value:
        return None
    for ln in group_lines(lay.words):
        for i in range(len(ln)):
            for j in range(i, min(i + 5, len(ln))):
                part = ln[i:j + 1]
                if normalize(key, " ".join(w.text for w in part)) == value:
                    return (part[0].x0, min(w.y0 for w in part), part[-1].x1, max(w.y1 for w in part))
    return None


def read_zone(lay: Layout, zone: dict, key: str) -> tuple[str, str]:
    """Wert aus einem gelernten Bereich lesen. (Wert, Beschreibung) oder ('', '')."""
    rects = []
    if zone.get("anker") and zone.get("versatz"):
        for ax0, ay0, _, _ in find_phrase(lay.words, zone["anker"]):
            dx0, dy0, dx1, dy1 = zone["versatz"]
            w = dx1 - dx0
            rects.append(((ax0 + dx0 - TOL, ay0 + dy0 - TOL, ax0 + dx1 + TOL + w * 0.3, ay0 + dy1 + TOL),
                          f"bei «{zone['anker']}»"))
    rx0, ry0, rx1, ry1 = zone.get("rel") or (0, 0, 0, 0)
    if rx1 > rx0:
        dx, dy = lay.width * 0.015, lay.height * 0.01
        rects.append(((rx0 * lay.width - dx, ry0 * lay.height - dy, rx1 * lay.width + dx * 3, ry1 * lay.height + dy),
                      "an gleicher Stelle der Seite"))
    for rect, how in rects:
        v = normalize(key, region_text(lay.words, rect))
        if valid(key, v):
            return v, how
    return "", ""


# ---------------------------------------------------------------- 2. Wert neben/unter Beschriftung
GEO_LABELS = {
    "Nummer": ["rechnungsnummer", "rechnungs-nr", "rechnung nr", "rechnungs nr", "re-nr", "belegnummer",
               "beleg-nr", "dokumentnummer", "invoice number", "invoice no", "facture no", "fakturanummer"],
    "Datum": ["rechnungsdatum", "belegdatum", "invoice date", "date de facture", "datum"],
    "Betrag": ["rechnungsbetrag", "gesamtbetrag", "zu bezahlen", "zahlbetrag", "total chf", "total eur",
               "totalbetrag", "endbetrag", "total"],
}


def value_near_label(lay: Layout, key: str) -> tuple[str, str]:
    """(Wert, Beschreibung) rechts neben oder direkt unter einer ueblichen Beschriftung."""
    from app.pdf.tables import group_lines
    for label in GEO_LABELS.get(key, []):
        for lx0, ly0, lx1, ly1 in find_phrase(lay.words, label):
            h = max(ly1 - ly0, 4)
            cy = (ly0 + ly1) / 2
            right = sorted([w for w in lay.words if w.x0 >= lx1 - 1 and w.x0 - lx1 < 420
                            and abs((w.y0 + w.y1) / 2 - cy) < h * 0.6], key=lambda w: w.x0)
            if right:
                cand = []
                for w in right[:5]:
                    cand.append(w)
                    v = normalize(key, " ".join(x.text for x in cand))
                    if valid(key, v):
                        return v, f"rechts neben «{label}»"
            below = [w for w in lay.words if w.y0 >= ly1 - 1 and w.y0 - ly1 < h * 2.2
                     and min(w.x1, lx1 + 40) - max(w.x0, lx0 - 10) > 0]
            if below:
                first = group_lines(below)[0]
                v = normalize(key, " ".join(w.text for w in first))
                if valid(key, v):
                    return v, f"unter «{label}»"
    return "", ""
