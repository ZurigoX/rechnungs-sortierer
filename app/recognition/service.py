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
    number: str = ""                  # KI-Vorschlag Dokumentnummer
    date: str = ""                    # KI-Vorschlag Datum (jjjj.mm.tt)
    amount: str = ""                  # KI-Vorschlag Betrag
    via_image: bool = False           # KI hat das Seitenbild gesehen (Bildmodell)
    service_date: str = ""            # KI: Leistungsdatum jjjj.mm.tt oder Zeitraum jjjj.mm.tt-jjjj.mm.tt
    currency: str = ""                # KI: Waehrung (CHF, EUR ...)
    extra: str = ""                   # KI: Zusatz (kurze Praezisierung, z. B. die Behandlung)
    recipient: str = ""               # KI: Empfaenger (einer aus dem Profil)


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


_SUBJ_SKIP = re.compile(
    r"^(objekt|besteller|ausgef[uü]hrt|liegenschaft|ref|referenz|kunden|datum|seite|zahlbar|ihr|ihre|unser|"
    r"herr|frau|pos|code|text|beschreibung|menge|bezeichnung|total|mwst|rechnung|mahnung|telefon|tel|e-?mail|"
    r"www|bezahlt|anlagenstandort|lieferadresse|auftrag)\b", re.I)
_SALUTATION = re.compile(r"^(sehr geehrte|guten tag|liebe[r]?\s|grüezi|bonjour|dear)", re.I)


def _subject_ok(line: str) -> str | None:
    from app.recognition.fields import dates_in_line
    piece = re.split(r"\s{2,}", line.strip())[0]
    piece = re.split(r",\s|\.\s|\.$", piece)[0].strip(" -:")
    words = piece.split()
    letters = len(re.findall(r"[^\W\d_]", piece))
    if not (2 <= len(words) <= 10) or letters < 8 or letters / max(len(piece), 1) < 0.7:
        return None
    if ":" in piece or _SUBJ_SKIP.match(piece) or dates_in_line(piece) or re.match(r"\d", piece) \
            or re.search(r"\b\d{4}\s+[A-ZÄÖÜ]", line) or re.search(r"(strasse|str\.|weg|gasse|platz)\s+\d", piece, re.I):
        return None
    return piece


def find_subject(first_page: str, doc_number: str = "") -> str | None:
    """Betreffzeile: Zeile vor der Anrede, oder die erste Textzeile nach der Rechnungsnummer.

    'Wäschetrockner repariert, Zürcherstrasse 54' -> 'Wäschetrockner repariert'
    """
    from app.recognition.supplier import letter_lines
    lines = letter_lines(first_page, 40)
    for i, l in enumerate(lines):
        if _SALUTATION.match(l):
            for prev in reversed(lines[max(0, i - 3):i]):
                if (s := _subject_ok(prev)):
                    return s
            break
    for i, l in enumerate(lines):
        if (doc_number and doc_number in l.replace(" ", "")) or re.match(r"(rechnung|offerte|mahnung)\b.*\d", l, re.I):
            for nxt in lines[i + 1:i + 9]:
                if (s := _subject_ok(nxt)):
                    return s
            break
    return None


def find_service(text: str, category: CategoryGuess | None, categories: dict,
                 year_hint: str | None = None, first_page: str | None = None,
                 doc_number: str = "") -> ServiceGuess | None:
    """year_hint: Jahr (Leistungszeitraum, sonst Belegdatum), falls im Text kein passendes Jahr steht.

    first_page: das Woerterbuch sucht zuerst nur auf Seite 1 (AGB/Beilagen nennen oft fremde Leistungen).
    """
    cats = ([category.name] + category.alternatives) if category else []
    d = None
    if first_page:
        d = _from_dictionary(first_page, cats, categories, year_hint)
    d = d or _from_dictionary(text, cats, categories, year_hint)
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
    subj = find_subject(first_page or text, doc_number)
    if subj:
        return ServiceGuess(subj, 0.55, "Betreff", alternatives=pos_texts[:2])
    if pos_texts:
        conf = 0.5 if len(pos_texts) == 1 else 0.4
        return ServiceGuess(pos_texts[0], conf, "teuerste Position", alternatives=pos_texts[1:3])
    return None
