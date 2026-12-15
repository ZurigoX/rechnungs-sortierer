"""Regelbasierte Felderkennung (Startpunkt, wird durch Lernregeln ergaenzt).

Erwartet Text mit einer optischen Zeile pro Textzeile (siehe reader.page_text_by_lines).
"""
from __future__ import annotations

import calendar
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
    r"(periode|zeitraum|period|leistungs|behandlung|liefer(?:datum|termin|ung)|delivery|"
    r"termin|konsultation|sitzung|untersuchung|besuchsdatum|"
    r"date of service|service period|prestation|prestazione|f[aä]llig|due|zahlbar|verfall|bis zum|g[uü]ltig|"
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
    """ISO 2026-12-01 -> jjjj.mm.tt (2026.12.01); Zeitraum 'a/b' -> 'jjjj.mm.tt-jjjj.mm.tt'."""
    if "/" in iso:
        a, b = iso.split("/", 1)
        return f"{format_date(a)}-{format_date(b)}"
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


# ---------- Leistungsdatum / Leistungszeitraum ----------
# Wert: ISO-Datum oder ISO-Zeitraum 'von/bis'. Anzeige: jjjj.mm.tt bzw. jjjj.mm.tt-jjjj.mm.tt
_SVC_STRONG = re.compile(
    r"(leistungsdatum|leistungszeitraum|leistungsperiode|leistungsmonat|behandlungsdatum|"
    r"behandlungszeitraum|behandlung vom|behandlungstag|lieferdatum|liefertermin|datum der leistung|"
    r"leistung vom|termindatum|termin vom|konsultationsdatum|konsultation vom|sitzungsdatum|"
    r"sitzung vom|untersuchungsdatum|untersuchung vom|besuchsdatum|"
    r"lieferung vom|date of service|delivery date|service period|date de (?:la )?prestation|"
    r"p[eé]riode de prestation|data (?:della )?prestazione)", re.I)
_SVC_GENERIC = re.compile(
    r"(rechnungsperiode|rechnungszeitraum|abrechnungsperiode|abrechnungszeitraum|abrechnungsmonat|"
    r"verbrauchszeitraum|billing period|periode|zeitraum|p[eé]riode|periodo)", re.I)
_SVC_NOT = re.compile(r"(f[aä]llig|due|zahlbar)", re.I)
# kuenftige Termine sind keine erbrachte Leistung
_SVC_FUTURE = re.compile(r"(n[aä]chste[rn]?\s+termin|folgetermin|termin\s*vereinbar|next appointment)", re.I)
_RANGE_NUM_PARTIAL = re.compile(r"\b(\d{1,2})\.\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_RANGE_WORD_PARTIAL = re.compile(
    r"\b(\d{1,2})\.?[ \t]*(?:[-–—]|bis|au|al|to)[ \t]*(\d{1,2})\.?[ \t]*"
    r"([^\W\d_]{3,10})\.?,?[ \t]*(\d{4})\b")
_MONTH_YEAR_RE = re.compile(r"\b([^\W\d_]{3,10})\.?[ \t]+(\d{4})\b")
_TABLE_ROW_RE = re.compile(r"^\s*(\d{1,2}\.\d{1,2}\.\d{2,4})[ \t]+\S")
# Tabellenspalte 'Zeitraum' mit Werten 'TT.MM.JJ-TT.MM.JJ' (Werte stehen unter der Ueberschrift)
_RANGE_FULL_RE = re.compile(
    r"(?<![\d.])(\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2}))\s*[-–—]\s*(\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2}))(?![\d])")
_COLUMN_HEADER_RE = re.compile(
    r"(?:^|\s)(zeitraum|periode|leistungszeitraum|abrechnungszeitraum|dauer|period|p[eé]riode|periodo)"
    r"(?:\s|$)", re.I)
_TABLE_ROW_NOT = re.compile(r"(f[aä]llig|due|zahlbar|verfall|g[uü]ltig|bis zum)", re.I)


def _range_from_line(line: str) -> tuple[str, str | None] | None:
    m = _RANGE_NUM_PARTIAL.search(line)
    if m:
        d1, d2, mo, y = (int(x) for x in m.groups())
        a, b = _make_iso(y, mo, d1), _make_iso(y, mo, d2)
        if a and b:
            return a, b
    m = _RANGE_WORD_PARTIAL.search(line)
    if m and (mo := _MONTHS.get(m.group(3).lower())):
        a = _make_iso(int(m.group(4)), mo, int(m.group(1)))
        b = _make_iso(int(m.group(4)), mo, int(m.group(2)))
        if a and b:
            return a, b
    dates = dates_in_line(line)
    if dates:
        a, b = dates[0][1], dates[-1][1]
        a, b = min(a, b), max(a, b)
        return (a, b) if a != b else (a, None)
    for m in _MONTH_YEAR_RE.finditer(line):        # nur 'Dezember 2026' -> ganzer Monat
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            y = int(m.group(2))
            return (_make_iso(y, mo, 1), _make_iso(y, mo, calendar.monthrange(y, mo)[1]))
    return None


def _service_found(a: str, b: str | None, conf: float, hint: str) -> Found:
    value = f"{a}/{b}" if b else a
    return Found(value, conf, hint, format_date(value))


def find_service_date(text: str) -> Found | None:
    best: Found | None = None
    strong_rngs: list[tuple[str, str | None]] = []
    strong_hint = ""
    for line in text.splitlines():
        if _SVC_FUTURE.search(line):
            continue
        strong, generic = _SVC_STRONG.search(line), _SVC_GENERIC.search(line)
        if not (strong or generic) or (not strong and _SVC_NOT.search(line)):
            continue
        rng = _range_from_line(line)
        if not rng:
            continue
        if strong:
            strong_rngs.append(rng)
            strong_hint = strong_hint or strong.group(1)
            continue
        if best is None:
            best = _service_found(rng[0], rng[1], 0.7, generic.group(1))
    if strong_rngs:
        # mehrere Termine/Leistungsdaten -> Zeitraum vom ersten bis zum letzten
        dates = [d for r in strong_rngs for d in r if d]
        a, b = min(dates), max(dates)
        return _service_found(a, b if b != a else None, 0.9, strong_hint)
    if best:
        return best
    # Fallback: Tabellenzeilen, die mit einem Datum beginnen (z.B. Leistungsuebersicht)
    iso = []
    for line in text.splitlines():
        m = _TABLE_ROW_RE.match(line)
        if m and not _DATE_STRONG.search(line) and not _TABLE_ROW_NOT.search(line):
            d = dates_in_line(m.group(1))
            if d:
                iso.append(d[0][1])
    if iso:
        a, b = min(iso), max(iso)
        return _service_found(a, b if b != a else None, 0.3, "Tabellenzeilen")
    return _service_from_range_column(text)


_RANGE_LINE_NOT = re.compile(
    r"(laufzeit|vertrag|k[uü]ndig|mindest|frist|aktion|f[aä]llig|zahlbar|g[uü]ltig|bis zum|verfall)", re.I)
_AMOUNT_AT_END = re.compile(r"\d[.,]\d{2}\s*(?:chf|eur|fr\.)?\s*$", re.I)


def _service_from_range_column(text: str) -> Found | None:
    """Letzter Rueckfall: Datumsbereiche 'TT.MM.JJ - TT.MM.JJ' in Tabellen.

    a) unter einer Spaltenueberschrift 'Zeitraum'/'Periode'/... (alle Zeilen darunter)
    b) ohne Ueberschrift: auf Positionszeilen (Betrag am Zeilenende), z. B.
       'Up Internet L  01.12.26 - 31.12.26  49.00'; Bereiche ueber 400 Tage zaehlen nicht
       (eher Vertragslaufzeit)
    -> erstes bis letztes Datum
    """
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if _COLUMN_HEADER_RE.search(l)), None)
    dates: list[str] = []
    for i, line in enumerate(lines):
        if _TABLE_ROW_NOT.search(line) or _SVC_FUTURE.search(line):
            continue
        below_header = start is not None and i >= start
        if not below_header and (not _AMOUNT_AT_END.search(line) or _RANGE_LINE_NOT.search(line)):
            continue
        for m in _RANGE_FULL_RE.finditer(line):
            a, b = dates_in_line(m.group(1)), dates_in_line(m.group(2))
            if not (a and b and a[0][1] <= b[0][1]):
                continue
            span = (date.fromisoformat(b[0][1]) - date.fromisoformat(a[0][1])).days
            if below_header or span <= 400:
                dates += [a[0][1], b[0][1]]
    if not dates:
        return None
    a, b = min(dates), max(dates)
    hint = "Spalte Zeitraum" if start is not None else "Positionen"
    return _service_found(a, b if b != a else None, 0.25, hint)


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
# Label und Wert muessen in derselben Zeile stehen. Zwischen Label und Wert darf ein
# Zusatz ohne Ziffern stehen ('Rechnung Nr. Praxis :226078048'). Der Wert braucht mindestens
# eine Ziffer und darf kein Datum sein.
_INVNO_LABEL_RE = re.compile(
    r"rechnungs?[ \t]*-?[ \t]*(?:nummer|nr\.?)|invoice[ \t]*(?:no\.?|number|#)|"
    r"beleg[ \t]*-?[ \t]*(?:nummer|nr\.?)", re.I)
_TOKEN = r"(?=[A-Za-z0-9\-/_.]*\d)[A-Za-z0-9][A-Za-z0-9\-/_.]{2,}"
_INVNO_AFTER_COLON = re.compile(rf"^(?P<qual>[^\d:]{{0,60}}):[ \t]*(?P<val>{_TOKEN})")
_INVNO_PLAIN = re.compile(rf"^(?P<qual>[^\d:]{{0,40}}?)[ \t#]*(?P<val>{_TOKEN})")


# weitere Nummern fuer andere Dokumenttypen (Vorrang nach Reihenfolge), Kundennummer nur als Rueckfall
_DOCNO_LABELS = [
    (re.compile(r"(?:vertrags?|police|policen|polizze|versicherungs?)[ \t]*-?[ \t]*(?:nummer|nr\.?)|"
                r"police[ \t]+no\.?", re.I), 0.75),
    (re.compile(r"(?:gutschrift|mahnung|offert|offerte|angebots?|auftrags?|bestell|lieferschein|dokument|"
                r"verf[uü]gungs?|veranlagungs?|fall|referenz|order)[ \t]*-?[ \t]*(?:nummer|nr\.?|no\.?)", re.I), 0.7),
    (re.compile(r"kunden[ \t]*-?[ \t]*(?:nummer|nr\.?)|customer[ \t]*(?:no\.?|number)", re.I), 0.4),
]


def _number_after(label_re: re.Pattern, text: str, conf: float) -> Found | None:
    for line in text.splitlines():
        for lm in label_re.finditer(line):
            rest = re.sub(r"\s+", " ", line[lm.end():])
            for rx in (_INVNO_AFTER_COLON, _INVNO_PLAIN):
                m = rx.match(rest)
                if not m:
                    continue
                val = m.group("val").rstrip(".,")
                if _DATE_NUM_RE.fullmatch(val) or len(val) < 3:
                    continue
                hint = (lm.group(0) + m.group("qual")).strip(" :#")
                return Found(val, conf, hint)
    return None


def find_document_number(text: str) -> Found | None:
    """Rechnungsnummer, sonst Vertrags-/Police-/Auftrags-/... Nummer, zuletzt Kundennummer."""
    f = find_invoice_number(text)
    if f:
        return f
    for rx, conf in _DOCNO_LABELS:
        if (f := _number_after(rx, text, conf)):
            return f
    return None


def find_invoice_number(text: str) -> Found | None:
    for line in text.splitlines():
        for lm in _INVNO_LABEL_RE.finditer(line):
            rest = re.sub(r"\s+", " ", line[lm.end():])
            for rx in (_INVNO_AFTER_COLON, _INVNO_PLAIN):
                m = rx.match(rest)
                if not m:
                    continue
                val = m.group("val").rstrip(".,")
                if _DATE_NUM_RE.fullmatch(val) or len(val) < 3:
                    continue
                hint = (lm.group(0) + m.group("qual")).strip(" :#")
                return Found(val, 0.8, hint)
    return None


# ---------- sonstiges ----------
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b")


def find_ibans(text: str) -> list[str]:
    return sorted({m.group(0).replace(" ", "") for m in _IBAN_RE.finditer(text)})


def extract_all(text: str, date_text: str | None = None) -> dict[str, Found]:
    """date_text: Text ohne Zahlschein-Seiten (dort stehen Faelligkeitsdaten)."""
    out: dict[str, Found] = {}
    for key, fn in (("Datum", find_date), ("Leistungsdatum", find_service_date),
                    ("Rechnungsnummer", find_invoice_number), ("Dokumentnummer", find_document_number),
                    ("Betrag", find_amount), ("Waehrung", find_currency)):
        use_date_text = key in ("Datum", "Leistungsdatum") and date_text is not None
        f = fn(date_text if use_date_text else text)
        if f:
            out[key] = f
    return out
