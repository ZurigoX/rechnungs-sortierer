"""Regelbasierte Felderkennung (Startpunkt, wird durch Lernregeln ergaenzt).

Erwartet Text mit einer optischen Zeile pro Textzeile (siehe reader.page_text_by_lines).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


@dataclass
class Found:
    value: str
    confidence: float
    hint: str = ""     # Stichwort, bei dem der Wert gefunden wurde
    display: str = ""  # Anzeigeform (bei Datum: jjjj.mm.tt), leer = value verwenden


# ---------- Datum ----------
# Intern wird ISO (2026-12-01) gespeichert, angezeigt und in Dateinamen verwendet
# wird jjjj.mm.tt (2026.12.01).
_DATE_NUM_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_DMY_WORD_RE = re.compile(r"\b(\d{1,2})\.?[ \t]*([^\W\d_]{3,10})\.?,?[ \t]*(\d{4})\b")
_DATE_MDY_WORD_RE = re.compile(r"\b([^\W\d_]{3,10})\.?[ \t]+(\d{1,2})(?:st|nd|rd|th)?,?[ \t]+(\d{4})\b")

_MONTH_NAMES = {
    1: "januar jänner jaenner jan january janvier gennaio gen",
    2: "februar feb february février fevrier fév fev febbraio",
    3: "märz maerz mär mrz mar march mars marzo",
    4: "april apr avril aprile",
    5: "mai may maggio mag",
    6: "juni jun june juin giugno giu",
    7: "juli jul july juillet luglio lug",
    8: "august aug août aout agosto ago",
    9: "september sep sept septembre settembre set",
    10: "oktober okt oct october octobre ottobre ott",
    11: "november nov novembre",
    12: "dezember dez dec december décembre decembre dicembre dic",
}
_MONTHS = {name: num for num, names in _MONTH_NAMES.items() for name in names.split()}

_DATE_STRONG = re.compile(r"(rechnungsdatum|belegdatum|invoice date|datum der rechnung|ausgestellt am)", re.I)
_DATE_WEAK = re.compile(r"(datum|date)", re.I)
# Zeilen, deren Datum NICHT das Belegdatum ist
_DATE_EXCLUDE = re.compile(
    r"(periode|zeitraum|period|leistungs|f[aä]llig|due|zahlbar|verfall|bis zum|g[uü]ltig|"
    r"geburt|\bvon\b.*\bbis\b|\d{4}\s*[-\u2013]\s*\d{1,2}\.\d{1,2}\.)", re.I)


def _make_iso(y: int, mo: int, d: int) -> str | None:
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def dates_in_line(line: str) -> list[tuple[int, str, bool]]:
    """Alle Daten einer Zeile als (Position, ISO, ausgeschrieben), nach Position sortiert."""
    found: list[tuple[int, str, bool]] = []
    for m in _DATE_NUM_RE.finditer(line):
        if m.group(4):
            iso = _make_iso(int(m.group(4)), int(m.group(5)), int(m.group(6)))
        else:
            y = int(m.group(3))
            iso = _make_iso(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1)))
        if iso:
            found.append((m.start(), iso, False))
    for m in _DATE_DMY_WORD_RE.finditer(line):
        mo = _MONTHS.get(m.group(2).lower())
        if mo and (iso := _make_iso(int(m.group(3)), mo, int(m.group(1)))):
            found.append((m.start(), iso, True))
    for m in _DATE_MDY_WORD_RE.finditer(line):
        mo = _MONTHS.get(m.group(1).lower())
        if mo and (iso := _make_iso(int(m.group(3)), mo, int(m.group(2)))):
            found.append((m.start(), iso, True))
    return sorted(found)


def format_date(iso: str) -> str:
    """ISO 2026-12-01 -> Anzeigeformat jjjj.mm.tt (2026.12.01)."""
    return iso.replace("-", ".")


def find_date(text: str) -> Found | None:
    best: Found | None = None
    for line in text.splitlines():
        dates = dates_in_line(line)
        if not dates:
            continue
        strong, weak = _DATE_STRONG.search(line), _DATE_WEAK.search(line)
        written = dates[0][2]
        if _DATE_EXCLUDE.search(line) and not strong:
            conf, hint = 0.15, "Zeitraum/Faelligkeit"
        elif strong:
            conf, hint = 0.9, strong.group(1)
        elif weak:
            conf, hint = 0.6, weak.group(1)
        elif written:
            # ausgeschriebenes Datum ('4. Dezember 2026') ist meist das Dokumentdatum
            conf, hint = 0.5, "ausgeschriebenes Datum"
        else:
            conf, hint = 0.3, ""
        if best is None or conf > best.confidence:   # bei Gleichstand: erstes
            best = Found(dates[0][1], conf, hint, format_date(dates[0][1]))
    return best


# ---------- Betrag ----------
_AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.'\u2019 ]\d{3})*[.,]\d{2}|\d+[.,]\d{2})(?![\d])")
_AMOUNT_STRONG = re.compile(
    r"(rechnungstotal|rechnungsbetrag|gesamtbetrag|gesamttotal|endbetrag|zahlbetrag|zu zahlen|"
    r"invoice total|total amount|amount due|total inkl|total brutto|betrag inkl|brutto)", re.I)
_AMOUNT_WEAK = re.compile(r"(total|summe|betrag)", re.I)
# Netto-/Steuerzeilen sind nicht der Zahlbetrag (ausser 'inkl'/'brutto' steht dabei)
_AMOUNT_EXCLUDE = re.compile(
    r"(netto|exkl|excl|ohne\s*mw|mwst|mehrwertsteuer|\bust\b|\bvat\b|steuer|tax|zwischensumme|"
    r"subtotal|zwischentotal)", re.I)
_AMOUNT_KEEP = re.compile(r"(inkl|incl|brutto)", re.I)


def parse_amount(s: str) -> Decimal | None:
    s = s.replace("'", "").replace("\u2019", "").replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def find_amount(text: str) -> Found | None:
    # (Prioritaet, Betrag, Stichwort): hoechste Prioritaet, darin groesster Betrag
    best: tuple[int, Decimal, str] | None = None
    for line in text.splitlines():
        strong, weak = _AMOUNT_STRONG.search(line), _AMOUNT_WEAK.search(line)
        kw = strong or weak
        if not kw:
            continue
        if _AMOUNT_EXCLUDE.search(line) and not _AMOUNT_KEEP.search(line):
            continue
        prio = 2 if strong else 1
        for m in _AMOUNT_RE.finditer(line[kw.end():]):
            val = parse_amount(m.group(1))
            if val is None:
                continue
            if best is None or (prio, val) > (best[0], best[1]):
                best = (prio, val, kw.group(1))
    if best:
        return Found(f"{best[1]:.2f}", 0.85 if best[0] == 2 else 0.55, best[2])
    return None


# ---------- Waehrung ----------
_CURRENCIES = {"CHF": r"\bCHF\b|\bFr\.", "EUR": r"\bEUR\b|\u20ac", "USD": r"\bUSD\b|\$", "GBP": r"\bGBP\b|\u00a3"}


def find_currency(text: str) -> Found | None:
    counts = {c: len(re.findall(rx, text)) for c, rx in _CURRENCIES.items()}
    code, n = max(counts.items(), key=lambda kv: kv[1])
    return Found(code, min(0.5 + 0.1 * n, 0.9), "Haeufigkeit") if n else None


# ---------- Rechnungsnummer ----------
# Label und Wert muessen in derselben Zeile stehen; der Wert braucht mindestens eine Ziffer.
_INVNO_RE = re.compile(
    r"(?:rechnungs?[ \t]*-?[ \t]*(?:nummer|nr\.?)|invoice[ \t]*(?:no\.?|number|#)|"
    r"beleg[ \t]*-?[ \t]*(?:nummer|nr\.?))"
    r"[ \t]*[:#]?[ \t]*((?=[A-Za-z0-9\-/_.]*\d)[A-Za-z0-9][A-Za-z0-9\-/_.]{2,})", re.I)


def find_invoice_number(text: str) -> Found | None:
    m = _INVNO_RE.search(text)
    if m:
        return Found(m.group(1).rstrip(".,"), 0.8, "Rechnungsnummer")
    return None


# ---------- sonstiges ----------
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b")


def find_ibans(text: str) -> list[str]:
    return sorted({m.group(0).replace(" ", "") for m in _IBAN_RE.finditer(text)})


def extract_all(text: str, date_text: str | None = None) -> dict[str, Found]:
    """date_text: Text ohne Zahlschein-Seiten (dort stehen Faelligkeitsdaten)."""
    out: dict[str, Found] = {}
    for key, fn in (("Datum", find_date), ("Rechnungsnummer", find_invoice_number),
                    ("Betrag", find_amount), ("Waehrung", find_currency)):
        f = fn(date_text if key == "Datum" and date_text is not None else text)
        if f:
            out[key] = f
    return out
