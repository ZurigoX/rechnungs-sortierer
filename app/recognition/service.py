"""Genauere Leistung eines Dokuments vorschlagen, z. B. 'Halbtax-Abo', 'Dentalhygiene + Kontrolle'.

Reihenfolge:
  1. Leistungs-Woerterbuch der erkannten Kategorie (kategorien.json, Schluessel 'leistungen')
  2. Rechnungspositionen: Text der teuersten Position
  3. optional KI (Ollama), siehe app/llm/ollama.py - wird von aussen aufgerufen
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.recognition.category import CategoryGuess, _against, _found, _pattern
from app.recognition.fields import _AMOUNT_RE, parse_amount

MAX_SERVICES = 3


@dataclass
class Position:
    text: str
    amount: Decimal


@dataclass
class ServiceGuess:
    name: str
    confidence: float
    source: str
    alternatives: list[str] = field(default_factory=list)
    category: str | None = None       # nur gesetzt, wenn die Quelle eine Kategorie vorschlaegt (KI)
    doctype: str | None = None        # KI-Vorschlag Dokumenttyp
    supplier: str | None = None       # KI-Vorschlag Ersteller


# Zeilen, die keine Leistungsposition sind
_NOT_POSITION = re.compile(
    r"(total|summe|betrag|zwischen|subtotal|mwst|mehrwertsteuer|\bust\b|\bvat\b|steuer\s*\d|netto|brutto|"
    r"rundung|rabatt|skonto|saldo|zahlung|bezahlt|gutschrift|übertrag|uebertrag|vortrag|guthaben|"
    r"offen|fällig|faellig|mahn|iban|konto|referenz|währung|waehrung|seite|page|exkl|inkl|"
    r"rechnungs|kunden|datum)", re.I)
_LEAD_JUNK = re.compile(
    r"^(?:(?:pos\.?|position|nr\.?)\s*)?(?:\d{1,4}[.)]?\s+)?"           # Positionsnummer
    r"(?:\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\s*(?:[-–]\s*\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2}))?\s+)?"   # Datum
    r"(?:[A-Z0-9]{0,3}\d[\w./-]*\s+)?",                                 # Tarif-/Artikelcode
    re.I)
_TAIL_JUNK = re.compile(r"(?:\s+(?:\d+(?:[.,]\d+)?\s*(?:x|stk\.?|stück|std\.?|h|min|kwh|l|m3|%)?|chf|eur|fr\.))+$",
                        re.I)


_DATE_MASK = re.compile(r"\b\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\b(?:\s*[-–]\s*\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\b)?")


def find_positions(text: str) -> list[Position]:
    """Zeilen mit Beschreibung und Betrag am Zeilenende (Rechnungspositionen)."""
    out: list[Position] = []
    for line in text.splitlines():
        line = line.strip()
        # Daten ausblenden, sonst wird '13.11.2026' als Betrag 13.11 gelesen
        masked = _DATE_MASK.sub(lambda m: " " * len(m.group(0)), line)
        amounts = list(_AMOUNT_RE.finditer(masked))
        if not amounts or _NOT_POSITION.search(line):
            continue
        last = amounts[-1]
        if line[last.end():].strip(" -CHFEUR.") != "":
            continue                                   # Betrag muss am Zeilenende stehen
        desc = masked[:amounts[0].start()]
        if len(re.findall(r"[^\W\d_]", desc)) < 4 and len(amounts) > 1:
            desc = masked[:last.start()]      # Menge/Einzelpreis vor der Beschreibung
            desc = _AMOUNT_RE.sub(" ", desc)
            desc = re.sub(r"(?i)(?<![^\W_])(?:\d+\s*)?(?:x|stk\.?|stück)(?![^\W_])", " ", desc)
        desc = _LEAD_JUNK.sub("", re.sub(r"\s{2,}", "  ", desc).strip())
        desc = _TAIL_JUNK.sub("", desc).strip(" :-–|")
        desc = re.sub(r"\s{2,}", " ", desc)
        if len(re.findall(r"[^\W\d_]", desc)) < 4 or len(desc) > 80:
            continue
        val = parse_amount(last.group(1))
        if val is not None and val > 0:
            out.append(Position(desc, val))
    return out


_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20\d\d)(?!\d)")
_YEAR_LABEL = re.compile(r"(steuerperiode|steuerjahr|abrechnungsjahr|abrechnungsperiode|beitragsjahr|"
                         r"periode|jahr)", re.I)
_DATE_LIKE = re.compile(r"\d{1,2}\.\d{1,2}\.(?:19|20)\d\d")


def _year_for(keywords: list[str], text: str, year_hint: str | None) -> str | None:
    """Jahr fuer {Jahr}: Zeile mit dem Stichwort -> Zeile mit 'Steuerperiode' o. ae. -> Belegdatum."""
    lines = text.splitlines()
    for kw in [k for k in keywords if not k.strip().startswith("!")]:
        pat = _pattern(kw.strip())
        for line in lines:
            if pat.search(line):
                m = _YEAR_RE.search(_DATE_LIKE.sub(" ", line))   # Jahr, nicht aus einem Datum
                if m:
                    return m.group(1)
    for line in lines:
        if _YEAR_LABEL.search(line):
            m = _YEAR_RE.search(line)
            if m:
                return m.group(1)
    return year_hint


def _from_dictionary(text: str, cats: list[str], categories: dict,
                     year_hint: str | None = None) -> tuple[list[str], str] | None:
    for cat in cats:
        services = categories.get(cat, {}).get("leistungen") or {}
        hits = []
        for name, kws in services.items():
            if not _found(kws, text) or _against(kws, text):
                continue          # kein Stichwort, oder ein Gegenwort ('!definitive') spricht dagegen
            if "{Jahr}" in name:
                year = _year_for(kws, text, year_hint)
                name = name.replace("{Jahr}", year) if year else name.replace(" {Jahr}", "").replace("{Jahr}", "")
            hits.append(name)
        if hits:
            return hits, cat
    return None


def find_service(text: str, category: CategoryGuess | None, categories: dict,
                 year_hint: str | None = None) -> ServiceGuess | None:
    """year_hint: Jahr des Belegdatums, falls im Text kein passendes Jahr steht."""
    cats = ([category.name] + category.alternatives) if category else []
    d = _from_dictionary(text, cats, categories, year_hint)
    positions = find_positions(text)
    pos_texts = []
    for p in sorted(positions, key=lambda p: -p.amount):
        if p.text not in pos_texts:
            pos_texts.append(p.text)
    if d:
        hits, cat = d
        conf = 0.85 if cat == cats[0] else 0.6
        return ServiceGuess(" + ".join(hits[:MAX_SERVICES]), conf, f"Woerterbuch ({cat})",
                            alternatives=pos_texts[:2])
    if pos_texts:
        conf = 0.5 if len(pos_texts) == 1 else 0.4
        return ServiceGuess(pos_texts[0], conf, "teuerste Position", alternatives=pos_texts[1:3])
    return None
