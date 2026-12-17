"""Positionstabellen aus Rechnungen auslesen.

Grundlage sind die Woerter mit ihrer Lage auf der Seite (bei Scans aus der Texterkennung).
Ablauf, so wie ihn spaeter auch die Oberflaeche nutzt:

1. find_table_area()  : Tabellenbereich vorschlagen (Kopfzeile mit Spaltenkoepfen bis zum Total)
                        - in der Oberflaeche kann man den Bereich selbst aufziehen.
2. propose_columns()  : Spaltengrenzen vorschlagen (Luecken, die durch alle Zeilen gehen, und
                        die Lage der Spaltenkoepfe) - in der Oberflaeche verschiebbar.
3. extract_table()    : Zellen fuellen; umgebrochene Beschreibungen werden an die Zeile davor gehaengt.
4. to_tsv()           : Tabulator-getrennt -> laesst sich direkt in Excel einfuegen.

Alle Koordinaten in PDF-Punkten (1/72 Zoll), Ursprung oben links.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

from app.settings import Settings


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 1.0)


@dataclass
class Table:
    area: tuple[float, float, float, float]     # x0, y0, x1, y1
    bounds: list[float]                          # innere Spaltengrenzen (x), aufsteigend
    header: list[str]                            # Spaltenkoepfe (leer, wenn keine Kopfzeile)
    rows: list[list[str]] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)  # Bedeutung je Spalte (ROLES), "" = Spaltenkopf behalten
    anchor: int | None = None                      # None automatisch, -1 jede Zeile, k = Spalte k
    source: str = "automatisch"                     # "automatisch", "Vorlage <Lieferant>", "von Hand"
    n_pdf: int = -1                                 # Spalten aus dem PDF (-1 = alle); dahinter von Hand eingefuegte
    order: list[int] | None = None                  # Reihenfolge der Spalten (Indizes), None = wie im PDF

    def pdf_cols(self) -> int:
        return len(self.header) if self.n_pdf < 0 else self.n_pdf

    def display_order(self) -> list[int]:
        """Spalten in der angezeigten/ausgegebenen Reihenfolge (Indizes in header)."""
        n = len(self.header)
        o = [k for k in (self.order or []) if 0 <= k < n]
        return list(dict.fromkeys(o)) + [k for k in range(n) if k not in o]

    def columns(self) -> list[int]:
        """Spalten, die ausgegeben werden (ohne 'ignorieren'), in der gewaehlten Reihenfolge."""
        roles = self.roles + [""] * (len(self.header) - len(self.roles))
        return [k for k in self.display_order() if roles[k] != IGNORE]

    def insert_column(self, at: int, name: str = "Neu") -> int:
        """Leere Spalte (von Hand, nicht aus dem PDF) an Anzeige-Position at einfuegen. Liefert ihren Index."""
        order = self.display_order()
        if self.n_pdf < 0:
            self.n_pdf = len(self.header)
        k = len(self.header)
        self.header.append(name)
        self.roles = (self.roles + [""] * k)[:k] + [""]
        for r in self.rows:
            r.extend([""] * (k + 1 - len(r)))
        order.insert(max(0, min(at, len(order))), k)
        self.order = order
        return k

    def move_column(self, frm: int, to: int) -> None:
        """Spalte von Anzeige-Position frm nach to verschieben."""
        order = self.display_order()
        order.insert(to, order.pop(frm))
        self.order = order

    def manual_columns(self) -> list[int]:
        return list(range(self.pdf_cols(), len(self.header)))

    def output_header(self) -> list[str]:
        roles = self.roles + [""] * (len(self.header) - len(self.roles))
        return [roles[k] or self.header[k] for k in self.columns()]

    def output_rows(self, with_header: bool = True) -> list[list[str]]:
        cols = self.columns()
        body = [[r[k] if k < len(r) else "" for k in cols] for r in self.rows]
        head = self.output_header()
        return ([head] if with_header and any(head) else []) + body

    def to_tsv(self, with_header: bool = True) -> str:
        return to_tsv(self.output_rows(with_header))


IGNORE = "ignorieren"
ROLES = ["", "Pos", "Datum", "Artikel-Nr.", "Beschreibung", "Menge", "Einheit", "Einzelpreis", "Rabatt",
         "MwSt", "Betrag", IGNORE]


# Woerter, die in Kopfzeilen von Positionstabellen stehen
_HEAD_WORDS = re.compile(
    r"^(pos\.?|position|nr\.?|art\.?-?nr\.?|artikel(nr\.?)?|bezeichnung|beschreibung|leistung|text|"
    r"menge|anzahl|anz\.?|stk\.?|stück|einheit|eh|me|preis|einzelpreis|e-preis|ansatz|tarif|"
    r"betrag|total|summe|chf|eur|mwst\.?|mwst-?%|ust\.?|%|rabatt|datum|zeitraum|von|bis|code|"
    r"tp|tarifziffer|taxpunkte|tpw|faktor|"
    r"belastung(en)?|gutschrift(en)?|kontostand|saldo|valuta|valutadatum|buchung(sdatum)?|buchungstext|"
    r"informationen|soll|haben|umsatz|einzahlung(en)?|auszahlung(en)?|lastschrift(en)?)$", re.I)
_BANK_HEAD = re.compile(r"^(belastung(en)?|gutschrift(en)?|kontostand|saldo|soll|haben)$", re.I)
_PAGE_FOOT = re.compile(r"\bseite\s+\d+\s*(/|von)\s*\d+\b|\bpage\s+\d+\s*(/|of)\s*\d+\b", re.I)
_END = re.compile(r"^\s*(total|gesamttotal|rechnungstotal|endbetrag|summe|zwischentotal|gesamtbetrag|"
                  r"rechnungsbetrag|zu\s+bezahlen|zahlbar|mwst[- ]?(nr|zusammenstellung)|empfangsschein)",
                  re.I)


# ---------------------------------------------------------------- Woerter einer Seite
def page_words(pdf: str | Path, page_no: int, settings: Settings | None = None,
               use_ocr: bool = True) -> list[Word]:
    """Woerter mit Lage; Scan-Seiten ohne Text werden per Texterkennung gelesen (page_no 1-basiert)."""
    from app import formats
    pdf = formats.preview_pdf(pdf)                   # andere Dateitypen: Vorschau-PDF
    with fitz.open(str(pdf)) as doc:
        page = doc[page_no - 1]
        from app.pdf.reader import page_words_decoded, unreadable_share
        words = [Word(*w[:5]) for w in page_words_decoded(page) if str(w[4]).strip()]
        if words and unreadable_share(" ".join(w.text for w in words)) > 0.3:
            words = []                               # unlesbare Schrift: wie ein Scan (Texterkennung)
        if words or not use_ocr:
            return words
        return _ocr_words(page, settings or Settings.load())


def _ocr_words(page, settings: Settings, dpi: int = 300) -> list[Word]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return []
    if not settings.tesseract_cmd:
        return []
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    pix = page.get_pixmap(dpi=dpi)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    try:
        data = pytesseract.image_to_data(img, lang=settings.ocr_languages, output_type=pytesseract.Output.DICT)
    except Exception:
        return []
    f = 72.0 / dpi
    out = []
    for i, t in enumerate(data["text"]):
        if t and t.strip() and float(data["conf"][i]) >= 0:
            x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            out.append(Word(x * f, y * f, (x + w) * f, (y + h) * f, t.strip()))
    return out


# ---------------------------------------------------------------- Zeilen
def group_lines(words: list[Word]) -> list[list[Word]]:
    """Woerter mit gleicher Hoehe zu Zeilen zusammenfassen (oben nach unten, links nach rechts)."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.yc, w.x0)):
        if lines and abs(w.yc - lines[-1][0].yc) <= 0.6 * min(w.h, lines[-1][0].h):
            lines[-1].append(w)
        else:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w.x0)
    return lines


def _line_text(ln: list[Word]) -> str:
    return " ".join(w.text for w in ln)


def _in(w: Word, area) -> bool:
    x0, y0, x1, y1 = area
    return w.x0 >= x0 - 1 and w.x1 <= x1 + 1 and w.yc >= y0 and w.yc <= y1


# ---------------------------------------------------------------- 1. Bereich
def find_table_area(words: list[Word]) -> tuple[float, float, float, float] | None:
    """Erste Tabelle der Seite (siehe find_table_areas)."""
    areas = find_table_areas(words)
    return areas[0] if areas else None


def _is_head(ln: list[Word]) -> bool:
    heads = [w for w in ln if _HEAD_WORDS.match(w.text.strip(":"))]
    return len(heads) >= 2 and len(ln) <= 14 and not _END.match(_line_text(ln)) \
        and not _data_like([w.text for w in ln])


def find_table_areas(words: list[Word]) -> list[tuple[float, float, float, float]]:
    """Alle Tabellen der Seite: je Kopfzeile (mind. zwei typische Spaltenkoepfe) bis zum Ende der Tabelle.

    Die Tabelle endet vor
      - der Total-/Summenzeile (bei Konto-Uebersichten mit Belastungen/Gutschriften gehoeren Total-Zeilen dazu),
      - der naechsten Kopfzeile (dort beginnt die naechste Tabelle),
      - einem grossen Abstand (z. B. Fusszeile unten auf der Seite),
      - einer Zeile 'Seite 1 / 3'.
    """
    lines = group_lines(words)
    out = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not _is_head(ln):
            i += 1
            continue
        bank = any(_BANK_HEAD.match(w.text.strip(":")) for w in ln)
        h = max(w.h for w in ln)
        gaps: list[float] = []
        end = len(lines)
        prev_bottom = max(w.y1 for w in ln)
        for j in range(i + 1, len(lines)):
            cur = lines[j]
            text = _line_text(cur)
            gap = min(w.y0 for w in cur) - prev_bottom
            typical = sorted(gaps)[len(gaps) // 2] if len(gaps) >= 2 else h
            if (_END.match(text) and not bank) or _is_head(cur) or _PAGE_FOOT.search(text) \
                    or gap > max(3.5 * max(typical, 1.0), 2.5 * h):
                end = j
                break
            gaps.append(max(gap, 0.0))
            prev_bottom = max(w.y1 for w in cur)
        body = lines[i + 1:end]
        if not any(re.search(r"\d", _line_text(b)) for b in body):
            i += 1
            continue
        top = [ln]
        # mehrzeilige Kopfzeile: Zeile(n) direkt darueber, die zu den Spalten passen ('Teilsteuer' / '(100%)')
        for k in range(i - 1, max(i - 3, -1), -1):
            above = lines[k]
            if out and min(w.y0 for w in above) < out[-1][3]:
                break                                # gehoert schon zur Tabelle davor
            if not _head_above(above, top[0]):
                break
            top.insert(0, above)
        x0 = min(w.x0 for b in top + body for w in b)
        x1 = max(w.x1 for b in top + body for w in b)
        y0 = min(w.y0 for w in top[0])
        y1 = max(w.y1 for w in body[-1])
        out.append((x0, y0, x1, y1))
        i = end
    return out


def _head_above(above: list[Word], head: list[Word]) -> bool:
    """Gehoert die Zeile direkt ueber der Kopfzeile noch zum Kopf?"""
    gap = min(w.y0 for w in head) - max(w.y1 for w in above)
    h = max(w.h for w in head)
    if gap > 0.8 * h or len(above) > 8 or _END.match(_line_text(above)):
        return False
    if any(_HEAD_WORDS.match(w.text.strip(":")) for w in above):
        return True
    centers = [(w.x0 + w.x1) / 2 for w in head]
    return all(any(abs((w.x0 + w.x1) / 2 - c) < 25 for c in centers) for w in above) and len(above) >= 2


_DATA = re.compile(r"\d+[.,']\d{2}\b|\b\d{1,2}\.\d{1,2}\.\d{2,4}\b")


def _data_like(cells: list[str]) -> bool:
    """Zeile mit Werten (Betrag, Datum oder Zahlen in mehreren Spalten) - kein Kopf."""
    if any(_DATA.search(c) for c in cells):
        return True
    return sum(1 for c in cells if re.fullmatch(r"[\d.,'%()\s-]+", c) and re.search(r"\d", c)) >= 2


def _join(x: str, y: str) -> str:
    if x.endswith("-") and y[:1].islower():
        return x[:-1] + y                          # 'Einzel-' + 'preis' -> 'Einzelpreis'
    return (x + " " + y).strip()


def _join_cells(a: list[str], b: list[str]) -> list[str]:
    return [_join(x, y) for x, y in zip(a, b)]


# ---------------------------------------------------------------- 2. Spalten
def propose_columns(words: list[Word], area, min_gap: float = 7.0) -> list[float]:
    """Spaltengrenzen: senkrechte Luecken, die durch (fast) alle Zeilen gehen, plus Kopf-Woerter."""
    inside = [w for w in words if _in(w, area)]
    if not inside:
        return []
    x0, _, x1, _ = area
    lines = group_lines(inside)
    n = len(lines)
    width = int(x1 - x0) + 2
    cover = [0] * width
    for ln in lines:
        seen = set()
        for w in ln:
            for x in range(max(0, int(w.x0 - x0)), min(width, int(w.x1 - x0) + 1)):
                seen.add(x)
        for x in seen:
            cover[x] += 1
    # Spalte = Luecke, die hoechstens 1 Zeile (z. B. eine lange umgebrochene Zeile) kreuzt
    limit = 0 if n < 4 else 1
    bounds, start = [], None
    for x in range(width):
        free = cover[x] <= limit
        if free and start is None:
            start = x
        elif not free and start is not None:
            if x - start >= min_gap and start > 0:
                bounds.append(round(x0 + (start + x) / 2, 1))
            start = None
    return bounds


# ---------------------------------------------------------------- 3. Zellen
def snap_to_gap(words: list[Word], area, x: float, max_shift: float = 15.0) -> float:
    """Spaltenlinie nicht mitten durch ein Wort: auf die naechste freie Stelle (Luecke) schieben.

    Liegt bei x ein Wort des Tabellenbereichs, wird die Linie an den naechsten Wortrand geschoben, an dem
    kein anderes Wort liegt (hoechstens max_shift Punkte; sonst bleibt x).
    """
    inside = [w for w in words if _in(w, area)]
    hits = [w for w in inside if w.x0 < x < w.x1]
    if not hits:
        return x

    def free(c: float) -> bool:
        return area[0] < c < area[2] and not any(w.x0 < c < w.x1 for w in inside)
    cands = sorted({round(e, 1) for w in hits for e in (w.x0 - 1.5, w.x1 + 1.5)}, key=lambda c: abs(c - x))
    for c in cands:
        if abs(c - x) > max_shift:
            break
        if free(c):
            return c
    # weiter suchen: naechste freie Stelle schrittweise
    for d in range(1, int(max_shift) + 1):
        for c in (x - d, x + d):
            if free(c):
                return float(c)
    return x


def _cells(ln: list[Word], bounds: list[float]) -> list[str]:
    cells = [""] * (len(bounds) + 1)
    for w in ln:
        xc = (w.x0 + w.x1) / 2
        k = sum(1 for b in bounds if xc > b)
        cells[k] = (cells[k] + " " + w.text).strip()
    return cells


def extract_table(words: list[Word], area, bounds: list[float] | None = None, header: bool = True,
                  merge_wrapped: bool = True, anchor: int | None = None) -> Table:
    """Tabelle im Bereich lesen.

    header=True: die obersten Zeilen ohne Werte (hoechstens 3) bilden zusammen die Spaltenkoepfe
    ('Preis' / 'in CHF'). Mehrzeilige Positionen: Gibt es eine Spalte, die nur am Anfang jeder Position
    gefuellt ist (Pos., Datum), beginnt dort eine neue Position und alle Zeilen bis zur naechsten werden
    Zelle fuer Zelle angehaengt; sonst werden reine Text-Folgezeilen an die Beschreibung gehaengt.
    anchor: None = automatisch, -1 = jede Zeile ist eine Position, k = Spalte k beginnt jede Position.
    """
    inside = [w for w in words if _in(w, area)]
    bounds = sorted(bounds if bounds is not None else propose_columns(words, area))
    lines = group_lines(inside)
    rows = [_cells(ln, bounds) for ln in lines]
    head = [""] * (len(bounds) + 1)
    if header and rows:
        head = rows.pop(0)
        prev_line = lines.pop(0)
        extra = 0
        # weitere Kopfzeilen (hoechstens 2): dicht darunter, ohne Werte, danach folgen noch Wertezeilen
        while (extra < 2 and len(rows) > 1 and not _data_like(rows[0])
               and any(_data_like(r) for r in rows[1:])
               and min(w.y0 for w in lines[0]) - max(w.y1 for w in prev_line) <= 0.6 * prev_line[0].h):
            head = _join_cells(head, rows.pop(0))
            prev_line = lines.pop(0)
            extra += 1
    chosen = anchor
    if anchor is None:
        anchor = _anchor_column(rows) if merge_wrapped else None
    elif anchor < 0 or anchor > len(bounds):
        anchor, merge_wrapped = None, False
    if anchor is not None:
        merged: list[list[str]] = []
        for r in rows:
            if r[anchor] or not merged:
                merged.append(list(r))
            else:
                merged[-1] = _join_cells(merged[-1], r)
        rows = merged
    elif merge_wrapped and rows:
        # Spalten, die in den meisten Zeilen gefuellt sind (Betrag, Menge ...) = "Pflichtspalten"
        filled = [sum(1 for r in rows if r[k]) for k in range(len(head))]
        text_col = max(range(len(head)), key=lambda k: sum(len(r[k]) for r in rows))
        merged: list[list[str]] = []
        for r in rows:
            used = [k for k, c in enumerate(r) if c]
            # nur Text in der Beschreibungsspalte, waehrend andere Spalten sonst gefuellt sind
            wrapped = (merged and used == [text_col]
                       and any(filled[k] >= max(2, len(rows) / 4) and k != text_col for k in range(len(head))))
            if wrapped:
                merged[-1][text_col] = (merged[-1][text_col] + " " + r[text_col]).strip()
            else:
                merged.append(r)
        rows = merged
    t = Table(tuple(area), bounds, head, rows)
    t.anchor = chosen
    return t


def _anchor_column(rows: list[list[str]]) -> int | None:
    """Spalte, die nur am Anfang jeder Position gefuellt ist (kurze Werte wie '1', '2.1', '28.05.26')."""
    if len(rows) < 3:
        return None
    n = len(rows[0])
    for k in range(n):
        vals = [r[k] for r in rows]
        filled = [v for v in vals if v]
        if not vals[0] or len(filled) == len(vals) or len(filled) < 2:
            continue
        if all(len(v) <= 12 and re.search(r"\d", v) for v in filled):
            # die Zeilen ohne Anker duerfen keine eigenen Betraege haben, sonst sind es eigene Positionen
            others = [r for r in rows if not r[k]]
            own = [r for r in others if any(_DATA.search(c) for j, c in enumerate(r) if j != k)]
            if own and (len(others) > len(filled) or len(own) == len(others)):
                continue
            return k
        return None                       # erste gefuellte Spalte ist kein Anker -> keine Ankerlogik
    return None


def auto_table(words: list[Word]) -> Table | None:
    tables = auto_tables(words)
    return tables[0] if tables else None


def auto_tables(words: list[Word]) -> list[Table]:
    """Alle Tabellen der Seite (automatisch)."""
    out = []
    for area in find_table_areas(words):
        t = extract_table(words, area)
        if t.rows:
            out.append(t)
    return out


# ---------------------------------------------------------------- 4. Ausgabe
def to_tsv(rows: list[list[str]]) -> str:
    """Tabulator-getrennt (Excel: Einfuegen). Tabs/Zeilenumbrueche in Zellen werden zu Leerzeichen."""
    return "\n".join("\t".join(re.sub(r"[\t\r\n]+", " ", c) for c in r) for r in rows)


# ---------------------------------------------------------------- Vorlagen je Lieferant
def templates_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "tabellen_vorlagen.json"


def load_templates() -> dict:
    import json
    try:
        return json.loads(templates_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_template(supplier: str, table: Table, words: list[Word], header: bool = True) -> None:
    """Spaltenaufteilung fuer einen Lieferanten merken (Kopfzeilen-Text, x-Bereich, Grenzen, Bedeutungen)."""
    import json
    inside = [w for w in words if _in(w, table.area)]
    lines = group_lines(inside)
    head_text = _line_text(lines[0]) if header and lines else ""
    data = load_templates()
    data[supplier] = {"kopf": head_text, "kopfzeile": header, "x0": round(table.area[0], 1),
                      "x1": round(table.area[2], 1), "grenzen": [round(b, 1) for b in table.bounds],
                      "rollen": list(table.roles), "anker": table.anchor,
                      "reihenfolge": table.order,
                      "zusatzspalten": [table.header[k] for k in table.manual_columns()]}
    p = templates_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def carry_layout(old: Table | None, new: Table) -> Table:
    """Nach neuem Lesen aus dem PDF: Rollen, eingefuegte Spalten und Reihenfolge der alten Tabelle uebernehmen."""
    if old is None:
        return new
    old_pdf, new_pdf = old.pdf_cols(), len(new.header)
    roles = (old.roles + [""] * len(old.header))[:len(old.header)]
    new.roles = (roles[:min(old_pdf, new_pdf)] + [""] * new_pdf)[:new_pdf]
    manual = old.manual_columns()
    if manual:
        new.n_pdf = new_pdf
        same_rows = len(new.rows) == len(old.rows)
        for k in manual:
            new.header.append(old.header[k])
            new.roles.append(roles[k])
            for i, r in enumerate(new.rows):
                r.extend([""] * (len(new.header) - 1 - len(r)))
                r.append(old.rows[i][k] if same_rows and k < len(old.rows[i]) else "")
    if old.order is not None:
        if old_pdf == new_pdf:
            new.order = list(old.order)                           # gleiche Spalten: Reihenfolge bleibt
        else:
            new.order = list(range(new_pdf)) + [new_pdf + i for i in range(len(manual))]
    return new


def delete_template(supplier: str) -> None:
    import json
    data = load_templates()
    if data.pop(supplier, None) is not None:
        templates_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def apply_template(words: list[Word], tpl: dict) -> Table | None:
    """Gemerkte Aufteilung auf eine neue Seite anwenden: Kopfzeile suchen, bis zur Total-Zeile lesen."""
    from rapidfuzz import fuzz
    lines = group_lines(words)
    x0, x1 = tpl["x0"], tpl["x1"]
    start = None
    if tpl.get("kopf"):
        best = (0.0, None)
        for i, ln in enumerate(lines):
            part = [w for w in ln if w.x0 >= x0 - 5 and w.x1 <= x1 + 5]
            if part:
                sc = fuzz.token_set_ratio(_line_text(part), tpl["kopf"])
                if sc > best[0]:
                    best = (sc, i)
        if best[0] >= 80:
            start = best[1]
    if start is None:
        area = find_table_area(words)
        if not area:
            return None
        start = next(i for i, ln in enumerate(lines) if abs(min(w.y0 for w in ln) - area[1]) < 1)
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if _END.match(_line_text(lines[j])):
            end = j
            break
    body = lines[start:end]
    if len(body) < (2 if tpl.get("kopfzeile", True) else 1):
        return None
    area = (x0, min(w.y0 for w in body[0]), x1, max(w.y1 for w in body[-1]))
    t = extract_table(words, area, tpl["grenzen"], header=tpl.get("kopfzeile", True), anchor=tpl.get("anker"))
    n = len(t.header)
    t.roles = (list(tpl.get("rollen", [])) + [""] * n)[:n]
    extra = tpl.get("zusatzspalten") or []
    if extra:
        t.n_pdf = n
        roles_extra = list(tpl.get("rollen", []))[n:n + len(extra)]
        for i, name in enumerate(extra):
            t.header.append(name)
            t.roles.append(roles_extra[i] if i < len(roles_extra) else "")
            for r in t.rows:
                r.extend([""] * (len(t.header) - len(r)))
    if tpl.get("reihenfolge"):
        t.order = [k for k in tpl["reihenfolge"] if 0 <= k < len(t.header)]
    return t


def tables_for(words: list[Word], supplier: str = "") -> list[Table]:
    """Alle Tabellen der Seite: die Vorlage des Lieferanten (falls sie passt) und die uebrigen automatisch."""
    tpl = load_templates().get(supplier) if supplier else None
    first = None
    if tpl:
        t = apply_template(words, tpl)
        if t and t.rows:
            t.source = f"Vorlage {supplier}"
            first = t
    autos = auto_tables(words)
    if first is None:
        return autos
    a = first.area
    others = [t for t in autos if t.area[3] < a[1] - 1 or t.area[1] > a[3] + 1]   # ueberschneidet sich nicht
    return sorted([first] + others, key=lambda t: t.area[1])


def table_for(words: list[Word], supplier: str = "") -> Table | None:
    """Vorlage des Lieferanten, sonst automatisch."""
    tpl = load_templates().get(supplier) if supplier else None
    if tpl:
        t = apply_template(words, tpl)
        if t and t.rows:
            t.source = f"Vorlage {supplier}"
            return t
    return auto_table(words)
