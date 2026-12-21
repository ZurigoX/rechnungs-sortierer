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

_DATE_STRONG = re.compile(r"(rechnungsdatum|belegdatum|abrechnungsdatum|invoice date|datum der rechnung|"
                          r"ausgestellt am|versand(?:datum)?:)", re.I)
_DATE_WEAK = re.compile(r"(datum|date)", re.I)
# Zeilen, deren Datum NICHT das Belegdatum ist
_DATE_EXCLUDE = re.compile(
    r"(periode|zeitraum|period|leistungs|behandlung|liefer(?:datum|termin|ung)|delivery|"
    r"termin|konsultation|sitzung|untersuchung|besuchsdatum|ausgef[uü]hrt|"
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


def _label_before(line: str, pos: int) -> str:
    """Beschriftung direkt vor einem Wert: letztes Textstueck vor pos (Spalten durch 2+ Leerzeichen getrennt).

    'Veranlagungsperiode:  2025  Datum:  30.10.2026' -> 'Datum:' fuer das Datum 30.10.2026.
    """
    parts = [p for p in re.split(r"\s{2,}", line[:pos]) if p.strip()]
    for p in reversed(parts):
        if re.search(r"[^\W\d_]{2,}", p):
            return p
    return ""


_PLACE_COMMA = re.compile(r"^[A-ZÄÖÜ][\w.\- ]{1,30},$")


def _label_above(prev: str, cur: str, pos: int) -> str:
    """Label in der Zeile darueber, ungefaehr in derselben Spalte ('Datum:' ueber '02.09.2025')."""
    best = ""
    for m in re.finditer(r"[^\s][^\s:]*(?:\s[^\s:]+)*:?", prev):
        lab = m.group(0)
        if lab.endswith(":") and (_DATE_STRONG.search(lab) or _DATE_WEAK.search(lab)) and abs(m.start() - pos) <= 12:
            best = m.group(0)
    return best


def find_date(text: str) -> Found | None:
    best: Found | None = None
    prev = ""
    for line in text.splitlines():
        dates = dates_in_line(line)
        if not dates:
            prev = line
            continue
        for pos, iso, written in dates:
            label = _label_before(line, pos)
            if not label or not re.search(r"(datum|date|vom|am)\b", label, re.I):
                label = _label_above(prev, line, pos) or label
            label = label or line
            if _PLACE_COMMA.match(label.strip()) and not _DATE_EXCLUDE.search(label):
                conf, hint = 0.55, "Ort, Datum"
                if best is None or conf > best.confidence:
                    best = Found(iso, conf, hint, format_date(iso))
                continue
            strong, weak = _DATE_STRONG.search(label), _DATE_WEAK.search(label)
            if _DATE_EXCLUDE.search(label) and not strong:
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
                best = Found(iso, conf, hint, format_date(iso))
        prev = line
    return best


# ---------- Leistungsdatum / Leistungszeitraum ----------
# Wert: ISO-Datum oder ISO-Zeitraum 'von/bis'. Anzeige: jjjj.mm.tt bzw. jjjj.mm.tt-jjjj.mm.tt
_SVC_STRONG = re.compile(
    r"(leistungsdatum|leistungszeitraum|leistungsperiode|leistungsmonat|behandlungsdatum|"
    r"behandlungszeitraum|behandlung vom|behandlungstag|lieferdatum|liefertermin|datum der leistung|"
    r"leistung vom|termindatum|termin vom|konsultationsdatum|konsultation vom|sitzungsdatum|"
    r"sitzung vom|untersuchungsdatum|untersuchung vom|besuchsdatum|ausgef[uü]hrt|rechnung\s+vom(?=.*\bbis\b)|"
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
        lab = strong or generic
        rest = line[lab.end():]
        y = re.match(r"[\s:]*(19\d\d|20\d\d)(?![\d.])", rest)
        if y:                                           # 'Steuerperiode: 2025' -> ganzes Jahr
            yy = int(y.group(1))
            rng = (_make_iso(yy, 1, 1), _make_iso(yy, 12, 31))
        else:
            rng = _range_from_line(rest) if dates_in_line(rest) or _MONTH_YEAR_RE.search(rest) else None
            rng = rng or _range_from_line(line)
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
            r = _RANGE_FULL_RE.match(line.strip())
            if r:                                   # Zeile beginnt mit einem Zeitraum: beide Daten
                iso += [d[1] for d in dates_in_line(r.group(0)) if not d[2]][:2]
                continue
            d = dates_in_line(m.group(1))
            if d:
                iso.append(d[0][1])
            continue
        # Positionszeile 'Pos  Anzahl  13.05.2026 Massage ...  70.08': genau ein Datum, davor nur Zahlen,
        # Betrag am Zeilenende
        ds = [x for x in dates_in_line(line) if not x[2]]
        if len(ds) == 1 and not _label_before(line, ds[0][0]) and not _TABLE_ROW_NOT.search(line) \
                and _AMOUNT_AT_END.search(_DATE_NUM_RE.sub(" ", line)):
            iso.append(ds[0][1])
    if iso:
        a, b = min(iso), max(iso)
        return _service_found(a, b if b != a else None, 0.3, "Tabellenzeilen")
    return _service_from_range_column(text)


# Tabellenkopf mit getrennten Spalten 'Von' und 'Bis' (Werte: zwei Daten pro Zeile, ohne Bindestrich)
_VON_BIS_HEADER = re.compile(r"(?:^|\s)(von|ab|from|du)(?:\s.*)?\s(bis|to|au)(?:\s|$)", re.I)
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
    von_bis = next((i for i, l in enumerate(lines) if _VON_BIS_HEADER.search(l) and not dates_in_line(l)), None)
    dates: list[str] = []
    for i, line in enumerate(lines):
        if _TABLE_ROW_NOT.search(line) or _SVC_FUTURE.search(line):
            continue
        below_header = start is not None and i >= start
        # Spalten 'Von' / 'Bis': zwei Daten auf einer Positionszeile unter diesem Kopf
        if von_bis is not None and i > von_bis and not _RANGE_FULL_RE.search(line) \
                and _AMOUNT_RE.search(_DATE_NUM_RE.sub(" ", line)) and not _DATE_STRONG.search(line):
            ds = [d[1] for d in dates_in_line(line) if not d[2]]
            if len(ds) >= 2 and ds[0] <= ds[1] and (date.fromisoformat(ds[1]) - date.fromisoformat(ds[0])).days <= 400:
                dates += ds[:2]
                continue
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
    hint = "Spalte Zeitraum" if start is not None else ("Spalten Von/Bis" if von_bis is not None else "Positionen")
    return _service_found(a, b if b != a else None, 0.25, hint)


# ---------- Betrag ----------
_AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,'\u2019 ]\d{3})*[.,]\d{2}|\d+[.,]\d{2})(?![\d])")
# Was der Empfaenger tatsaechlich bezahlt (z. B. Leistungsabrechnung der Krankenkasse): Vorrang
_AMOUNT_TOP = re.compile(r"(sie bezahlen|von ihnen zu bezahlen|zu ihren lasten|ihr anteil)", re.I)
_AMOUNT_STRONG = re.compile(
    r"(rechnungstotal|rechnungsbetrag|gesamtbetrag|gesamttotal|endbetrag|zahlbetrag|zu zahlen|"
    r"invoice total|total amount|amount due|total inkl|total brutto|betrag inkl|brutto|restbetrag)", re.I)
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


_CALC_TOKEN = re.compile(r"\s*(?:(\d[\d'’]*(?:[.,]\d+)*|[.,]\d+)|([-+*/()×x÷:]))", re.I)


def is_formula(text: str) -> bool:
    """Enthaelt der Betrag eine Rechnung (12.50+7.30, 3*19.90, (100-20)/2)? Ein Minus vorne allein nicht."""
    t = (text or "").strip()
    return bool(re.search(r"[+*/()×÷:]|\d\s*[-x]\s*[\d(.,]", t[1:] if t.startswith("-") else t, re.I))


def calc_amount(text: str) -> Decimal | None:
    """Rechnung im Feld Betrag ausrechnen: + - * / und Klammern, Zahlen wie 1'234.50 oder 12,50; auch × x ÷ :.
    Ergebnis auf Rappen gerundet; None, wenn nicht lesbar (oder geteilt durch 0)."""
    from decimal import ROUND_HALF_UP, DivisionByZero
    toks: list[tuple[str, object]] = []
    pos, t = 0, (text or "").strip()
    while pos < len(t):
        m = _CALC_TOKEN.match(t, pos)
        if not m or m.end() == pos:
            if t[pos:].strip() == "":
                break
            return None
        if m.group(1):
            v = parse_amount(m.group(1))
            if v is None:
                return None
            toks.append(("n", v))
        else:
            op = m.group(2).lower()
            toks.append(("o", {"×": "*", "x": "*", "÷": "/", ":": "/"}.get(op, op)))
        pos = m.end()
    if not toks:
        return None
    i = 0

    def peek():
        return toks[i] if i < len(toks) else ("", None)

    def factor():
        nonlocal i
        kind, v = peek()
        if kind == "o" and v in "+-":
            i += 1
            f = factor()
            return -f if v == "-" else f
        if kind == "o" and v == "(":
            i += 1
            r = expr()
            if peek() != ("o", ")"):
                raise ValueError("Klammer fehlt")
            i += 1
            return r
        if kind == "n":
            i += 1
            return v
        raise ValueError("Zahl erwartet")

    def term():
        nonlocal i
        r = factor()
        while peek()[0] == "o" and peek()[1] in "*/":
            op = peek()[1]
            i += 1
            f = factor()
            r = r * f if op == "*" else r / f
        return r

    def expr():
        nonlocal i
        r = term()
        while peek()[0] == "o" and peek()[1] in "+-":
            op = peek()[1]
            i += 1
            f = term()
            r = r + f if op == "+" else r - f
        return r
    try:
        r = expr()
        if i != len(toks):
            return None
        return Decimal(r).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (ValueError, ZeroDivisionError, DivisionByZero, InvalidOperation, ArithmeticError):
        return None


def find_amount(text: str) -> Found | None:
    # (Prioritaet, Betrag, Stichwort): hoechste Prioritaet, darin groesster Betrag
    best: tuple[int, Decimal, str] | None = None
    prev_line = ""
    for line in text.splitlines():
        top, strong, weak = _AMOUNT_TOP.search(line), _AMOUNT_STRONG.search(line), _AMOUNT_WEAK.search(line)
        kw = top or strong or weak
        if not kw:
            prev_line = line
            continue
        if not top and _AMOUNT_EXCLUDE.search(line) and not _AMOUNT_KEEP.search(line):
            prev_line = line
            continue
        prio = 3 if top else 2 if strong else 1
        after = line[kw.end():]
        if (top or strong) and not _AMOUNT_RE.search(after) and prev_line and len(line.split()) <= 4:
            above = re.sub(r"\d{1,2}:\d{2}(:\d{2})?", " ", prev_line)
            if len(_AMOUNT_RE.findall(above)) == 1:
                after = above                                      # Wert steht allein ueber dem Label
        for m in _AMOUNT_RE.finditer(after):
            val = parse_amount(m.group(1))
            if val is None:
                continue
            if best is None or (prio, val) > (best[0], best[1]):
                best = (prio, val, kw.group(1))
        prev_line = line
    if best:
        return Found(f"{best[1]:.2f}", 0.85 if best[0] >= 2 else 0.55, best[2])
    return None


# ---------- Waehrung ----------
_CURRENCIES = {"CHF": r"\bCHF\b|\bFr\.", "EUR": r"\bEUR\b|\u20ac", "USD": r"\bUSD\b|\$", "GBP": r"\bGBP\b|\u00a3"}


_CUR_STATED = re.compile(r"(?:abrechnung|betrag|betr[aä]ge|rechnung|amount|montant)\s+(?:in\s+)?(CHF|EUR|USD|GBP)\b",
                         re.I)


def find_currency(text: str) -> Found | None:
    """Ausdruecklich genannte Waehrung ('Kreditkartenabrechnung in CHF', 'Betrag CHF'), sonst Haeufigkeit."""
    m = _CUR_STATED.search(text)
    if m:
        return Found(m.group(1).upper(), 0.85, m.group(0))
    counts = {c: len(re.findall(rx, text)) for c, rx in _CURRENCIES.items()}
    code, n = max(counts.items(), key=lambda kv: kv[1])
    return Found(code, min(0.5 + 0.1 * n, 0.9), "Haeufigkeit") if n else None


# ---------- Rechnungsnummer ----------
# Label und Wert muessen in derselben Zeile stehen. Zwischen Label und Wert darf ein
# Zusatz ohne Ziffern stehen ('Rechnung Nr. Praxis :226078048'). Der Wert braucht mindestens
# eine Ziffer und darf kein Datum sein.
_INVNO_LABEL_RE = re.compile(
    r"rechnungs?[ \t]*-?[ \t]*(?:nummer|nr\.?)|invoice[ \t]*(?:no\.?|number|#)|"
    r"beleg[ \t]*-?[ \t]*(?:nummer|nr\.?)|abrechnungs?[ \t]*-?[ \t]*(?:nummer|nr\.?)|"
    r"(?<![\w-])rechnung(?=[ \t]*:[ \t]*\d)|^[ \t]*rechnung(?=[ \t]+(?!vom\b)[A-Z]{0,4}-?\d)|"
    r"^[ \t]*mahnung\b", re.I | re.M)
# Ziffern in Dreiergruppen mit Leerzeichen: '1 517 341 309' -> '1517341309'
_SPACED_DIGITS = re.compile(r"^[\s:#]*(\d{1,3}(?: \d{3}){2,})(?![\d.,])")
_TOKEN = r"(?=[A-Za-z0-9\-/_.]*\d)[A-Za-z0-9][A-Za-z0-9\-/_.]{2,}"
_INVNO_AFTER_COLON = re.compile(rf"^(?P<qual>[^\d:]{{0,60}}):[ \t]*(?P<val>{_TOKEN})")
_INVNO_PLAIN = re.compile(rf"^(?P<qual>[^\d:]{{0,40}}?)[ \t#]*(?P<val>{_TOKEN})")


# weitere Nummern fuer andere Dokumenttypen (Vorrang nach Reihenfolge), Kundennummer nur als Rueckfall
_DOCNO_LABELS = [
    (re.compile(r"(?:vertrags?|police|policen|polizze|versicherungs?)[ \t]*-?[ \t]*(?:nummer|nr\.?)|"
                r"police[ \t]+no\.?|^[ \t]*police(?=[ \t]+\d)", re.I | re.M), 0.75),
    (re.compile(r"(?:gutschrift|mahnung|offert|offerte|angebots?|auftrags?|bestell|lieferschein|dokument|"
                r"verf[uü]gungs?|veranlagungs?|fall|referenz|order)[ \t]*-?[ \t]*(?:nummer|nr\.?|no\.?)", re.I), 0.7),
    (re.compile(r"kunden[ \t]*-?[ \t]*(?:nummer|nr\.?)|customer[ \t]*(?:no\.?|number)", re.I), 0.4),
]
# nur im Kopf (erste 15 Zeilen): blosses 'Nummer' bzw. 'Nr.' am Zeilenanfang
_DOCNO_HEAD_LABELS = [
    (re.compile(r"(?<![\w-])nummer\b", re.I), 0.6),
    (re.compile(r"^\s*nr\.?(?=\s)", re.I), 0.6),
]


def _number_after(label_re: re.Pattern, text: str, conf: float) -> Found | None:
    lines = text.splitlines()
    for n, line in enumerate(lines):
        for lm in label_re.finditer(line):
            if n + 1 < len(lines) and (v := _value_below(line, lm.end(), lines[n + 1])):
                if not _DATE_NUM_RE.fullmatch(v) and len(v) >= 3:
                    return Found(v, conf, lm.group(0).strip(" :#"))
            sp = _SPACED_DIGITS.match(line[lm.end():])
            if sp:
                return Found(sp.group(1).replace(" ", ""), conf, lm.group(0).strip(" :#"))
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
    head = "\n".join([l for l in text.splitlines() if l.strip()][:15])
    for rx, conf in _DOCNO_LABELS[:-1]:
        if (f := _number_after(rx, text, conf)):
            return f
    for rx, conf in _DOCNO_HEAD_LABELS:
        if (f := _number_after(rx, head, conf)):
            return f
    rx, conf = _DOCNO_LABELS[-1]
    return _number_after(rx, text, conf)


def _value_below(line: str, label_end: int, nxt: str) -> str | None:
    """Wert in der naechsten Zeile, wenn hinter dem Label nichts steht ('Rechnungs-Nr:' / '28581621 / 2025')."""
    rest = line[label_end:].strip(" :#.")
    if rest and not re.match(r"^[^\d]{2,}$", rest):
        return None
    pieces = [p for p in re.split(r"\s{2,}", line.strip()) if p]
    idx = next((i for i, p in enumerate(pieces) if line.find(p) <= label_end <= line.find(p) + len(p) + 1), 0)
    below = [p for p in re.split(r"\s{2,}", nxt.strip()) if p]
    if not below:
        return None
    cand = below[idx] if idx < len(below) else below[0]
    m = re.match(_TOKEN, cand.strip())
    return m.group(0).rstrip(".,") if m else None


def find_invoice_number(text: str) -> Found | None:
    lines = text.splitlines()
    for n, line in enumerate(lines):
        for lm in _INVNO_LABEL_RE.finditer(line):
            if n + 1 < len(lines) and (v := _value_below(line, lm.end(), lines[n + 1])):
                if not _DATE_NUM_RE.fullmatch(v) and len(v) >= 3:
                    return Found(v, 0.8, lm.group(0).strip(" :#"))
            sp = _SPACED_DIGITS.match(line[lm.end():])
            if sp:
                return Found(sp.group(1).replace(" ", ""), 0.8, lm.group(0).strip(" :#"))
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


def extract_all(text: str, date_text: str | None = None, first_page: str | None = None) -> dict[str, Found]:
    """date_text: Text ohne Zahlschein-Seiten (dort stehen Faelligkeitsdaten).

    first_page: ein beschriftetes Datum auf Seite 1 hat Vorrang vor Daten auf Beilagen/Folgeseiten.
    """
    out: dict[str, Found] = {}
    for key, fn in (("Datum", find_date), ("Leistungsdatum", find_service_date),
                    ("Rechnungsnummer", find_invoice_number), ("Dokumentnummer", find_document_number),
                    ("Betrag", find_amount), ("Waehrung", find_currency)):
        use_date_text = key in ("Datum", "Leistungsdatum") and date_text is not None
        f = fn(date_text if use_date_text else text)
        if key == "Datum" and first_page:
            f1 = find_date(first_page)
            if f1 and f1.confidence >= 0.5 and (not f or f1.confidence >= f.confidence - 0.1):
                f = f1
        if f:
            out[key] = f
    return out
