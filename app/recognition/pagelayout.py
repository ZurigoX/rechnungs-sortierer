"""Seitenaufbau verstehen: Zeilen mit Schriftgroesse und Lage.

Aus den Woertern mit Lage (Text-PDF oder Texterkennung) werden Zeilen gebildet. Die Hoehe der Woerter
entspricht ungefaehr der Schriftgroesse; verglichen wird mit dem Fliesstext (haeufigste Zeilenhoehe).

1. describe(): kompakte Beschreibung fuer die KI, z. B.
       oben links  | GROSS x2.4 | UBS
       oben mitte  | gross x1.6 | Zahnreinigung und Kontrolle
       mitte links |            | Sehr geehrter Herr Muster
   So sieht die KI auch ohne Bild, was Ueberschrift, Briefkopf und Fliesstext ist.
2. find_headline(): die groesste Schrift, die kein Logo/Firmenname, keine Adresse, kein Datum, kein Betrag
   und nicht nur ein Dokumenttyp ('Rechnung') ist - bei vielen Rechnungen ist das die Leistung.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

BIG = 1.6          # 'GROSS'
LARGE = 1.25       # 'gross'
MAX_LINES = 70
MAX_CHARS = 2500


@dataclass
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float           # mittlere Worthoehe in Punkten

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


def lines_from_words(words) -> list[Line]:
    """Woerter zu Zeilen: gleiche Hoehe auf der Seite, aehnliche Groesse, keine grosse Luecke."""
    ws = sorted((w for w in words if str(w.text).strip()), key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    rows: list[list] = []
    for w in ws:
        h = max(w.y1 - w.y0, 0.1)
        yc = (w.y0 + w.y1) / 2
        for row in reversed(rows[-6:]):
            last = row[-1]
            lh = max(last.y1 - last.y0, 0.1)
            if (abs((last.y0 + last.y1) / 2 - yc) <= 0.45 * min(h, lh) and 0.6 <= h / lh <= 1.6
                    and -2 <= w.x0 - last.x1 <= 3.5 * max(h, lh)):
                row.append(w)
                break
        else:
            rows.append([w])
    out = []
    for row in rows:
        row.sort(key=lambda w: w.x0)
        out.append(Line(min(w.x0 for w in row), min(w.y0 for w in row), max(w.x1 for w in row),
                        max(w.y1 for w in row), " ".join(str(w.text) for w in row),
                        median(w.y1 - w.y0 for w in row)))
    out.sort(key=lambda l: (round(l.yc / 4), l.x0))
    return out


def body_size(lines: list[Line]) -> float:
    """Schriftgroesse des Fliesstexts: die Groesse mit den meisten Zeichen."""
    weight: dict[float, int] = {}
    for l in lines:
        k = round(l.size * 2) / 2
        weight[k] = weight.get(k, 0) + len(l.text)
    return max(weight, key=weight.get) if weight else 10.0


def _zone(l: Line, width: float, height: float) -> str:
    v = "oben" if l.yc < height * 0.25 else ("unten" if l.yc > height * 0.75 else "mitte")
    xc = (l.x0 + l.x1) / 2
    h = "links" if xc < width * 0.38 else ("rechts" if xc > width * 0.62 else "mitte")
    return f"{v} {h}"


def _mark(rel: float) -> str:
    if rel >= BIG:
        return f"GROSS x{rel:.1f}"
    if rel >= LARGE:
        return f"gross x{rel:.1f}"
    return ""


def describe(lay, max_lines: int = MAX_LINES, max_chars: int = MAX_CHARS) -> str:
    """Seitenaufbau als Text fuer die KI (leer, wenn keine Woerter)."""
    if not lay or not getattr(lay, "words", None):
        return ""
    lines = lines_from_words(lay.words)
    if not lines:
        return ""
    body = body_size(lines)
    out, n = [], 0
    for l in lines[:max_lines]:
        s = f"{_zone(l, lay.width, lay.height):<13}| {_mark(l.size / body):<10} | {l.text[:90]}"
        if n + len(s) > max_chars:
            out.append("...")
            break
        out.append(s)
        n += len(s) + 1
    return "\n".join(out)


# ---------------------------------------------------------------- groesste Ueberschrift
_DOCWORDS = re.compile(
    r"^(rechnung|faktura|invoice|facture|fattura|mahnung|zahlungserinnerung|gutschrift|quittung|beleg|"
    r"offerte|angebot|kostenvoranschlag|auftragsbest[äa]tigung|lieferschein|kontoauszug|abrechnung|"
    r"verf[üu]gung|police|honorarnote|honorar|bestätigung|bestaetigung|schlussrechnung|teilrechnung|akontorechnung|"
    r"vorausrechnung|monatsrechnung|jahresrechnung|kopie|duplikat|original|seite|page)\b[\s:.\-–]*", re.I)
_NUMBER = re.compile(r"^((nr|no|n°|nummer)\.?\s*[\w./-]*\d[\w./-]*|[\w./-]*\d{3,}[\w./-]*)\s*[-–:|]?\s*", re.I)
_SKIP = re.compile(
    r"(strasse|str\.|weg\b|gasse|platz\b|postfach|telefon|tel\.|fax|e-?mail|www\.|https?:|@|iban|mwst|"
    r"uid|che-\d|sehr geehrte|guten tag|grüezi|total|betrag|chf|eur|fr\.|herr\b|frau\b|familie\b|"
    r"datum|nummer|nr\.|kunde|referenz|seite|zahlbar|f[äa]llig|konto|vertrag|ansprechpartner|"
    r"protokoll|danken|bitten|freundlich|bestellt|geliefert|einzelgewicht)", re.I)
LETTERHEAD = 0.14     # oberster Seitenteil: Briefkopf mit Logo/Firmenname
_LEGAL = re.compile(r"\b(ag|gmbh|sa|sàrl|sarl|ltd|inc|kg|gbr|genossenschaft|stiftung|verein)\b\.?", re.I)


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9äöü]", "", t.lower())


def _is_name(text: str, names: list[str]) -> bool:
    """Firmen-/Personenname: ganzer Name enthalten oder ein markantes Wort (ab 4 Zeichen) gemeinsam."""
    n = _norm(_LEGAL.sub("", text))
    if not n:
        return True
    toks = {_norm(t) for t in re.split(r"[\s/&+,.-]+", text) if len(_norm(t)) >= 4}
    for name in names:
        m = _norm(_LEGAL.sub("", name))
        if m and len(m) >= 3 and (m in n or (len(n) >= 3 and n in m)):
            return True
        if toks & {_norm(t) for t in re.split(r"[\s/&+,.-]+", name) if len(_norm(t)) >= 4}:
            return True
    return False


def clean_headline(text: str) -> str:
    """'Rechnung Nr. 123 - Zahnreinigung' -> 'Zahnreinigung'; nur Dokumenttyp -> ''."""
    t = text.strip(" -–:|")
    for _ in range(3):
        t2 = _NUMBER.sub("", _DOCWORDS.sub("", t).strip(" -–:|")).strip(" -–:|")
        if t2 == t:
            break
        t = t2
    return t


def find_headline(lay, names: list[str] | None = None, min_rel: float = LARGE) -> tuple[str, float] | None:
    """Groesste Schrift auf der Seite, die eine Leistung sein kann: (Text, Groesse relativ zum Fliesstext).

    names: Namen, die nicht in Frage kommen (Lieferant, bekannte Firmen, eigene Namen).
    """
    from app.recognition.fields import dates_in_line
    if not lay or not getattr(lay, "words", None):
        return None
    lines = lines_from_words(lay.words)
    if len(lines) < 3:
        return None
    body = body_size(lines)
    names = [n for n in (names or []) if n]
    best = None
    for l in lines:
        rel = l.size / body
        if rel < min_rel or l.yc > lay.height * 0.7 or l.yc < lay.height * LETTERHEAD:
            continue                                       # Ueberschrift: grosse Schrift, unter dem Briefkopf
        t = clean_headline(l.text)
        letters = len(re.findall(r"[^\W\d_]", t))
        words = t.split()
        logo_like = len(words) == 1 and t.isupper()        # ein Wort in Grossbuchstaben: meist ein Logo
        if (logo_like or letters < 4 or not 1 <= len(words) <= 8 or letters / max(len(t), 1) < 0.6
                or _SKIP.search(t) or dates_in_line(t) or re.search(r"\b\d{4}\s+[A-ZÄÖÜ]", t)
                or _is_name(t, names)):
            continue
        key = (round(rel, 1), -l.y0)                       # groesste zuerst, bei Gleichstand die obere
        if best is None or key > best[0]:
            best = (key, t, rel)
    return (best[1], round(best[2], 2)) if best else None
