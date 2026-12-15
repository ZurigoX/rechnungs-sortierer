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


# ---------- Datum ----------
_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_STRONG = re.compile(r"(rechnungsdatum|belegdatum|invoice date|datum der rechnung|ausgestellt am)", re.I)
_DATE_WEAK = re.compile(r"(datum|date)", re.I)
# Zeilen, deren Datum NICHT das Belegdatum ist
_DATE_EXCLUDE = re.compile(
    r"(periode|zeitraum|period|leistungs|f[aä]llig|due|zahlbar|verfall|bis zum|g[uü]ltig|"
    r"geburt|\bvon\b.*\bbis\b|\d{4}\s*[-\u2013]\s*\d{1,2}\.\d{1,2}\.)", re.I)


def _to_iso(m: re.Match) -> str | None:
    try:
        if m.group(4):
            y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
        else:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if y < 100:
                y += 2000
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def find_date(text: str) -> Found | None:
    best: Found | None = None
    for line in text.splitlines():
        dates = [iso for m in _DATE_RE.finditer(line) if (iso := _to_iso(m))]
        if not dates:
            continue
        strong, weak = _DATE_STRONG.search(line), _DATE_WEAK.search(line)
        if _DATE_EXCLUDE.search(line) and not strong:
            conf, hint = 0.15, "Zeitraum/Faelligkeit"
        elif strong:
            conf, hint = 0.9, strong.group(1)
        elif weak:
            conf, hint = 0.6, weak.group(1)
        else:
            conf, hint = 0.3, ""
        if best is None or conf > best.confidence:   # bei Gleichstand: erstes
            best = Found(dates[0], conf, hint)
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


def extract_all(text: str) -> dict[str, Found]:
    out: dict[str, Found] = {}
    for key, fn in (("Datum", find_date), ("Rechnungsnummer", find_invoice_number),
                    ("Betrag", find_amount), ("Waehrung", find_currency)):
        f = fn(text)
        if f:
            out[key] = f
    return out
