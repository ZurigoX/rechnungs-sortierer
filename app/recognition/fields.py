"""Einfache regelbasierte Felderkennung (Startpunkt, wird durch Lernregeln ergaenzt)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


@dataclass
class Found:
    value: str
    confidence: float
    hint: str = ""     # z.B. das Stichwort, bei dem der Wert gefunden wurde


# ---------- Datum ----------
_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_KEYWORDS = re.compile(
    r"(rechnungsdatum|belegdatum|datum|invoice date|date|ausgestellt am)", re.I)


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
    candidates: list[Found] = []
    for line in text.splitlines():
        kw = _DATE_KEYWORDS.search(line)
        for m in _DATE_RE.finditer(line):
            iso = _to_iso(m)
            if iso:
                candidates.append(Found(iso, 0.8 if kw else 0.4, kw.group(1) if kw else ""))
    if not candidates:
        return None
    candidates.sort(key=lambda c: -c.confidence)   # stabil: frueheste bei Gleichstand
    return candidates[0]


# ---------- Betrag ----------
_AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.'\u2019 ]\d{3})*[.,]\d{2}|\d+[.,]\d{2})(?![\d])")
_AMOUNT_KEYWORDS = re.compile(
    r"(gesamtbetrag|rechnungsbetrag|endbetrag|zu zahlen|zahlbetrag|total|summe|"
    r"amount due|brutto)", re.I)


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
    best: tuple[Decimal, str] | None = None
    for line in text.splitlines():
        kw = _AMOUNT_KEYWORDS.search(line)
        if not kw:
            continue
        for m in _AMOUNT_RE.finditer(line[kw.end():]):
            val = parse_amount(m.group(1))
            if val is not None and (best is None or val > best[0]):
                best = (val, kw.group(1))
    if best:
        return Found(f"{best[0]:.2f}", 0.7, best[1])
    return None


# ---------- Rechnungsnummer ----------
_INVNO_RE = re.compile(
    r"(?:rechnungs?\s*-?\s*(?:nummer|nr\.?)|invoice\s*(?:no\.?|number|#)|beleg\s*-?\s*(?:nummer|nr\.?))"
    r"\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/_.]{2,})", re.I)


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
                    ("Betrag", find_amount)):
        f = fn(text)
        if f:
            out[key] = f
    return out
