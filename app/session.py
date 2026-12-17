"""Arbeitssitzung der Oberflaeche (ohne Qt, damit testbar).

Eine Sitzung liest PDFs, schlaegt Dokumente vor und haelt sie in der Reihenfolge der Verarbeitung:
Dateien nach Namen sortiert (natuerlich: 'Scan 2' vor 'Scan 10'), darin nach Seiten. So stehen
Blaetter, die in mehreren Scans erfasst wurden, direkt untereinander und lassen sich zusammenfuehren.

Werte koennen geaendert, Dokumente zusammengefuehrt (auch ueber Dateien hinweg) oder getrennt werden;
Zielordner und Dateiname werden danach neu berechnet. Ablegen und Rueckgaengig wie in der Kommandozeile.
"""
from __future__ import annotations

import copy
import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path

from app import cli
from app.pdf.reader import PageContent, PdfProblem, read_pdf
from app.pdf.splitter import Segment, propose_segments
from app.profiles import resolve_profile
from app.recognition.category import load_categories
from app.recognition.doctype import load_doctypes
from app.settings import Settings
from app.storage.folders import load_supplier_settings, remember_alias, supplier_aliases
from app.storage.metadata import row_values
from app.storage.naming import Target, build_values, make_target, supplier_folder_name
from app.storage.writer import Writer, undo

FIELDS = ["Empfaenger", "Lieferant", "Typ", "Leistungsart", "Leistung", "Nummer", "Datum", "Leistungsdatum",
          "Betrag", "Waehrung"]
FILED = ("abgelegt", "bereits abgelegt", "Duplikat")
UNSURE = 0.7          # darunter gilt ein Wert als unsicher (gelb)


def natural_key(p: Path) -> list:
    """'Scan 2.pdf' vor 'Scan 10.pdf', Gross-/Kleinschreibung egal."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name.casefold())] + [str(p).casefold()]


@dataclass
class Part:
    pdf: Path
    page_from: int
    page_to: int

    @property
    def label(self) -> str:
        pages = f"S.{self.page_from}" if self.page_from == self.page_to else f"S.{self.page_from}-{self.page_to}"
        return f"{self.pdf.name} {pages}"

    @property
    def n_pages(self) -> int:
        return self.page_to - self.page_from + 1


_UID = itertools.count(1)


@dataclass
class Doc:
    parts: list[Part]
    values: dict[str, str]
    detected: dict[str, str]
    confidence: dict[str, float]
    row: dict
    target: Target | None = None
    root: Path | None = None
    status: str = "offen"          # offen | abgelegt | bereits abgelegt | Duplikat | Fehler
    checked: bool = False          # in der Liste abgehakt = geprueft, zum Ablegen freigegeben
    message: str = ""
    path: Path | None = None
    xml: Path | None = None
    tables: dict = field(default_factory=dict)   # {(pdf, seite): Table} - in der Oberflaeche bearbeitet
    uid: int = field(default_factory=lambda: next(_UID))   # bleibt bei Kopien fuer Rueckgaengig gleich

    @property
    def filed(self) -> bool:
        return self.status in FILED

    @property
    def pages(self) -> list[tuple[Path, int]]:
        """Alle Seiten als (Datei, Seitennummer), in Dokument-Reihenfolge."""
        return [(p.pdf, n) for p in self.parts for n in range(p.page_from, p.page_to + 1)]

    @property
    def label(self) -> str:
        return " + ".join(p.label for p in self.parts)

    def changed(self) -> list[str]:
        return [k for k in FIELDS if self.values.get(k, "") != self.detected.get(k, "")]

    def unsure(self) -> list[str]:
        """Felder, die geprueft werden sollten."""
        out = [k for k, c in self.confidence.items() if c < UNSURE and self.values.get(k) and k not in self.changed()]
        if not self.values.get("Lieferant"):
            out.append("Lieferant")
        if self.values.get("Empfaenger") == "?":
            out.append("Empfaenger")
        return out


def _iso(display: str) -> str:
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})", display or "")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


class Session:
    def __init__(self, settings: Settings | None = None, profile: str | None = None,
                 ablage: str | Path | None = None, use_ocr: bool = True, ki_mode: str | None = None):
        self.settings = settings or Settings.load()
        self.profile = resolve_profile(self.settings, profile)
        if ablage:
            for r in self.profile.empfaenger:
                r.ablage = str(ablage)
        self.settings.eigene_namen = list(dict.fromkeys([*self.profile.own_names(),
                                                         *(self.settings.eigene_namen or [])]))
        self.use_ocr = use_ocr
        mode = ki_mode if ki_mode is not None else (
            self.settings.ki_modus if self.settings.ki_modus in ("auto", "immer") else "aus")
        self.ki = cli.KiState(mode)
        self.categories = load_categories()
        self.doctypes = load_doctypes()
        self.supplier_settings = load_supplier_settings()
        self.aliases = supplier_aliases(self.supplier_settings)
        type_folders = sorted({spec.get("ordner") or n for n, spec in self.doctypes.items()})
        self.router = cli.Router(self.profile, self.settings, type_folders, self.supplier_settings)
        self.docs: list[Doc] = []
        self.pages: dict[Path, list[PageContent]] = {}
        self.errors: list[tuple[Path, str]] = []
        self.input_dir: Path | None = Path(self.profile.eingang) if self.profile.eingang else None
        self.last_protocol: Path | None = None
        self.learned: list[str] = []
        self._words: dict[tuple[Path, int], list] = {}
        from app.pdf.localcache import LocalCopies
        self.local = LocalCopies()                  # Netzlaufwerk: einmal lokal kopieren
        self.local.cleanup()
        self.undo_stack: list[dict] = []            # Rueckgaengig fuer alle Aktionen der Sitzung

    # ------------------------------------------------------------ Auswahl
    def recipients(self) -> list[str]:
        names = [r.name for r in self.profile.empfaenger if r.name]
        return names + ["?"] if len(names) > 1 or not names else names

    def known_folders(self) -> list[str]:
        out: set[str] = set()
        for r in self.profile.empfaenger:
            if r.ablage:
                out.update(self.router.known(Path(r.ablage)))
        return sorted(out, key=str.casefold)

    def collect(self, path: str | Path, recursive: bool = False) -> list[Path]:
        path = Path(path)
        self.input_dir = path if path.is_dir() else path.parent
        roots = [Path(x).resolve() for x in self.router.roots()]
        pdfs = [p for p in cli.collect_pdfs(path, recursive)
                if not any(rt in p.resolve().parents for rt in roots)]
        return sorted(pdfs, key=natural_key)

    # ------------------------------------------------------------ Erkennen
    def local_path(self, pdf: Path) -> Path:
        """Datei zum Lesen (lokale Kopie bei Netzlaufwerk)."""
        return self.local.get(pdf)

    def analyze_pdf(self, pdf: Path, progress=None) -> list[Doc]:
        """Eine Datei lesen und Dokumente vorschlagen (haengt sie noch nicht an).

        progress(seite, seiten) nach jeder gelesenen Seite.
        """
        pages = read_pdf(self.local_path(pdf), self.settings, use_ocr=self.use_ocr, progress=progress)
        self.pages[pdf] = pages
        out = []
        for i, seg in enumerate(propose_segments(pages, self.settings.eigene_namen), 1):
            r = self._analyze(pages, seg, i)
            out.append(self._doc_from_row([Part(pdf, seg.page_from, seg.page_to)], r))
        return out

    def add(self, docs: list[Doc]) -> None:
        self.docs.extend(docs)
        self.replan()

    def known_files(self) -> set[Path]:
        """Dateien, die schon in der Liste sind (oder gelesen wurden)."""
        return set(self.pages) | {p.pdf for d in self.docs for p in d.parts}

    def insert_sorted(self, docs: list[Doc]) -> int:
        """Nachtraeglich erkannte Dokumente nach Dateinamen einreihen. Liefert die Position des ersten."""
        if not docs:
            return len(self.docs)
        key = natural_key(docs[0].parts[0].pdf)
        pos = len(self.docs)
        for i, d in enumerate(self.docs):
            if natural_key(d.parts[0].pdf) > key:
                pos = i
                break
        self.docs[pos:pos] = docs
        self.replan()
        return pos

    def analyze(self, pdfs: list[Path], progress=None) -> None:
        for k, pdf in enumerate(pdfs, 1):
            try:
                self.add(self.analyze_pdf(pdf))
            except PdfProblem as e:
                self.errors.append((pdf, str(e)))
            if progress:
                progress(k, len(pdfs), pdf)

    def _analyze(self, pages: list[PageContent], seg: Segment, nr: int) -> dict:
        return cli.analyze_segment(pages, seg, nr, self.settings, [], self.categories,
                                   self.ki if self.ki.active else None, self.doctypes, None, self.aliases,
                                   self.router, planned=False)

    def _analyze_parts(self, parts: list[Part]) -> dict:
        """Neu erkennen fuer beliebige Teile (Seiten werden fortlaufend nummeriert)."""
        virt, n = [], 0
        for p in parts:
            if p.pdf not in self.pages:               # z. B. nach Profilwechsel: Datei noch einmal lesen
                self.pages[p.pdf] = read_pdf(self.local_path(p.pdf), self.settings, use_ocr=self.use_ocr)
            for no in range(p.page_from, p.page_to + 1):
                n += 1
                src = self.pages[p.pdf][no - 1]
                virt.append(PageContent(n, src.text, src.method))
        return self._analyze(virt, Segment(1, n, 1.0, ["von Hand"]), 1)

    def _doc_from_row(self, parts: list[Part], r: dict) -> Doc:
        single = self.profile.empfaenger[0].name if len(self.profile.empfaenger) == 1 else ""
        values, conf = row_values(r, self.settings, single)
        return Doc(parts, values, dict(values), conf, r)

    # ------------------------------------------------------------ Ziel berechnen
    def replan(self) -> None:
        """Ziele aller noch offenen Dokumente neu berechnen (eindeutige Namen in Listen-Reihenfolge)."""
        self.router.reset_planners()
        for d in self.docs:
            if not d.filed:
                self._plan(d)

    def _plan(self, d: Doc) -> None:
        v = d.values
        route = self.router.route_for(v.get("Empfaenger", ""))
        spec = self.doctypes.get(v.get("Typ", ""), {})
        supplier = v.get("Lieferant", "").strip()
        values = build_values(
            supplier=supplier or "Unbekannt", doctype=spec.get("ordner") or v.get("Typ", ""),
            number=v.get("Nummer", ""), date_iso=_iso(v.get("Datum", "")), date_display=v.get("Datum", ""),
            service=v.get("Leistung", ""), category=v.get("Leistungsart", ""),
            service_date=v.get("Leistungsdatum", ""), amount=v.get("Betrag", ""), currency=v.get("Waehrung", ""))
        t = make_target(values, self.settings, spec)
        if not supplier and route.unknown_root:
            t.folder, t.type_part = [], None
            d.root, planner = route.unknown_root, route.unknown_planner
        else:
            d.root, planner = route.root, route.planner
        d.target = planner.reserve(t) if planner else t

    def target_text(self, d: Doc) -> str:
        if not d.target:
            return ""
        if not d.root:
            return d.target.relative()
        return str(Path(d.root).joinpath(*d.target.folder, d.target.filename))

    # ------------------------------------------------------------ Bearbeiten
    def doctype_names(self) -> list[str]:
        return sorted(self.doctypes, key=str.casefold)

    def category_names(self) -> list[str]:
        return sorted(self.categories, key=str.casefold)

    # ------------------------------------------------------------ Rueckgaengig (alle Aktionen)
    UNDO_FILES = ("gelernt.json", "lieferanten.json", "tabellen_vorlagen.json", "dokumenttypen.json")
    UNDO_MAX = 100

    @staticmethod
    def _snap(d: Doc) -> Doc:
        c = copy.copy(d)
        c.values, c.detected, c.confidence = dict(d.values), dict(d.detected), dict(d.confidence)
        c.parts = [Part(p.pdf, p.page_from, p.page_to) for p in d.parts]
        c.tables = {k: copy.deepcopy(t) for k, t in d.tables.items()}
        return c

    def checkpoint(self, label: str, kind: str = "zustand") -> None:
        """Zustand vor einer Aktion merken (Liste, Werte, Positionen, gelernte Dateien)."""
        from app.settings import data_dir
        files = {}
        for name in self.UNDO_FILES:
            p = data_dir() / name
            try:
                files[name] = p.read_text(encoding="utf-8") if p.exists() else None
            except OSError:
                pass
        self.undo_stack.append({"label": label, "kind": kind, "docs": [self._snap(d) for d in self.docs],
                                "files": files, "protocol": None})
        del self.undo_stack[:-self.UNDO_MAX]

    def undo_label(self) -> str:
        return self.undo_stack[-1]["label"] if self.undo_stack else ""

    def undo(self, ask=None) -> list[str]:
        """Letzte Aktion rueckgaengig machen. Beim Ablegen: Dateien loeschen, Originale zurueckholen."""
        from app.settings import data_dir
        if not self.undo_stack:
            return ["Nichts rückgängig zu machen."]
        e = self.undo_stack.pop()
        msgs = [f"Rückgängig: {e['label']}"]
        still_filed: dict[int, Doc] = {}
        if e["kind"] == "ablage":
            if e["protocol"] and Path(e["protocol"]).exists():
                msgs += undo(Path(e["protocol"]), ask=ask)
            # was nicht zurueckgenommen werden konnte (z. B. Datei geoeffnet), bleibt abgelegt
            still_filed = {d.uid: d for d in self.docs if d.filed and d.path and d.path.exists()}
            self.last_protocol = next((x["protocol"] for x in reversed(self.undo_stack)
                                       if x["kind"] == "ablage" and x["protocol"]), None)
        else:
            for name, content in e["files"].items():
                p = data_dir() / name
                try:
                    cur = p.read_text(encoding="utf-8") if p.exists() else None
                    if cur != content:
                        if content is None:
                            p.unlink()
                        else:
                            p.write_text(content, encoding="utf-8")
                except OSError:
                    pass
            self.doctypes = load_doctypes()
            self.supplier_settings = load_supplier_settings()
            self.aliases = supplier_aliases(self.supplier_settings)
        self.docs = [still_filed.get(d.uid) or self._snap(d) for d in e["docs"]]
        from app.storage.naming import FS
        FS.clear()
        self.replan()
        return msgs

    def set_checked(self, i: int, on: bool) -> None:
        d = self.docs[i]
        if d.filed or d.checked == on:
            return
        self.checkpoint("Abhaken" if on else "Haken entfernen")
        d.checked = on

    def set_value(self, i: int, key: str, value: str) -> None:
        d = self.docs[i]
        if d.filed or d.values.get(key, "") == value.strip():
            return
        self.checkpoint(f"{key} ändern")
        if key == "Typ" and value.strip() and value.strip() not in self.doctypes:
            from app.recognition.doctype import add_doctype
            if add_doctype(value):                     # neuer Typ: dauerhaft in dokumenttypen.json
                self.learned.append(f"neuer Dokumenttyp '{value.strip()}' angelegt (dokumenttypen.json)")
            self.doctypes = load_doctypes()
        d.values[key] = value.strip()
        self.replan()

    def merge_with_previous(self, i: int) -> None:
        """Dokument i an das vorherige anhaengen (auch aus einer anderen Datei)."""
        if i <= 0 or i >= len(self.docs):
            raise IndexError(i)
        prev, cur = self.docs[i - 1], self.docs[i]
        if prev.filed or cur.filed:
            raise ValueError("abgelegte Dokumente koennen nicht mehr zusammengefuehrt werden")
        self.checkpoint("Zusammenführen")
        for p in cur.parts:
            last = prev.parts[-1]
            if last.pdf == p.pdf and last.page_to + 1 == p.page_from:
                last.page_to = p.page_to                       # angrenzende Seiten derselben Datei
            else:
                prev.parts.append(Part(p.pdf, p.page_from, p.page_to))
        prev.checked = False
        prev.tables.update(cur.tables)
        del self.docs[i]
        self.replan()

    def move(self, i: int, j: int) -> int:
        """Dokument i an Position j verschieben (manuelle Reihenfolge). Liefert die neue Position."""
        if not (0 <= i < len(self.docs)):
            raise IndexError(i)
        j = max(0, min(j, len(self.docs) - 1))
        if i != j:
            self.checkpoint("Verschieben")
        d = self.docs.pop(i)
        self.docs.insert(j, d)
        self.replan()
        return j

    def move_file(self, i: int, step: int) -> int:
        """Alle Dokumente der Datei von Dokument i als Block um eine Datei nach oben (-1) oder unten (+1).

        Liefert die neue Position von Dokument i.
        """
        pdf = self.docs[i].parts[0].pdf
        block = [k for k, d in enumerate(self.docs) if d.parts[0].pdf == pdf]
        a, b = block[0], block[-1]
        if block == list(range(a, b + 1)) and (step < 0 < a or step > 0 and b < len(self.docs) - 1):
            self.checkpoint("Datei verschieben")
        if block != list(range(a, b + 1)):           # Datei nicht zusammenhaengend: nur dieses Dokument
            return self.move(i, i + step)
        docs = self.docs
        if step < 0 and a > 0:
            other = docs[a - 1].parts[0].pdf
            c = a - 1
            while c > 0 and docs[c - 1].parts[0].pdf == other:
                c -= 1
            self.docs = docs[:c] + docs[a:b + 1] + docs[c:a] + docs[b + 1:]
            new = c + (i - a)
        elif step > 0 and b < len(docs) - 1:
            other = docs[b + 1].parts[0].pdf
            c = b + 1
            while c < len(docs) - 1 and docs[c + 1].parts[0].pdf == other:
                c += 1
            self.docs = docs[:a] + docs[b + 1:c + 1] + docs[a:b + 1] + docs[c + 1:]
            new = a + (c - b) + (i - a)
        else:
            return i
        self.replan()
        return new

    def split(self, i: int, at: int) -> None:
        """Dokument i vor seiner Seite Nr. at (0-basiert innerhalb des Dokuments) trennen.

        Der hintere Teil wird neu erkannt; der vordere behaelt seine (evtl. korrigierten) Werte.
        """
        d = self.docs[i]
        pages = d.pages
        if d.filed or not 0 < at < len(pages):
            raise ValueError("Trennen nur innerhalb eines offenen Dokuments")
        front, back = self._parts_of(pages[:at]), self._parts_of(pages[at:])
        new = self._doc_from_row(back, self._analyze_parts(back))     # zuerst: scheitert das, bleibt alles
        self.checkpoint("Trennen")
        d.parts = front
        d.checked = False
        for key in pages[at:]:
            if key in d.tables:
                new.tables[key] = d.tables.pop(key)
        self.docs.insert(i + 1, new)
        self.replan()

    @staticmethod
    def _parts_of(pages: list[tuple[Path, int]]) -> list[Part]:
        out: list[Part] = []
        for pdf, no in pages:
            if out and out[-1].pdf == pdf and out[-1].page_to + 1 == no:
                out[-1].page_to = no
            else:
                out.append(Part(pdf, no, no))
        return out

    def reanalyze(self, i: int) -> None:
        """Werte des Dokuments aus dem Text neu erkennen (verwirft Korrekturen)."""
        d = self.docs[i]
        new = self._doc_from_row(d.parts, self._analyze_parts(d.parts))
        self.checkpoint("Neu erkennen")
        new.tables = d.tables
        new.uid = d.uid
        self.docs[i] = new
        self.replan()

    # ------------------------------------------------------------ Positionen
    def words_for(self, pdf: Path, page_no: int) -> list:
        """Woerter mit Lage einer Seite (zwischengespeichert; bei Scans per Texterkennung)."""
        from app.pdf.tables import page_words
        key = (pdf, page_no)
        if key not in self._words:
            self._words[key] = page_words(self.local_path(pdf), page_no, self.settings, self.use_ocr)
        return self._words[key]

    def _slip_only(self, pdf: Path, no: int) -> bool:
        """Reine Zahlschein-Seite: dort gibt es keine Positionen (Betragsfelder sind keine Tabelle)."""
        from app.recognition.pagetypes import is_payment_slip_only
        pages = self.pages.get(pdf)
        return bool(pages) and len(pages) >= no and is_payment_slip_only(pages[no - 1].text)

    def positions_for(self, d: Doc) -> list[tuple[Path, int, object]]:
        """Positionstabellen aller Seiten des Dokuments in der aktuellen Fassung.

        In der Oberflaeche bearbeitete Tabellen (Bereich, Spalten, Rollen, Zellen) gehen vor; sonst die
        Vorlage des aktuell gewaehlten Lieferanten, sonst die automatische Erkennung.
        """
        from app.pdf.tables import table_for
        out = []
        for pdf, no in d.pages:
            if (pdf, no) in d.tables and d.tables[(pdf, no)] is None:
                continue                                   # "keine Tabelle auf dieser Seite"
            t = d.tables.get((pdf, no))
            if t is None:
                if self._slip_only(pdf, no):
                    continue
                t = table_for(self.words_for(pdf, no), d.values.get("Lieferant", ""))
            if t is not None and t.rows:
                out.append((pdf, no, t))
        return out

    def all_positions(self, d: Doc, only_loaded: bool = False) -> tuple[list[str], list[list[str]], list[str]]:
        """Alle Positionen des Dokuments als eine Tabelle: (Spalten, Zeilen, Hinweise je Seite).

        Spalten werden ueber die Rolle bzw. den Spaltenkopf zusammengefuehrt; vorne steht die Seite.
        only_loaded: Seiten, deren Woerter noch nicht gelesen sind, auslassen (Oberflaeche, Scans).
        """
        from app.pdf.tables import table_for
        cols: list[str] = []
        rows: list[dict] = []
        notes: list[str] = []
        for k, (pdf, no) in enumerate(d.pages, 1):
            if (pdf, no) in d.tables and d.tables[(pdf, no)] is None:
                notes.append(f"S.{k}: ausgeschlossen")
                continue
            t = d.tables.get((pdf, no))
            if t is None and self._slip_only(pdf, no):
                notes.append(f"S.{k}: Zahlschein")
                continue
            if t is None:
                if only_loaded and (pdf, no) not in self._words:
                    notes.append(f"S.{k}: wird gelesen …")
                    continue
                t = table_for(self.words_for(pdf, no), d.values.get("Lieferant", ""))
            if not t or not t.rows:
                notes.append(f"S.{k}: keine Tabelle")
                continue
            notes.append(f"S.{k}: {len(t.rows)} Zeilen ({t.source})")
            head = t.output_header()
            head = [h or f"Spalte {i + 1}" for i, h in enumerate(head)]
            for h in head:
                if h not in cols:
                    cols.append(h)
            for r in t.output_rows(with_header=False):
                rows.append({"Seite": str(k), **dict(zip(head, r))})
        out_cols = ["Seite"] + cols
        return out_cols, [[r.get(c, "") for c in out_cols] for r in rows], notes

    @staticmethod
    def positions_sum(cols: list[str], rows: list[list[str]]) -> float | None:
        """Summe der Betrag-Spalte (Rolle 'Betrag', sonst Kopf mit Betrag/Total/Preis in)."""
        from app.recognition.fields import parse_amount
        idx = next((i for i, c in enumerate(cols) if c == "Betrag"), None)
        if idx is None:
            idx = next((i for i, c in enumerate(cols) if re.search(r"betrag|total|preis in", c, re.I)), None)
        if idx is None:
            return None
        vals = [parse_amount(re.sub(r"[^\d.,'’-]", "", r[idx])) for r in rows if r[idx].strip()]
        vals = [v for v in vals if v is not None]
        return float(sum(vals)) if vals else None

    # ------------------------------------------------------------ Ablegen
    def file(self, indices: list[int] | None = None, archive: bool = True) -> list[str]:
        """Dokumente ablegen (Standard: alle abgehakten). Danach vollstaendig abgelegte Originale archivieren."""
        todo = [i for i in (indices if indices is not None else range(len(self.docs)))
                if (indices is not None or self.docs[i].checked) and not self.docs[i].filed]
        if not todo:
            return ["Nichts abzulegen (Dokumente zuerst abhaken)."]
        msgs = []
        missing = {r.ablage for r in self.profile.empfaenger if r.ablage and not Path(r.ablage).is_dir()}
        self.checkpoint("Ablegen", kind="ablage")
        writer = Writer(local=self.local_path)
        for i in todo:
            d = self.docs[i]
            if not d.root or not d.target:
                d.status, d.message = "Fehler", "keine Ablage fuer diesen Empfaenger eingestellt"
                continue
            if str(d.root) in missing:
                d.status, d.message = "Fehler", f"Ablage gibt es nicht: {d.root}"
                continue
            res = writer.file_parts([(p.pdf, p.page_from, p.page_to) for p in d.parts],
                                    d.target.folder, d.target.filename, root=d.root)
            d.status, d.path, d.message = res.status, res.path, res.message
            if res.status == "abgelegt":
                if self.settings.metadaten_xml:
                    d.xml = writer.write_metadata(
                        res.path, d.parts[0].pdf, f"{d.parts[0].page_from}-{d.parts[0].page_to}",
                        values=d.values, detected=d.detected, confidence=d.confidence, row=d.row,
                        parts=[(p.pdf, p.page_from, p.page_to, writer._sha_of(p.pdf)) for p in d.parts],
                        tables=self.positions_for(d), profile=self.profile.name,
                        target_root=d.root, target_folder=d.target.folder)
        for i in todo:
            d = self.docs[i]
            msgs.append(f"{d.label}: {d.status}" + (f" ({d.message})" if d.message else "")
                        + (f" -> {d.path}" if d.path else ""))
        if archive:
            msgs += self._archive(writer)
        if writer.protocol.exists():
            self.last_protocol = writer.protocol
            self.undo_stack[-1]["protocol"] = writer.protocol
        from app.storage.naming import FS
        FS.clear()                                     # neue Ordner/Dateien in der Ablage
        self.replan()
        return msgs

    def learn_doc(self, i: int) -> list[str]:
        """Korrekturen dieses Dokuments merken (gelernt.json, lieferanten.json).

        Danach erkennt 'Neu erkennen' (und jede spaetere Erkennung) diese Werte selbst.
        """
        from app.recognition.learned import learn
        d = self.docs[i]
        self.checkpoint("Korrekturen lernen")
        msgs = learn(d.values, d.detected, d.row, d.row.get("text", ""))
        self.supplier_settings = load_supplier_settings()
        self.aliases = supplier_aliases(self.supplier_settings)
        return msgs

    def archive_root(self) -> Path | None:
        if self.profile.archiv:
            return Path(self.profile.archiv)
        return self.input_dir / "_Archiv" if self.input_dir else None

    def _archive(self, writer: Writer) -> list[str]:
        root = self.archive_root()
        if root is None:
            return []
        msgs = []
        for pdf in list(self.pages):
            docs = [d for d in self.docs if any(p.pdf == pdf for p in d.parts)]
            if not pdf.exists() or not docs or not all(d.filed for d in docs):
                continue
            res = writer.archive(pdf, root)
            msgs.append(f"Original {pdf.name}: {res.status}" + (f" -> {res.path}" if res.path else "")
                        + (f" ({res.message})" if res.message else ""))
        return msgs

    def undo_last(self, ask=None) -> list[str]:
        """Letztes Ablegen rueckgaengig machen (samt allem, was danach geaendert wurde)."""
        if not any(e["kind"] == "ablage" for e in self.undo_stack):
            return ["In dieser Sitzung wurde noch nichts abgelegt."]
        msgs: list[str] = []
        while self.undo_stack:
            kind = self.undo_stack[-1]["kind"]
            msgs += self.undo(ask=ask)
            if kind == "ablage":
                break
        return msgs


# ---------------------------------------------------------------- Wert aus markiertem PDF-Bereich
def normalize_value(key: str, text: str) -> str:
    """Markierten Text passend zum Feld aufbereiten (Datum jjjj.mm.tt, Betrag 1234.50, ...)."""
    from app.recognition.fields import _range_from_line, dates_in_line, format_date, parse_amount
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""
    if key == "Datum":
        d = dates_in_line(text)
        return format_date(d[0][1]) if d else text
    if key == "Leistungsdatum":
        r = _range_from_line(text)
        if r:
            a, b = r
            return format_date(f"{a}/{b}" if b else a)
        return text
    if key == "Betrag":
        nums = [m.group(0) for m in re.finditer(r"-?\d[\d'’ ]*(?:[.,]\d{1,2})?", text)]
        vals = [v for v in (parse_amount(n.strip()) for n in nums) if v is not None]
        return f"{vals[-1]:.2f}" if vals else text
    if key == "Waehrung":
        m = re.search(r"\b(CHF|EUR|USD|GBP|Fr\.?|SFr\.?)", text, re.I)
        if m:
            c = m.group(1).upper().rstrip(".")
            return "CHF" if c in ("FR", "SFR") else c
        return text
    if key == "Nummer":
        if ":" in text:
            text = text.rsplit(":", 1)[1].strip() or text
        toks = text.split()
        k = next((i for i, t in enumerate(toks) if re.search(r"\d", t)), None)
        return " ".join(toks[k:]) if k else text          # 'Rechnung Nr. 4711' -> '4711'
    return text
