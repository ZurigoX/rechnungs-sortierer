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
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app import cli
from app.pdf.reader import PageContent, PdfProblem, read_pdf
from app.pdf.splitter import Segment, propose_segments
from app.profiles import apply_profile_names, resolve_profile
from app.recognition.category import load_categories
from app.recognition.doctype import load_doctypes
from app.settings import Settings
from app.storage.folders import load_supplier_settings, remember_alias, supplier_aliases
from app.storage.metadata import row_values
from app.storage.naming import Target, build_values, make_target, supplier_folder_name
from app.storage.writer import Writer, undo

from app import debuglog


def _is_abs(place: str) -> bool:
    from pathlib import PureWindowsPath
    return Path(place).is_absolute() or PureWindowsPath(place).is_absolute() or place.startswith("\\\\")


FIELDS = ["Empfaenger", "Lieferant", "Typ", "Leistungsart", "Leistung", "Zusatz", "Nummer", "Datum", "Leistungsdatum",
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
        from app.formats import display_name, keeps_original
        if keeps_original(self.pdf):                     # Original (Mail, Office, Bild ...): ganze Datei
            return display_name(self.pdf)
        pages = f"S.{self.page_from}" if self.page_from == self.page_to else f"S.{self.page_from}-{self.page_to}"
        return f"{display_name(self.pdf)} {pages}"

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
    picks: dict = field(default_factory=dict)    # {Feld: (pdf, seite, Bereich)} - im PDF markiert (zum Lernen)
    uid: int = field(default_factory=lambda: next(_UID))   # bleibt bei Kopien fuer Rueckgaengig gleich
    learned_sig: str = ""          # Stand der Werte beim letzten Lernen (nicht doppelt lernen)
    tax_path: Path | None = None   # Kopie im Steuerordner (Steuerunterlage)
    stamp_pos: str = ""            # Ort des Bezahlt-Stempels ('' = Einstellung; Ecke oder 'x,y' aus der Vorschau)
    copy_dir: str = ""             # zweiter Ort nur fuer dieses Dokument ('' = keiner bzw. der gelernte)
    copy_off: bool = False         # bewusst keine Kopie (auch wenn fuer Lieferant/Typ ein zweiter Ort gelernt ist)
    place_dir: str = ""            # Ablageort nur fuer dieses Dokument (voller Pfad; '' = gelernt bzw. Vorlage)
    tax_dir_override: str = ""     # Steuerordner nur fuer dieses Dokument ('' = wie im Profil)
    copy_path: Path | None = None  # die Kopie am zweiten Ort (nach dem Ablegen)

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
        return [k for k in FIELDS + ["Steuer", "Bezahlt"] if self.values.get(k, "") != self.detected.get(k, "")]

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


def row_ready(d) -> bool:
    """Ist das Erkennungs-Ergebnis da (ohne es jetzt zu berechnen)?"""
    return not isinstance(d.row, LazyRow) or d.row.loaded


class LazyRow(dict):
    """Erkennungs-Ergebnis, das erst bei Bedarf berechnet wird (wiederhergestellte Liste: schneller Start).

    Wird nur fuer Vorschlaege, XML und Lernen gebraucht; die Werte selbst sind gespeichert.
    """

    def __init__(self, loader):
        super().__init__()
        self._loader, self._loaded = loader, False
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._loaded

    def _load(self) -> None:
        """Berechnen (einmal; auch aus einem Hintergrund-Thread - die Oberflaeche wartet nicht darauf)."""
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                super().update(self._loader())
            except Exception:                       # z. B. Datei inzwischen weg: ohne Vorschlaege weiter
                pass
            self._loaded = True

    def __getitem__(self, k):
        self._load()
        return super().__getitem__(k)

    def get(self, k, default=None):
        self._load()
        return super().get(k, default)

    def __contains__(self, k):
        self._load()
        return super().__contains__(k)

    def __iter__(self):
        self._load()
        return super().__iter__()

    def __len__(self):
        self._load()
        return super().__len__()

    def keys(self):
        self._load()
        return super().keys()

    def items(self):
        self._load()
        return super().items()

    def values(self):
        self._load()
        return super().values()


class Session:
    def __init__(self, settings: Settings | None = None, profile: str | None = None,
                 ablage: str | Path | None = None, use_ocr: bool = True, ki_mode: str | None = None):
        self.settings = settings or Settings.load()
        self.profile = resolve_profile(self.settings, profile)
        if ablage:
            for r in self.profile.empfaenger:
                r.ablage = str(ablage)
        apply_profile_names(self.settings, self.profile)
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
        self._sizes: dict[tuple[Path, int], tuple[float, float]] = {}
        self._logos: dict[tuple[Path, int, bool], list] = {}
        self.release_hooks: list = []               # Oberflaeche: offene Vorschau-Dateien schliessen
        from app.pdf.localcache import LocalCopies
        self.local = LocalCopies()                  # Netzlaufwerk: einmal lokal kopieren
        self.local.cleanup()
        self.undo_stack: list[dict] = []            # Rueckgaengig fuer alle Aktionen der Sitzung
        self.collect_note = ""                      # warum (nichts) erkannt wird - fuer die Meldung
        self._stamps: dict = {}                      # Datei -> (Groesse, Zeit), beim Lesen erfasst (Speichern)
        self.auto_learned: list[str] = []           # beim Ablegen automatisch Gelerntes (Meldungen)
        self.last_calc = ""                         # letzte Rechnung im Betrag (fuer die Meldung)
        self.ki_learned: list[str] = []             # 'Logo fuer X gelernt (KI-Bild und Regeln einig)'
        self._restored_files: set[Path] = set()     # aus der gespeicherten Liste (schon erledigt/bekannt)
        self._forgotten: set[Path] = set()          # abgelegt und aus dem Eingang verschwunden: wieder 'neu'
        self._rot: dict[Path, dict[int, int]] = {}  # quer/kopfueber gescannt: Seite -> Drehung (Grad)
        self.filed_docs: list[Doc] = []             # abgelegt und aus der Liste genommen (Oberflaeche)
        self.not_ready: dict[Path, tuple | None] = {}  # ohne Seiten gelesen (noch geschrieben?): Datei -> Stand
        # Ausblenden / Loeschen (je Profil, mit der Liste gespeichert; 'Neu einlesen' holt Ausgeblendetes zurueck)
        self.hidden_files: set[Path] = set()        # ganze Dateien ausgeblendet
        self.hidden_pages: set[tuple[Path, int]] = set()   # einzelne Seiten (auch ganze Dokumente) ausgeblendet
        self.delete_files: set[Path] = set()        # beim Ablegen in den Papierkorb
        self.delete_pages: dict[tuple[Path, int], str] = {}  # beim Archivieren aus dem Original; -> Dokument

    # ------------------------------------------------------------ Auswahl
    def recipients(self) -> list[str]:
        names = [r.name for r in self.profile.empfaenger if r.name]
        return names + ["?"] if len(names) > 1 or not names else names

    def known_folders_cached(self) -> list[str] | None:
        """Lieferanten fuer die Auswahl, ohne das Laufwerk zu lesen (None = Ablagen noch nicht gelesen)."""
        out: set[str] = set()
        for r in self.profile.empfaenger:
            if r.ablage:
                names = self.router.known_cached(Path(r.ablage))
                if names is None:
                    return None
                out.update(names)
        return sorted(out | set(self.router.registered()), key=str.casefold)

    def known_folders(self) -> list[str]:
        """Lieferanten fuer die Auswahl: Ordner der Ablagen + eingetragene (lieferanten.json)."""
        out: set[str] = set()
        for r in self.profile.empfaenger:
            if r.ablage:
                out.update(self.router.known(Path(r.ablage)))
        out.update(self.router.registered())
        return sorted(out, key=str.casefold)

    def reload_lists(self) -> None:
        """Listen neu laden (nach 'Listen bearbeiten' oder einem neuen Eintrag)."""
        from app.storage.naming import FS
        self.categories = load_categories()
        self.doctypes = load_doctypes()
        self.supplier_settings = load_supplier_settings()
        self.aliases = supplier_aliases(self.supplier_settings)
        type_folders = sorted({spec.get("ordner") or n for n, spec in self.doctypes.items()})
        self.router.type_folders, self.router.supplier_settings = type_folders, self.supplier_settings
        self.router._known.clear()
        FS.clear()
        self.replan()

    def reanalyze_untouched(self, checkpoint: bool = True, progress=None) -> int:
        """Offene Dokumente ohne eigene Korrekturen mit den aktuellen Regeln neu erkennen. Liefert die Anzahl.

        checkpoint=False: gehoert zur Regel-Aenderung davor (ein Rueckgaengig nimmt beides zurueck).
        progress(k, n, label) -> False bricht ab; bereits neu erkannte Dokumente bleiben neu erkannt.
        """
        todo = [i for i, d in enumerate(self.docs) if not d.filed and not d.changed()]
        if not todo:
            return 0
        if checkpoint:
            self.checkpoint("Neu erkennen (geänderte Regeln)")
        done = 0
        for k, i in enumerate(todo):
            d = self.docs[i]
            if progress and progress(k, len(todo), d.label) is False:
                break
            done += 1
            new = self._doc_from_row(d.parts, self._analyze_parts(d.parts))
            new.tables, new.uid, new.checked = d.tables, d.uid, d.checked
            self.docs[i] = new
        self.replan()
        return done

    def collect(self, path: str | Path, recursive: bool = False) -> list[Path]:
        with debuglog.timed('Eingang lesen', pfad=path):
            from app import fscache
            fscache.forget()                         # neuer Durchgang: aktuelle Dateiangaben
            path = Path(path)
            self.input_dir = path if path.is_dir() else path.parent
            pdfs, skipped, hit = cli.skip_filed(cli.collect_pdfs(path, recursive), path, self.router.roots())
            self.collect_note = cli.describe_empty(self.input_dir, skipped, hit) if not pdfs else (
                f"{len(skipped)} Datei(en) übersprungen (liegen in Ablage/Unbekannt: "
                f"{', '.join(str(r) for r in hit)})" if skipped else "")
            return sorted(pdfs, key=natural_key)

    # ------------------------------------------------------------ Erkennen
    def doc_files(self, i: int) -> list[Path]:
        """Dateien eines Dokuments fuer 'Pfad kopieren'/'Oeffnen': abgelegt -> die abgelegte Datei,
        sonst die Originale im Eingang (ohne Doppelte, nur vorhandene)."""
        d = self.docs[i]
        if d.filed and d.path and Path(d.path).exists():
            return [Path(d.path)]
        out: list[Path] = []
        for p in d.parts:
            if Path(p.pdf) not in out and Path(p.pdf).exists():
                out.append(Path(p.pdf))
        return out

    @property
    def xml_on(self) -> bool:
        return self.profile.xml_on(self.settings)

    def set_xml(self, on: bool) -> None:
        """XML neben PDF ein/aus - im aktiven Profil (wenn es eines gibt), sonst allgemein. Wird gespeichert."""
        from app.profiles import load_profiles, save_profile
        st = Settings.load()
        profiles = load_profiles(st)
        if self.profile.name and self.profile.name in profiles:
            p = profiles[self.profile.name]
            p.metadaten_xml = on
            save_profile(st, p)
            self.profile.metadaten_xml = on
        else:
            st.metadaten_xml = on
            self.settings.metadaten_xml = on
        st.save()

    def local_path(self, pdf: Path) -> Path:
        """PDF zum Lesen und Anzeigen (lokale Kopie bei Netzlaufwerk; andere Dateitypen: Vorschau-PDF;
        quer/kopfueber gescannte Seiten aufrecht gedreht)."""
        base = self._unrotated_path(pdf)
        rots = self._rot.get(Path(pdf))
        if rots:
            from app.pdf.rotate import rotated_copy
            try:
                return rotated_copy(base, rots)
            except Exception:
                return base
        return base

    def _unrotated_path(self, pdf: Path) -> Path:
        from app.formats import preview_pdf
        return preview_pdf(self.local.get(pdf))

    def rotations(self, pdf: Path) -> dict[int, int]:
        """Seiten dieser Datei, die beim Lesen gedreht wurden {Seite: Grad}."""
        return dict(self._rot.get(Path(pdf), {}))

    @staticmethod
    def _turn_words(words, delta: int, w: float, h: float) -> list:
        """Woerter einer Seite (Breite w, Hoehe h) mit der Seite um delta Grad im Uhrzeigersinn drehen."""
        from app.pdf.tables import Word
        out = []
        for x in words:
            if delta == 90:
                out.append(Word(h - x.y1, x.x0, h - x.y0, x.x1, x.text))
            elif delta == 270:
                out.append(Word(x.y0, w - x.x1, x.y1, w - x.x0, x.text))
            elif delta == 180:
                out.append(Word(w - x.x1, h - x.y1, w - x.x0, h - x.y0, x.text))
            else:
                out.append(x)
        return out

    def _apply_rotation(self, pdf: Path, no: int, deg: int) -> None:
        """Seite no der Datei auf deg Grad (gegenueber dem Original) drehen: Vorschau/Ablage ueber die gedrehte
        Kopie; gemerkte Woerter (Scans) werden mitgedreht, damit Markieren und Positionen stimmen."""
        import pymupdf
        from app.pdf import pagecache
        pdf = Path(pdf)
        cur = self._rot.get(pdf, {}).get(no, 0)
        deg %= 360
        delta = (deg - cur) % 360
        if not delta:
            return
        with pymupdf.open(str(self.local_path(pdf))) as doc:      # Groesse so, wie die Seite jetzt steht
            r = doc[no - 1].rect
        key = (pdf, no)
        words = self._words.get(key)
        if words is None:
            words = pagecache.load_words(pdf, no, self.settings, self.use_ocr)
        rots = dict(self._rot.get(pdf, {}))
        if deg:
            rots[no] = deg
        else:
            rots.pop(no, None)
        if rots:
            self._rot[pdf] = rots
        else:
            self._rot.pop(pdf, None)
        for cache in (self._sizes,):
            cache.pop(key, None)
        pages = self.pages.get(pdf)
        if pages and len(pages) >= no:
            pages[no - 1].rotate = deg
            pagecache.save_pages(pdf, self.settings, self.use_ocr, pages)
        if words is not None:
            turned = self._turn_words(words, delta, r.width, r.height)
            self._words[key] = turned
            if pages and len(pages) >= no and pages[no - 1].words is not None:
                pages[no - 1].words = turned
            if self.needs_ocr_words(pdf, no):
                pagecache.save_words(pdf, no, self.settings, self.use_ocr, turned)
        else:
            self._words.pop(key, None)

    def rotate(self, i: int, delta: int, page: int | None = None) -> list[str]:
        """Seite (page = Index im Dokument) bzw. ganzes Dokument (page=None) um delta Grad im Uhrzeigersinn
        drehen (90, 180, 270). Das Original bleibt; Vorschau und abgelegte Datei sind gedreht. Strg+Z."""
        from app.formats import keeps_original
        d = self.docs[i]
        if d.filed:
            raise ValueError("Abgelegte Dokumente lassen sich nicht mehr drehen (zuerst Rückgängig)")
        pages = list(d.pages) if page is None else [d.pages[min(max(page, 0), len(d.pages) - 1)]]
        pages = [(f, n) for f, n in pages if not keeps_original(f)]
        if not pages:
            raise ValueError("Nur PDF-Seiten lassen sich drehen (Mail, Office, Bild: Original bleibt)")
        delta %= 360
        self.checkpoint("Seite drehen" if len(pages) == 1 else "Dokument drehen")
        for f, n in pages:
            self._apply_rotation(f, n, self._rot.get(Path(f), {}).get(n, 0) + delta)
            d.tables.pop((f, n), None)                    # Spaltenlinien gelten fuer die alte Lage
        what = f"Seite {pages[0][1]}" if len(pages) == 1 else f"{len(pages)} Seiten"
        return [f"{what} von {d.label} um {delta}° gedreht."]

    def _note_rotations(self, pdf: Path, pages) -> None:
        rots = {p.number: p.rotate for p in pages if getattr(p, "rotate", 0)}
        if rots:
            self._rot[Path(pdf)] = rots
        else:
            self._rot.pop(Path(pdf), None)

    def analyze_pdf(self, pdf: Path, progress=None, status=None) -> list[Doc]:
        """Eine Datei lesen und Dokumente vorschlagen (haengt sie noch nicht an).

        progress(seite, seiten) nach jeder gelesenen Seite; status(text) vor jedem erkannten Dokument
        (nach der Texterkennung, damit die Anzeige nicht auf 'Seite 62 von 62' stehen bleibt).
        """
        from app import formats
        if formats.kind(pdf) == "mail":
            return self._analyze_mail(pdf, progress)
        pages = self.read_pages(pdf, progress=progress)
        if not pages:
            # keine einzige Seite: meist schreibt der Scanner noch (halbe Datei geholt). Nicht als erledigt merken -
            # die Suche nach neuen Dateien versucht es wieder, sobald sich die Datei aendert
            self.local.forget(pdf)
            from app.pdf.pagecache import file_stamp
            self.not_ready[Path(pdf)] = file_stamp(pdf)
            raise PdfProblem("keine Seiten gelesen – Datei wird vermutlich noch geschrieben; "
                             "wird erneut versucht, sobald sie fertig ist")
        self.not_ready.pop(Path(pdf), None)
        self.pages[pdf] = pages
        self._forgotten.discard(pdf)                     # wieder im Eingang und neu gelesen
        out = []
        if formats.keeps_original(pdf):                   # Original wird ganz abgelegt: ein Dokument
            segs = [Segment(1, max(len(pages), 1), 1.0, ["ganze Datei"])]
        else:
            segs = propose_segments(pages, self.settings.eigene_namen)
        layout = lambda no, pdf=pdf: self.layout_for(pdf, no)
        logos = lambda no, read=False, pdf=pdf: self.logos_for(pdf, no, read)
        image = lambda no, pdf=pdf: self.page_image(pdf, no)
        ki_note = " (mit KI)" if self.ki.active and self.ki.mode == "immer" else ""
        for i, seg in enumerate(segs, 1):
            if status:
                pg = f"Seite {seg.page_from}" + (f"–{seg.page_to}" if seg.page_to != seg.page_from else "")
                status(f"{pdf.name}: Dokument {i} von {len(segs)} wird erkannt ({pg}){ki_note}")
            r = self._analyze(pages, seg, i, layout=layout, logos=logos, page_image=image)
            out.append(self._doc_from_row([Part(pdf, seg.page_from, seg.page_to)], r))
        hidden = {n for f, n in self.hidden_pages if f == pdf}
        if hidden:                                        # ausgeblendete Seiten bleiben weg
            keep = []
            for d in out:
                rest = [pg for pg in d.pages if pg[1] not in hidden]
                if rest:
                    d.parts = self._parts_of(rest)
                    keep.append(d)
            out = keep
        return out

    def logos_for(self, pdf: Path, page_no: int, read_text: bool = False) -> list:
        """Logos im Briefkopf einer Seite (Fingerabdruck, auf Wunsch gelesener Schriftzug); zwischengespeichert."""
        from app.recognition.logo import page_logos
        key = (pdf, page_no, bool(read_text and self.use_ocr))
        if key not in self._logos:
            try:
                self._logos[key] = page_logos(self.local_path(pdf), page_no, self.settings, read_text=key[2])
            except Exception:
                self._logos[key] = []
        return self._logos[key]

    def release_files(self, path: Path | None = None) -> None:
        """Eigene offene Dateien freigeben (Vorschau der Oberflaeche), damit Windows sie verschieben kann."""
        for fn in list(self.release_hooks):
            try:
                fn()
            except Exception:
                pass

    def learn_example(self, d: Doc) -> bool:
        """Bestaetigte Werte als KI-Beispiel merken (siehe app.llm.examples)."""
        if not getattr(self.settings, "ki_beispiele", True):
            return False
        from app.llm.examples import add
        return add(d.row.get("text", ""), d.values, d.detected)

    def ask_ki(self, i: int, with_image: bool = True, text_model: str | None = None,
               image_model: str | None = None):
        """KI fuer ein Dokument fragen (Knopf 'KI fragen'). Liefert ServiceGuess oder None.

        text_model/image_model: andere Modelle nur fuer diese Anfrage (KI-Vergleich); image_model "" = ohne Bild.
        Wirft OllamaUnavailable, wenn Ollama fehlt. Grund einer leeren Antwort: app.llm.ollama.last_problem.
        """
        import copy as _copy
        from app.llm.examples import similar
        from app.llm.ollama import suggest_service
        st = self.settings
        if text_model is not None or image_model is not None:
            st = _copy.copy(self.settings)
            if text_model is not None:
                st.ollama_model = text_model
            if image_model is not None:
                st.ollama_vision_model = image_model
        d = self.docs[i]
        text = d.row.get("text", "")
        images = []
        if with_image and st.ollama_vision_model and d.pages:
            images = [self.page_image(*d.pages[0])]
        ex = similar(text, d.values.get("Lieferant", "")) if self.settings.ki_beispiele else []
        lay = ""
        if d.pages:
            try:
                from app.recognition.pagelayout import describe
                lay = describe(cli.page_layout(self.local_path(d.pages[0][0]), d.pages[0][1], self.settings,
                                               self.use_ocr))
            except Exception:
                lay = ""
        return suggest_service(text, self.category_names(), d.row.get("positions") or [], st,
                               self.doctype_names(), images=images, known=self.known_folders(), examples=ex,
                               layout=lay, recipients=self.recipient_names() if len(self.recipient_names()) > 1
                               else None)

    def recipient_names(self) -> list[str]:
        return [r.name for r in self.profile.empfaenger if r.name]

    def learn_logo(self, d: Doc, data: dict | None = None) -> int:
        """Logos der ersten Seite dem Lieferanten des Dokuments zuordnen (beim Ablegen und Lernen)."""
        from app.recognition.learned import load_learned, save_learned
        from app.recognition.logo import remember_logos
        sup = d.values.get("Lieferant", "").strip()
        if not sup or not d.pages:
            return 0
        own = data is None
        data = load_learned() if own else data
        n = remember_logos(self.logos_for(*d.pages[0]), sup, data)
        if own and n:
            save_learned(data)
        return n

    def learn_logos_from_archive(self, per_supplier: int = 5, progress=None) -> dict:
        """Logos aus der bestehenden Ablage lernen: der Ordnername ist der richtige Lieferant.

        Je Lieferanten-Ordner (aller Empfaenger des Profils) die neuesten `per_supplier` PDFs, erste Seite.
        Gleiche Grafik bei mehreren Lieferanten (Frankierung, Konzernlogo) wird als mehrdeutig markiert und
        nicht verwendet. progress(i, n, name) -> False bricht ab. Rueckgaengig mit Strg+Z (checkpoint).
        """
        from app.recognition.learned import load_learned, save_learned
        from app.recognition.logo import page_logos, remember_logos
        from app.storage.folders import list_supplier_folders
        roots = [Path(r.ablage) for r in self.profile.empfaenger if r.ablage and Path(r.ablage).is_dir()]
        folders = [(root, name) for root in roots for name in list_supplier_folders(root)]
        self.checkpoint("Logos aus der Ablage lernen")
        data = load_learned()
        res = {"lieferanten": 0, "dateien": 0, "neu": 0, "ordner": len(folders), "abgebrochen": False}
        for i, (root, name) in enumerate(folders):
            if progress and progress(i, len(folders), name) is False:
                res["abgebrochen"] = True
                break
            pdfs = sorted((p for p in (root / name).rglob("*") if p.suffix.lower() == ".pdf" and p.is_file()),
                          key=lambda p: p.stat().st_mtime, reverse=True)[:per_supplier]
            got = 0
            for pdf in pdfs:
                try:
                    lgs = page_logos(pdf, 1, self.settings)
                except Exception:
                    continue
                res["dateien"] += 1
                got += remember_logos(lgs, name, data)
            if got:
                res["lieferanten"] += 1
                res["neu"] += got
        save_learned(data)
        return res

    def layout_for(self, pdf: Path, page_no: int):
        """Woerter mit Lage und Seitengroesse (gelernte Bereiche, Wert neben/unter Beschriftung)."""
        from app.recognition.layout import Layout
        key = (pdf, page_no)
        if key not in self._sizes:
            import pymupdf
            with pymupdf.open(str(self.local_path(pdf))) as doc:
                for i, page in enumerate(doc, 1):
                    self._sizes[(pdf, i)] = (page.rect.width, page.rect.height)
        if key not in self._sizes:
            return None
        w, h = self._sizes[key]
        return Layout(self.words_for(pdf, page_no), w, h)

    def _analyze_mail(self, mail: Path, progress=None) -> list[Doc]:
        """E-Mail: jeder Anhang wird fuer sich erkannt; der Mailtext nur, wenn er etwas hergibt."""
        from app import formats
        raw = self.local.get(mail)
        try:
            info = formats.parse_mail(raw)
            atts = formats.extract_attachments(raw, info, origin=mail)
        except formats.FormatProblem as e:
            raise PdfProblem(str(e)) from e
        docs: list[Doc] = []
        for a in atts:
            try:
                docs += self.analyze_pdf(a)
            except PdfProblem as e:
                self.errors.append((a, str(e)))
        pages = self.read_pages(mail, progress=progress)
        self.pages[mail] = pages
        self._forgotten.discard(mail)
        if formats.body_relevant(info, bool(docs)):
            seg = Segment(1, max(len(pages), 1), 1.0, ["Mailtext"])
            docs.insert(0, self._doc_from_row([Part(mail, seg.page_from, seg.page_to)], self._analyze(pages, seg, 1)))
        return docs

    _READ_LOCKS: dict = {}
    _READ_LOCKS_GUARD = threading.Lock()

    @classmethod
    def _read_lock(cls, pdf) -> "threading.Lock":
        try:
            key = os.path.normcase(os.path.abspath(str(pdf)))
        except (OSError, ValueError):
            key = str(pdf)
        with cls._READ_LOCKS_GUARD:
            lock = cls._READ_LOCKS.get(key)
            if lock is None:
                lock = cls._READ_LOCKS[key] = threading.Lock()
            return lock

    def read_pages(self, pdf: Path, progress=None) -> list[PageContent]:
        """Seiten lesen - aus dem Seiten-Zwischenspeicher, wenn die Datei schon einmal gelesen wurde."""
        with debuglog.timed('Seiten lesen', datei=Path(pdf).name), self._read_lock(pdf):
            # Sperre je Datei: lesen zwei Threads dieselbe Datei (z. B. Erkennung und Positionen/Vorschau), wartet
            # der zweite und nimmt dann das Ergebnis aus dem Zwischenspeicher - frueher lief die Texterkennung
            # eines 62-Seiten-Scans zweimal gleichzeitig (je 2-3 Minuten).
            from app.pdf import pagecache
            pages = pagecache.load_pages(pdf, self.settings, self.use_ocr)
            stamp = pagecache.file_stamp(pdf)                 # fuer das Speichern der Liste merken
            if stamp:
                self._stamps[Path(pdf)] = stamp
            if pages is not None:
                self._note_rotations(pdf, pages)
                if progress:
                    progress(len(pages), len(pages))
                return pages
            # immer die ungedrehte Datei lesen: die erkannte Drehung gilt gegenueber dem Original
            pages = read_pdf(self._unrotated_path(pdf), self.settings, use_ocr=self.use_ocr, progress=progress)
            self._note_rotations(pdf, pages)
            pagecache.save_pages(pdf, self.settings, self.use_ocr, pages)
            for p in pages:                                   # Scan: Lage der Woerter gleich mit (keine 2. Erkennung)
                if p.words is not None:
                    self._words[(pdf, p.number)] = p.words
                    pagecache.save_words(pdf, p.number, self.settings, self.use_ocr, p.words)
            return pages

    def add(self, docs: list[Doc]) -> None:
        self.docs.extend(docs)
        self.replan()

    def known_files(self) -> set[Path]:
        """Dateien, die schon in der Liste sind (oder gelesen wurden).

        Abgelegte Originale, die danach aus dem Eingang verschwunden sind (archiviert oder weggenommen), gehoeren
        nicht mehr dazu: legt man dieselbe Datei wieder in den Eingang, wird sie erneut erkannt."""
        out = set(self.pages) | set(self._restored_files) | self.hidden_files | self.delete_files
        out |= {f for f, _ in self.hidden_pages}
        for d in self.docs + self.filed_docs:
            for p in d.parts:
                if not d.filed or p.pdf not in self._forgotten:
                    out.add(p.pdf)
        return out

    def _open_files(self) -> set[Path]:
        """Originale (Mail statt ausgepacktem Anhang), zu denen noch nicht abgelegte Dokumente gehoeren."""
        from app.formats import origin_of
        return {origin_of(p.pdf) for d in self.docs if not d.filed for p in d.parts}

    def _pages_for_writer(self, source: Path) -> Path:
        """Seiten zum Ablegen: gedrehte Kopie, wenn Seiten quer/kopfueber gescannt waren, sonst wie bisher."""
        rots = self._rot.get(Path(source))
        if not rots:
            return self.local.get(source)
        return self.local_path(source)

    def forget_file(self, pdf: Path) -> None:
        """Abgelegte Datei vergessen: kommt sie wieder in den Eingang, wird sie neu gelesen und erkannt."""
        from app import fscache
        from app.formats import origin_of
        pdf = Path(pdf)
        related = {pdf} | {p.pdf for d in self.docs + self.filed_docs for p in d.parts if origin_of(p.pdf) == pdf}
        for f in related:
            self._forgotten.add(f)
            self.pages.pop(f, None)
            self._restored_files.discard(f)
            self._stamps.pop(f, None)
            self._rot.pop(f, None)
            self.local.forget(f)                   # gleicher Pfad, evtl. anderer Inhalt: neu kopieren
            fscache.forget(f)
            for cache in (self._words, self._sizes):
                for k in [k for k in cache if k[0] == f]:
                    cache.pop(k, None)
            for k in [k for k in self._logos if k[0] == f]:
                self._logos.pop(k, None)

    def note_listing(self, listing: list[Path]) -> list[Path]:
        """Liste des Eingangs (neue Dateien suchen): erledigte Dateien (alle Dokumente abgelegt), die nicht mehr im
        Eingang liegen, vergessen. Liefert die vergessenen Dateien."""
        if not self.input_dir:
            return []
        from app import fscache
        from app.formats import origin_of
        listed = {fscache.norm(p) for p in listing}
        base = fscache.norm(self.input_dir)
        open_ = self._open_files()
        cands = set(self.pages) | set(self._restored_files) | {
            origin_of(p.pdf) for d in self.docs + self.filed_docs if d.filed for p in d.parts}
        gone = []
        for f in sorted(cands):
            if f in self._forgotten or f in open_ or "anhaenge" in f.parts:
                continue
            n = fscache.norm(f)
            if n in listed or not n.startswith(base + os.sep):
                continue                                # liegt noch da, oder gar nicht im Eingang
            self.forget_file(f)
            gone.append(f)
        return gone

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

    def _analyze(self, pages: list[PageContent], seg: Segment, nr: int, ki: bool = True, layout=None,
                 logos=None, page_image=None, ki_state=None) -> dict:
        """ki_state: eigener KiState statt self.ki (KI im Hintergrund fragt sofort, auch wenn self.ki vormerkt)."""
        state = ki_state if ki_state is not None else self.ki
        with debuglog.timed('Dokument erkennen', seiten=f'{seg.page_from}-{seg.page_to}'):
            return cli.analyze_segment(pages, seg, nr, self.settings, [], self.categories,
                                       state if ki and state.active else None, self.doctypes, None, self.aliases,
                                       self.router, planned=False, layout=layout, logos=logos, page_image=page_image)

    def page_image(self, pdf: Path, no: int) -> str:
        from app.llm import tuning
        from app.llm.ollama import page_image
        return page_image(self.local_path(pdf), no, tuning.image_px(self.settings))

    def _analyze_parts(self, parts: list[Part], ki: bool = True, ki_state=None) -> dict:
        """Neu erkennen fuer beliebige Teile (Seiten werden fortlaufend nummeriert)."""
        virt, n, where = [], 0, {}
        for p in parts:
            if p.pdf not in self.pages:               # z. B. nach Profilwechsel: Datei noch einmal lesen
                self.pages[p.pdf] = self.read_pages(p.pdf)
            for no in range(p.page_from, p.page_to + 1):
                n += 1
                src = self.pages[p.pdf][no - 1]
                virt.append(PageContent(n, src.text, src.method))
                where[n] = (p.pdf, no)
        layout = lambda k: self.layout_for(*where[k]) if k in where else None
        logos = lambda k, read=False: self.logos_for(*where[k], read) if k in where else []
        image = lambda k: self.page_image(*where[k])
        return self._analyze(virt, Segment(1, n, 1.0, ["von Hand"]), 1, ki=ki, layout=layout, logos=logos,
                             page_image=image, ki_state=ki_state)

    # ------------------------------------------------------------ KI im Hintergrund (Oberflaeche)
    @staticmethod
    def _parts_key(parts: list[Part]) -> list[tuple[str, int, int]]:
        return [(str(p.pdf), p.page_from, p.page_to) for p in parts]

    @staticmethod
    def _untouched(d: Doc) -> bool:
        """Noch nicht angefasst: offen, nicht abgehakt, keine eigenen Korrekturen."""
        return not d.filed and not d.checked and not d.changed()

    def ki_pending(self) -> list[int]:
        """uids der Dokumente, bei denen die KI beim Erkennen nur vorgemerkt wurde (KiState.defer)."""
        return [d.uid for d in self.docs if d.row.get("ki_offen") and self._untouched(d)]

    def ki_row(self, uid: int) -> dict | None:
        """KI fuer ein vorgemerktes Dokument fragen - laeuft im Hintergrund-Thread, aendert die Liste nicht.

        Liefert das neue Erkennungs-Ergebnis (fuer apply_ki_row) oder None, wenn das Dokument inzwischen
        angefasst wurde, die KI aus ist oder sie abgeschaltet wurde (nicht erreichbar, zu langsam)."""
        d = next((x for x in list(self.docs) if x.uid == uid), None)
        if d is None or not d.row.get("ki_offen") or not self._untouched(d) or not self.ki.active:
            return None
        state = cli.KiState(self.ki.mode)
        state.timeouts = self.ki.timeouts
        parts = list(d.parts)
        row = self._analyze_parts(parts, ki=True, ki_state=state)
        self.ki.calls += state.calls
        self.ki.timeouts = state.timeouts
        if state.error and not self.ki.error:
            self.ki.error = state.error
        row.pop("ki_offen", None)
        row["_ki_teile"] = self._parts_key(parts)
        return row

    def apply_ki_row(self, uid: int, row: dict) -> int:
        """Ergebnis von ki_row uebernehmen (im Thread der Oberflaeche). Liefert die Zeile oder -1, wenn das
        Dokument inzwischen geaendert, abgehakt, getrennt/zusammengefuehrt oder abgelegt wurde."""
        i = next((k for k, x in enumerate(self.docs) if x.uid == uid), -1)
        if i < 0:
            return -1
        d = self.docs[i]
        parts = row.pop("_ki_teile", None)
        d.row.pop("ki_offen", None)                      # nicht noch einmal fragen
        if not self._untouched(d) or parts != self._parts_key(d.parts):
            return -1
        new = self._doc_from_row(d.parts, row)
        for attr in ("tables", "uid", "checked", "picks", "stamp_pos", "copy_dir", "copy_off", "place_dir",
                     "tax_dir_override"):
            setattr(new, attr, getattr(d, attr))
        self.docs[i] = new
        self.replan()
        return i

    def _doc_from_row(self, parts: list[Part], r: dict) -> Doc:
        single = self.profile.empfaenger[0].name if len(self.profile.empfaenger) == 1 else ""
        values, conf = row_values(r, self.settings, single)
        if r.get("ki_gelernt"):
            self.ki_learned.append(r["ki_gelernt"])      # Meldung fuer die Oberflaeche (Statuszeile)
        return Doc(parts, values, dict(values), conf, r)

    # ------------------------------------------------------------ Liste speichern / wiederherstellen
    STATE_VERSION = 1

    def state_path(self) -> Path:
        from app.settings import data_dir
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.profile.name or "_ohne_Profil")
        d = data_dir() / "sitzungen"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{name}.json"

    def save_state(self) -> Path | None:
        """Erkannte Dokumente (mit Korrekturen, Haken, Reihenfolge, Positionen) fuer dieses Profil speichern.

        Abgelegte Dokumente werden nicht gespeichert; ihre Dateien gelten aber als bekannt und werden beim
        naechsten Oeffnen nicht noch einmal erkannt.
        """
        with debuglog.timed('Liste speichern (Datei)'):
            import json
            from dataclasses import asdict
            from datetime import datetime
            from app.pdf.pagecache import file_stamp
            from app.pdf.tables import Table
            files = {}
            for pdf in self.known_files():
                # gemerkte Angaben (beim Lesen/Laden erfasst) - nicht jede Datei auf dem Netzlaufwerk abfragen
                stamp = self._stamps.get(pdf) or file_stamp(pdf)
                if stamp:
                    files[str(pdf)] = list(stamp)
            docs = []
            for d in self.docs:
                if d.filed or any(str(p.pdf) not in files for p in d.parts):
                    continue
                docs.append({
                    "parts": [[str(p.pdf), p.page_from, p.page_to] for p in d.parts],
                    "values": d.values, "detected": d.detected, "confidence": d.confidence,
                    "checked": d.checked, "stempel_ort": d.stamp_pos, "kopie_ordner": d.copy_dir,
                    "keine_kopie": d.copy_off, "ablage_ort": d.place_dir, "steuer_ort": d.tax_dir_override,
                    "tables": [{"pdf": str(k[0]), "seite": k[1], "tabelle": asdict(t)} for k, v in d.tables.items()
                               for t in ([v] if isinstance(v, Table) else (v or []))]
                    + [{"pdf": str(k[0]), "seite": k[1], "tabelle": None} for k, v in d.tables.items() if not v],
                })
            rot = {str(k): {str(n): g for n, g in v.items()} for k, v in self._rot.items() if str(k) in files}
            hide = {"dateien": sorted(str(f) for f in self.hidden_files),
                    "seiten": sorted([str(f), n] for f, n in self.hidden_pages),
                    "loeschen_dateien": sorted(str(f) for f in self.delete_files),
                    "loeschen_seiten": sorted([str(f), n, ref] for (f, n), ref in self.delete_pages.items())}
            data = {"version": self.STATE_VERSION, "profil": self.profile.name, "drehung": rot,
                    "ausgeblendet": hide,
                    "eingang": str(self.input_dir) if self.input_dir else "",
                    "gespeichert": datetime.now().isoformat(timespec="seconds"), "dateien": files, "dokumente": docs}
            p = self.state_path()
            try:
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                import os
                from app.fsutil import replace
                replace(tmp, p)
            except OSError:
                return None
            return p

    def restore_state(self) -> list[Path] | None:
        """Gespeicherte Liste dieses Profils laden.

        Liefert None, wenn nichts gespeichert ist (oder fuer einen anderen Eingangsordner) - dann wie bisher
        alles erkennen. Sonst die Dateien, die noch erkannt werden muessen: neu im Eingang oder seither
        geaendert. Dokumente, deren Datei fehlt oder geaendert wurde, fallen weg.
        """
        with debuglog.timed('Gespeicherte Liste laden'):
            from app import fscache
            fscache.forget()                         # geaenderte Dateien erkennen
            import json
            from app.pdf.pagecache import file_stamp
            from app.pdf.tables import Table
            p = self.state_path()
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if data.get("version") != self.STATE_VERSION or not self.input_dir:
                return None
            if Path(data.get("eingang") or ".") != Path(self.input_dir):
                return None
            files = {Path(k): tuple(v) for k, v in (data.get("dateien") or {}).items()}
            # zuerst den Eingang auflisten: liefert Groesse/Zeit aller Dateien in einem Zugriff (Netzlaufwerk),
            # danach kostet der Vergleich unten keine Rueckfrage beim Server mehr je Datei
            try:
                in_input = self.collect(self.input_dir) if Path(self.input_dir).is_dir() else []
            except OSError:
                in_input = []
            with_docs = {Path(a) for raw in data.get("dokumente") or [] for a, *_ in (raw.get("parts") or [])
                         if isinstance(a, str)}
            listed, folder = set(in_input), fscache.norm(self.input_dir)
            # Datei direkt im Eingang, aber nicht in der Liste: fehlt (nicht einzeln beim Server nachfragen)
            unchanged = {f for f, stamp in files.items()
                         if (f in listed or fscache.norm(f.parent) != folder) and file_stamp(f) == stamp}
            # Datei ohne Dokument, deren Seiten nie gelesen wurden (0 Seiten - halb geschrieben geholt): nochmals
            from app.pdf import pagecache
            for f in [f for f in unchanged if f not in with_docs]:
                cached = pagecache.load_pages(f, self.settings, self.use_ocr)
                if not cached:
                    unchanged.discard(f)
            for f in unchanged:
                self._stamps[Path(f)] = tuple(files[f])
            for k, v in (data.get("drehung") or {}).items():       # quer gescannte Seiten: gleich aufrecht zeigen
                try:
                    if Path(k) in unchanged:
                        self._rot[Path(k)] = {int(n): int(g) for n, g in v.items()}
                except (TypeError, ValueError, AttributeError):
                    pass
            self._load_hidden(data.get("ausgeblendet") or {})
            docs = []
            for raw in data.get("dokumente") or []:
                try:
                    parts = [Part(Path(a), int(b), int(c)) for a, b, c in raw["parts"]]
                except (KeyError, TypeError, ValueError):
                    continue
                if not parts or any(pt.pdf not in unchanged for pt in parts):
                    continue
                row = LazyRow(lambda parts=parts: self._analyze_parts(parts, ki=False))
                d = Doc(parts, dict(raw.get("values") or {}), dict(raw.get("detected") or {}),
                        {k: float(v) for k, v in (raw.get("confidence") or {}).items()}, row)
                d.checked = bool(raw.get("checked"))
                d.stamp_pos = str(raw.get("stempel_ort") or "")
                d.copy_dir = str(raw.get("kopie_ordner") or "")
                d.copy_off = bool(raw.get("keine_kopie"))
                d.place_dir = str(raw.get("ablage_ort") or "")
                d.tax_dir_override = str(raw.get("steuer_ort") or "")
                for t in raw.get("tables") or []:
                    try:
                        key = (Path(t["pdf"]), int(t["seite"]))
                        lst = d.tables.setdefault(key, [])
                        if t.get("tabelle") is None:
                            continue                                  # 'keine Tabelle auf dieser Seite'
                        tab = dict(t["tabelle"])
                        tab["area"] = tuple(tab["area"])
                        lst.append(Table(**tab))
                    except (KeyError, TypeError, ValueError):
                        pass
                docs.append(d)
            self.docs = docs
            self.pages.clear()
            self.errors.clear()
            self._restored_files = unchanged
            self.replan()
            hidden = self.hidden_files | self.delete_files | {f for f, _ in self.hidden_pages}
            return [f for f in in_input if f not in unchanged and f not in hidden]

    # ------------------------------------------------------------ Ziel berechnen
    def replan(self) -> None:
        """Ziele aller noch offenen Dokumente neu berechnen (eindeutige Namen in Listen-Reihenfolge)."""
        with debuglog.timed('Ziele berechnen', dokumente=len(self.docs)):
            self.router.reset_planners()
            for d in self.docs:
                if not d.filed:
                    self._plan(d)

    def _plan(self, d: Doc) -> None:
        root, planner, t = self._make_target(d, d.values)
        d.root = root
        d.target = planner.reserve(t) if planner else t

    def target_preview(self, i: int, overrides: dict) -> str:
        """Ziel, wie es mit geaenderten Werten aussaehe (Eingabe laeuft noch) - ohne etwas zu aendern."""
        d = self.docs[i]
        if d.filed:
            return self.target_text(d)
        values = {**d.values, **{k: str(v).strip() for k, v in overrides.items()}}
        root, planner, t = self._make_target(d, values)
        if planner:
            p2 = copy.copy(planner)
            p2.used = set(planner.used) - ({d.target.relative().lower()} if d.target else set())
            t = p2.reserve(t)
        if not root:
            return t.relative()
        return str(Path(root).joinpath(*t.folder, t.filename))

    def _make_target(self, d: Doc, v: dict):
        """(Ablage-Wurzel, Namensplaner, Ziel noch ohne eindeutigen Namen) fuer die Werte v."""
        route = self.router.route_for(v.get("Empfaenger", ""))
        spec = self.doctypes.get(v.get("Typ", ""), {})
        supplier = v.get("Lieferant", "").strip()
        values = build_values(
            supplier=supplier or "Unbekannt", doctype=spec.get("ordner") or v.get("Typ", ""),
            number=v.get("Nummer", ""), date_iso=_iso(v.get("Datum", "")), date_display=v.get("Datum", ""),
            service=v.get("Leistung", ""), category=v.get("Leistungsart", ""),
            service_date=v.get("Leistungsdatum", ""), amount=v.get("Betrag", ""), currency=v.get("Waehrung", ""),
            recipient=v.get("Empfaenger", ""), extra=v.get("Zusatz", ""))
        t = make_target(values, self.settings, spec, doctype=v.get("Typ", ""))
        from app.formats import keeps_original
        if len(d.parts) == 1 and keeps_original(d.parts[0].pdf):
            t.ext = d.parts[0].pdf.suffix.lower()        # Original behalten: Endung bleibt
        place = d.place_dir or (self.place_for(v) if supplier else "")
        if place:                                        # eigener (Dokument) oder gelernter Ablageort (Lieferant/Typ)
            t.type_part, t.supplier_part = None, None
            if _is_abs(place):
                t.folder = []
                root = Path(place)
                return root, self.router.planner(root), t
            t.folder = [x for x in re.split(r"[\\/]+", place) if x]
            return route.root, route.planner, t
        if not supplier and route.unknown_root:
            t.folder, t.type_part = [], None
            return route.unknown_root, route.unknown_planner, t
        return route.root, route.planner, t

    # ------------------------------------------------------------ Ablageort von Hand (gelernt je Lieferant/Typ)
    def _supplier_entry(self, supplier: str, raw: dict) -> str | None:
        from app.storage.naming import _folder_key
        keys = {_folder_key(supplier), _folder_key(supplier_folder_name(supplier))} - {""}
        hits = [k for k, spec in raw.items() if not k.startswith("_") and isinstance(spec, dict)
                and _folder_key(k) in keys]
        return next((k for k in hits if k == supplier), hits[0] if hits else None)

    def place_for(self, v: dict, kind: str = "ablage") -> str:
        """Gelernter Ort fuer Lieferant + Typ (lieferanten.json kind: {Typ: Ordner}); '' = keiner.
        kind 'ablage': Ablageort, relativ zur Ablage des Empfaengers oder absolut; 'kopie': zweiter Ort (absolut).
        '*' gilt fuer alle Typen des Lieferanten."""
        sup = (v.get("Lieferant") or "").strip()
        if not sup:
            return ""
        key = self._supplier_entry(sup, self.supplier_settings)
        places = (self.supplier_settings.get(key) or {}).get(kind) if key else None
        if not isinstance(places, dict):
            return ""
        typ = (v.get("Typ") or "").strip()
        hit = places.get(typ) or next((p for k, p in places.items() if typ and k.casefold() == typ.casefold()), "")
        return str(hit or places.get("*") or "").strip()

    def place_source(self, d: Doc) -> str:
        """Woher der Ablageort kommt: 'dokument', 'gelernt' oder '' (Vorlage)."""
        return "dokument" if d.place_dir else "gelernt" if self.place_for(d.values) else ""

    def set_doc_place(self, i: int, folder: str) -> str:
        """Ablageort nur fuer dieses Dokument ('' = wieder gelernt bzw. nach Vorlage). Nichts wird gelernt."""
        d = self.docs[i]
        if d.filed:
            raise ValueError("Schon abgelegt.")
        folder = str(Path(folder)) if folder else ""
        if folder == d.place_dir:
            return ""
        self.checkpoint("Ablageort (Dokument)")
        d.place_dir = folder
        self._plan(d)
        return f"Ablageort nur für {d.label}: {folder}" if folder else f"Eigener Ablageort entfernt: {d.label}"

    def set_doc_tax_dir(self, i: int, folder: str) -> str:
        """Steuerordner nur fuer dieses Dokument ('' = wie im Profil). Wird nicht gelernt."""
        d = self.docs[i]
        if d.filed:
            raise ValueError("Schon abgelegt.")
        folder = str(Path(folder)) if folder else ""
        if folder == d.tax_dir_override:
            return ""
        self.checkpoint("Steuerordner (Dokument)")
        d.tax_dir_override = folder
        return (f"Steuerordner nur für {d.label}: {folder}" if folder else
                f"Steuerordner wieder wie im Profil: {d.label}")

    def copy_dir_for(self, d: Doc) -> str:
        """Zweiter Ort, der beim Ablegen gilt: eigener des Dokuments, sonst der gelernte (ausser 'keine Kopie')."""
        if d.copy_dir:
            return d.copy_dir
        if d.copy_off:
            return ""
        return self.place_for(d.values, "kopie")

    def copy_source(self, d: Doc) -> str:
        """'dokument', 'gelernt' oder '' (keine Kopie)."""
        return "dokument" if d.copy_dir else "gelernt" if self.copy_dir_for(d) else ""

    def set_copy_learned(self, i: int, folder: str) -> str:
        """Zweiten Ort fuer Lieferant + Typ lernen (voller Pfad; '' = gelernten entfernen)."""
        d = self.docs[i]
        msg = self._learn_place(i, "kopie", str(Path(folder)) if folder else "", "Zweiter Ort")
        d.copy_dir, d.copy_off = "", False                # ab jetzt gilt der gelernte
        if folder:
            remember_copy_dir(str(Path(folder)))
        return msg

    def set_place(self, i: int, folder: str) -> str:
        """Ablageort fuer dieses Dokument von Hand waehlen - wird fuer Lieferant + Typ gelernt (gilt sofort auch
        fuer die anderen Dokumente in der Liste und kuenftig). folder '' = gelernten Ort entfernen."""
        d = self.docs[i]
        stored = ""
        if folder:
            root = self.router.route_for(d.values.get("Empfaenger", "")).root
            stored = str(Path(folder))
            if root:
                try:
                    rel = Path(os.path.normcase(os.path.abspath(folder))).relative_to(
                        os.path.normcase(os.path.abspath(root)))
                    parts = Path(os.path.abspath(folder)).parts[-len(rel.parts):] if rel.parts else ()
                    stored = "\\".join(parts)                 # relativ: gilt auch bei anderen Benutzern
                except ValueError:
                    pass
            if not stored:
                raise ValueError("Das ist die Ablage selbst – bitte einen Ordner darin wählen.")
        msg = self._learn_place(i, "ablage", stored, "Ablageort")
        d.place_dir = ""                                   # ab jetzt gilt der gelernte
        self._plan(d)
        return msg

    def _learn_place(self, i: int, kind: str, stored: str, what_label: str) -> str:
        from app import lists
        d = self.docs[i]
        if d.filed:
            raise ValueError("Schon abgelegt.")
        sup = (d.values.get("Lieferant") or "").strip()
        if not sup:
            raise ValueError(f"Zuerst den Lieferanten angeben – der {what_label} wird je Lieferant und Typ gelernt.")
        typ = (d.values.get("Typ") or "").strip() or "*"
        self.checkpoint(what_label)
        raw = lists.supplier_settings_raw()
        key = self._supplier_entry(sup, raw) or sup
        spec = raw.setdefault(key, {})
        places = spec.get(kind) if isinstance(spec.get(kind), dict) else {}
        if stored:
            places[typ] = stored
        else:
            places.pop(typ, None)
        if places:
            spec[kind] = places
        else:
            spec.pop(kind, None)
        lists._write(lists.suppliers_path(), raw)
        self.reload_lists()
        what = f"{sup} / {typ if typ != '*' else 'alle Typen'}"
        msg = (f"{what_label} für {what} gelernt: {stored}" if stored else
               f"Gelernter {what_label} für {what} entfernt")
        self.learned.append(msg + " (lieferanten.json)")
        return msg

    def recipient_problem(self, d: Doc) -> str:
        """Hinweis, wenn der Empfaenger zu keinem Empfaenger des Profils passt (dann: Unbekannt-Ordner)."""
        from app.profiles import recipient_for_name
        name = d.values.get("Empfaenger", "").strip()
        if d.filed or not self.profile.unbekannt or not any(r.name for r in self.profile.empfaenger):
            return ""                                     # ohne Unbekannt-Ordner: erste Ablage (wie bisher)
        if recipient_for_name(name, self.profile.empfaenger) is not None:
            return ""
        names = ", ".join(r.name for r in self.profile.empfaenger if r.name)
        who = f"«{name}»" if name and name != "?" else "unklar"
        return (f"Empfänger {who} gehört nicht zum Profil {self.profile.name or ''} ({names}) – deshalb "
                "Unbekannt-Ordner. Empfänger aus der Liste wählen.")

    def target_text(self, d: Doc) -> str:
        if not d.target:
            return ""
        if not d.root:
            return d.target.relative()
        return str(Path(d.root).joinpath(*d.target.folder, d.target.filename))

    # ------------------------------------------------------------ Bearbeiten
    def doctype_names(self) -> list[str]:
        return sorted(self.doctypes, key=str.casefold)

    def service_names(self, category: str) -> list[str]:
        """Leistungen einer Leistungsart (fuer die Auswahl im Feld 'Leistung'); {Jahr} bleibt stehen."""
        spec = self.categories.get(category) or {}
        return list((spec.get("leistungen") or {}).keys())

    def category_names(self) -> list[str]:
        return sorted(self.categories, key=str.casefold)

    # ------------------------------------------------------------ Rueckgaengig (alle Aktionen)
    UNDO_FILES = ("gelernt.json", "lieferanten.json", "tabellen_vorlagen.json", "dokumenttypen.json",
                  "kategorien.json", "steuer_marker.json")
    UNDO_MAX = 100

    @staticmethod
    def _snap(d: Doc) -> Doc:
        c = copy.copy(d)
        c.values, c.detected, c.confidence = dict(d.values), dict(d.detected), dict(d.confidence)
        c.parts = [Part(p.pdf, p.page_from, p.page_to) for p in d.parts]
        c.tables = {k: copy.deepcopy(t) for k, t in d.tables.items()}
        return c

    def batch(self, label: str):
        """Mehrere Aenderungen als EIN Schritt fuer Strg+Z (z. B. fuer alle markierten Dokumente)."""
        from contextlib import contextmanager

        @contextmanager
        def cm():
            if getattr(self, "_batch_depth", 0) == 0:
                self.checkpoint(label)
            self._batch_depth = getattr(self, "_batch_depth", 0) + 1
            try:
                yield
            finally:
                self._batch_depth -= 1
        return cm()

    def checkpoint(self, label: str, kind: str = "zustand") -> None:
        """Zustand vor einer Aktion merken (Liste, Werte, Positionen, gelernte Dateien)."""
        from app.settings import data_dir
        if getattr(self, "_batch_depth", 0):            # in batch(): schon gemerkt
            return
        files = {}
        for name in self.UNDO_FILES:
            p = data_dir() / name
            try:
                files[name] = p.read_text(encoding="utf-8") if p.exists() else None
            except OSError:
                pass
        self.undo_stack.append({"label": label, "kind": kind, "docs": [self._snap(d) for d in self.docs],
                                "files": files, "protocol": None, "hide": self._hide_snapshot(),
                                "rot": {f: dict(v) for f, v in self._rot.items()}})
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
        for orig, moved in e.get("deleted") or []:     # geloeschte Dateien zurueckholen
            from app.storage.trash import restore
            if moved is None:
                msgs.append(f"Im Papierkorb: {orig} (dort mit 'Wiederherstellen' zurückholen)")
            elif restore(orig, moved):
                msgs.append(f"Datei zurück: {orig}")
            else:
                msgs.append(f"Nicht zurückgeholt: {orig} (liegt in {moved})")
        if e["kind"] == "ablage":
            if e["protocol"] and Path(e["protocol"]).exists():
                msgs += undo(Path(e["protocol"]), ask=ask)
            # was nicht zurueckgenommen werden konnte (z. B. Datei geoeffnet), bleibt abgelegt
            still_filed = {d.uid: d for d in self.docs + self.filed_docs if d.filed and d.path and d.path.exists()}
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
            self.reload_lists()
        if e.get("hide"):
            self._hide_restore(e["hide"])
        if "rot" in e:                                   # Drehung zuruecksetzen (Woerter mitdrehen)
            for f in set(self._rot) | set(e["rot"]):
                for no in set(self._rot.get(f, {})) | set(e["rot"].get(f, {})):
                    if self._rot.get(f, {}).get(no, 0) != e["rot"].get(f, {}).get(no, 0):
                        self._apply_rotation(f, no, e["rot"].get(f, {}).get(no, 0))
        self.docs = [still_filed.get(d.uid) or self._snap(d) for d in e["docs"]]
        back = {d.uid for d in self.docs}
        self.filed_docs = [d for d in self.filed_docs if d.uid not in back]
        for d in self.docs:                             # Originale wieder im Eingang: gehoeren wieder dazu
            if not d.filed:
                self._forgotten.difference_update(p.pdf for p in d.parts)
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
        if on and getattr(self.settings, "lernen_beim_pruefen", True):
            self.learn_confirmed(d)

    def learn_confirmed(self, d: Doc, corrections: bool = True) -> list[str]:
        """Bestaetigtes Dokument (abgehakt bzw. abgelegt) lernen: Logo, KI-Beispiel und - wenn geaendert -
        die Korrekturen wie mit 'Korrekturen lernen'. Unveraenderte Werte werden nicht doppelt gelernt.
        Meldungen landen in self.auto_learned (Oberflaeche: Logfenster)."""
        import json as _json
        sig = _json.dumps(d.values, sort_keys=True, ensure_ascii=False)
        if d.learned_sig == sig:
            return []
        msgs: list[str] = []
        try:
            if self.learn_logo(d):
                msgs.append(f"{d.values.get('Lieferant')}: Logo gemerkt")
            self.learn_example(d)
            if corrections and d.changed():
                msgs += self._learn_corrections(d, quiet=True)
        except Exception:
            pass
        d.learned_sig = sig
        self.auto_learned += msgs
        return msgs

    def set_value(self, i: int, key: str, value: str) -> None:
        d = self.docs[i]
        if key == "Empfaenger" and value.strip():           # z. B. aus dem Scan markiert: 'Markus Zurcher'
            from app.profiles import recipient_for_name
            rec = recipient_for_name(value, self.profile.empfaenger)
            if rec is not None:
                value = rec.name
        if key == "Betrag":
            from app.recognition.fields import calc_amount, is_formula
            if is_formula(value):                       # Rechnung: 12.50+7.30 -> 19.80
                res = calc_amount(value)
                if res is None:
                    raise ValueError(f"Rechnung im Betrag nicht lesbar: «{value.strip()}» "
                                     "(erlaubt: Zahlen, + - * / und Klammern)")
                self.last_calc = f"{value.strip()} = {res:.2f}"
                value = f"{res:.2f}"
        if d.filed or d.values.get(key, "") == value.strip():
            return
        self.checkpoint(f"{key} ändern")
        if key == "Typ" and value.strip() and value.strip() not in self.doctypes:
            from app.recognition.doctype import add_doctype
            if add_doctype(value):                     # neuer Typ: dauerhaft in dokumenttypen.json
                self.learned.append(f"neuer Dokumenttyp '{value.strip()}' angelegt (dokumenttypen.json)")
            self.doctypes = load_doctypes()
        if key == "Lieferant" and value.strip() and value.strip() not in self.known_folders():
            from app.lists import add_supplier
            if add_supplier(value):                    # neuer Lieferant: sofort in der Auswahl
                self.learned.append(f"neuer Lieferant '{value.strip()}' eingetragen (lieferanten.json)")
                self.reload_lists()
        if key == "Leistungsart" and value.strip() and value.strip() not in self.categories:
            from app.lists import add_category              # die Oberflaeche fragt vorher nach
            if add_category(value):
                self.learned.append(f"neue Leistungsart '{value.strip()}' angelegt (kategorien.json)")
                self.categories = load_categories()
        d.values[key] = value.strip()
        self.replan()

    def merge_with_previous(self, i: int) -> None:
        """Dokument i an das vorherige anhaengen (auch aus einer anderen Datei)."""
        if i <= 0 or i >= len(self.docs):
            raise IndexError(i)
        prev, cur = self.docs[i - 1], self.docs[i]
        if prev.filed or cur.filed:
            raise ValueError("abgelegte Dokumente koennen nicht mehr zusammengefuehrt werden")
        from app.formats import keeps_original
        if any(keeps_original(p.pdf) for p in prev.parts + cur.parts):
            raise ValueError("Mails, Office-, Text- und Bilddateien werden als Original abgelegt und lassen sich "
                             "nicht zusammenführen (nur PDFs)")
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
        from app.formats import keeps_original
        if any(keeps_original(p.pdf) for p in d.parts):
            raise ValueError("Mails, Office-, Text- und Bilddateien werden als Original abgelegt und lassen sich "
                             "nicht trennen (nur PDFs)")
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
        with debuglog.timed('Wörter mit Lage', datei=Path(pdf).name, seite=page_no):
            from app.pdf import pagecache
            from app.pdf.tables import page_words
            key = (pdf, page_no)
            if key not in self._words:
                words = pagecache.load_words(pdf, page_no, self.settings, self.use_ocr)
                if words is None:
                    words = page_words(self.local_path(pdf), page_no, self.settings, self.use_ocr)
                    if self.needs_ocr_words(pdf, page_no):  # Texterkennung war noetig: merken
                        pagecache.save_words(pdf, page_no, self.settings, self.use_ocr, words)
                self._words[key] = words
            return self._words[key]

    def needs_ocr_words(self, pdf: Path, page_no: int) -> bool:
        """Wurde die Seite per Texterkennung gelesen (Scan oder unlesbare Schrift)?"""
        pages = self.pages.get(pdf)
        if pages is None:                            # wiederhergestellte Liste: aus dem Seiten-Zwischenspeicher
            try:
                pages = self.pages[pdf] = self.read_pages(pdf)
            except Exception:
                return False
        return len(pages) >= page_no and pages[page_no - 1].method == "ocr"

    def _slip_only(self, pdf: Path, no: int) -> bool:
        """Reine Zahlschein-Seite: dort gibt es keine Positionen (Betragsfelder sind keine Tabelle)."""
        from app.recognition.pagetypes import is_payment_slip_only
        pages = self.pages.get(pdf)
        return bool(pages) and len(pages) >= no and is_payment_slip_only(pages[no - 1].text)

    def page_tables(self, d: Doc, pdf: Path, no: int, only_loaded: bool = False):
        """Tabellen einer Seite: (Liste, Hinweis). Von Hand bearbeitet geht vor, sonst Vorlage/automatisch.

        Gespeichert ist je Seite eine Liste (leer = 'keine Tabelle'); fruehere Fassungen: Table oder None.
        """
        from app.pdf.tables import Table, tables_for
        if (pdf, no) in d.tables:
            v = d.tables[(pdf, no)]
            if v is None or v == []:
                return [], "ausgeschlossen"
            return ([v] if isinstance(v, Table) else list(v)), ""
        if self._slip_only(pdf, no):
            return [], "Zahlschein"
        if only_loaded and (pdf, no) not in self._words:
            return [], "wird gelesen …"
        return tables_for(self.words_for(pdf, no), d.values.get("Lieferant", "")), ""

    def positions_for(self, d: Doc) -> list[tuple[Path, int, object]]:
        """Positionstabellen aller Seiten des Dokuments in der aktuellen Fassung (mehrere je Seite moeglich).

        In der Oberflaeche bearbeitete Tabellen (Bereich, Spalten, Rollen, Zellen) gehen vor; sonst die
        Vorlage des aktuell gewaehlten Lieferanten, sonst die automatische Erkennung.
        """
        out = []
        for pdf, no in d.pages:
            tables, _ = self.page_tables(d, pdf, no)
            out += [(pdf, no, t) for t in tables if t is not None and t.rows]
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
            tables, note = self.page_tables(d, pdf, no, only_loaded)
            tables = [t for t in tables if t is not None and t.rows]
            if not tables:
                notes.append(f"S.{k}: {note or 'keine Tabelle'}")
                continue
            for ti, t in enumerate(tables, 1):
                where = f"{k}" if len(tables) == 1 else f"{k}.{ti}"     # Seite.Tabelle
                notes.append(f"S.{where}: {len(t.rows)} Zeilen ({t.source})")
                head = t.output_header()
                head = [h or f"Spalte {i + 1}" for i, h in enumerate(head)]
                for h in head:
                    if h not in cols:
                        cols.append(h)
                for r in t.output_rows(with_header=False):
                    rows.append({"Seite": where, **dict(zip(head, r))})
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
        if not todo and not (indices is None and self.delete_files):
            return ["Nichts abzulegen (Dokumente zuerst abhaken)."]
        msgs = []
        missing = {r.ablage for r in self.profile.empfaenger if r.ablage and not Path(r.ablage).is_dir()}
        self.checkpoint("Ablegen", kind="ablage")
        writer = Writer(local=self.local.get, settings=self.settings, ocr=self.use_ocr,
                        words_for=lambda pdf, no: self.words_for(pdf, no) if self.needs_ocr_words(pdf, no) else None)
        writer.release = self.release_files
        writer.pages_path = self._pages_for_writer         # gedrehte Seiten aufrecht ablegen
        for i in todo:
            d = self.docs[i]
            if not d.root or not d.target:
                d.status, d.message = "Fehler", "keine Ablage fuer diesen Empfaenger eingestellt"
                continue
            if str(d.root) in missing:
                d.status, d.message = "Fehler", f"Ablage gibt es nicht: {d.root}"
                continue
            paid = d.values.get("Bezahlt", "")
            placed: list = []
            if paid:                                      # Bezahlt-Stempel beim Schreiben (gleiche Datei)
                from app.pdf import stamp
                user, pos, extra = self.stamp_user(), self.stamp_position(d), self._stamp_obstacles(d)
                writer.postprocess = lambda doc, paid=paid, user=user, pos=pos, extra=extra: placed.append(
                    stamp.apply(doc, paid, user, pos, extra))
            try:
                res = writer.file_parts([(p.pdf, p.page_from, p.page_to) for p in d.parts],
                                        d.target.folder, d.target.filename, root=d.root)
            finally:
                writer.postprocess = None
            if placed and placed[-1].note and res.status == "abgelegt":
                res.message = (res.message + "; " if res.message else "") + placed[-1].note
            if paid and res.status == "abgelegt" and d.target.ext != ".pdf":
                res.message = (res.message + "; " if res.message else "") + \
                    "Bezahlt-Stempel nur bei PDF möglich (Original abgelegt)"
            d.status, d.path, d.message = res.status, res.path, res.message
            if res.status == "abgelegt":
                # bestaetigt: lernen, falls nicht schon beim Abhaken (mit diesen Werten) geschehen
                self.learn_confirmed(d, corrections=getattr(self.settings, "lernen_beim_pruefen", True))
                if d.values.get("Steuer") == "ja":
                    d.message = self._file_tax_copy(writer, d)
                if self.copy_dir_for(d):
                    note = self._file_second_copy(writer, d)
                    d.message = f"{d.message}; {note}" if d.message else note
                if self.profile.xml_on(self.settings):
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
        if indices is None:
            msgs += self._delete_marked_files()
        if writer.protocol.exists():
            self.last_protocol = writer.protocol
            self.undo_stack[-1]["protocol"] = writer.protocol
        from app.storage.naming import FS
        FS.clear()                                     # neue Ordner/Dateien in der Ablage
        self.replan()
        return msgs

    def tax_dir(self, d: Doc) -> Path | None:
        """Zielordner der Steuerkopie (None: keine Steuerunterlage oder kein Steuerordner im Profil)."""
        from app.recognition.tax import target_dir
        if d.values.get("Steuer") != "ja":
            return None
        if d.tax_dir_override:
            return Path(d.tax_dir_override)
        return target_dir(self.profile, d.values, d.row.get("text", ""))

    def _file_tax_copy(self, writer: Writer, d: Doc) -> str:
        """Steuerunterlage zusaetzlich in den Steuerordner kopieren. Liefert eine Meldung."""
        folder = self.tax_dir(d)
        if folder is None:
            return "Steuerunterlage: kein Steuerordner im Profil – nur normal abgelegt"
        res = writer.copy_tax(Path(d.path), folder, d.parts[0].pdf, f"{d.parts[0].page_from}-{d.parts[0].page_to}")
        if res.path:
            d.tax_path = res.path
        if res.status == "Fehler":
            return res.message
        return f"Steuerordner: {res.path}" + (" (war schon da)" if res.status != "abgelegt" else "")

    def set_stamp_pos(self, i: int, position: str) -> None:
        """Ort des Bezahlt-Stempels fuer dieses Dokument ('' = wie eingestellt)."""
        d = self.docs[i]
        if d.filed or d.stamp_pos == position:
            return
        self.checkpoint("Ort des Bezahlt-Stempels")
        d.stamp_pos = position

    def drop_filed(self) -> int:
        """Abgelegte Dokumente aus der Liste nehmen (bleiben fuer Rueckgaengig und 'bekannte Dateien' gemerkt).
        Liefert die Anzahl."""
        filed = [d for d in self.docs if d.filed]
        if filed:
            self.filed_docs += filed
            self.docs = [d for d in self.docs if not d.filed]
        return len(filed)

    def _file_second_copy(self, writer: Writer, d: Doc) -> str:
        """Kopie am zweiten Ort (zusaetzlich zu Ablage und Steuerordner). Liefert eine Meldung."""
        folder = Path(self.copy_dir_for(d))
        res = writer.copy_tax(Path(d.path), folder, d.parts[0].pdf, f"{d.parts[0].page_from}-{d.parts[0].page_to}",
                              action="kopie", label="Zweiter Ort")
        if res.path:
            d.copy_path = res.path
        if res.status == "Fehler":
            return res.message
        remember_copy_dir(str(folder))
        return f"Kopie: {res.path}" + (" (war schon da)" if res.status != "abgelegt" else "")

    def set_copy_dir(self, i: int, folder: str) -> None:
        """Zweiten Ort fuer dieses Dokument setzen ('' = keine Kopie); kommt in die Liste der letzten Orte."""
        d = self.docs[i]
        folder = (folder or "").strip()
        if d.filed or (d.copy_dir == folder and d.copy_off == (not folder)):
            return
        self.checkpoint("Zweiter Ort")
        d.copy_dir = folder
        d.copy_off = not folder                       # '' = bewusst keine Kopie (auch keine gelernte)
        if folder:
            remember_copy_dir(folder)

    # ------------------------------------------------------------ Loeschen
    def delete_plan(self, i: int) -> tuple[list[Path], list[Path]]:
        """Was 'Loeschen' entfernen wuerde: (Dateien, behaltene Originale mit weiteren Dokumenten)."""
        from app.formats import origin_of
        d = self.docs[i]
        if d.filed:
            files = [p for p in (d.path, d.xml, d.tax_path, d.copy_path) if p and Path(p).exists()]
            return [Path(p) for p in dict.fromkeys(files)], []
        others = {origin_of(p.pdf) for k, x in enumerate(self.docs) if k != i and not x.filed for p in x.parts}
        files, kept = [], []
        for f in dict.fromkeys(origin_of(p.pdf) for p in d.parts):
            if f in others:
                kept.append(f)                       # weitere offene Dokumente in derselben Datei
            elif Path(f).exists():
                files.append(Path(f))
        return files, kept

    def delete_doc(self, i: int) -> list[str]:
        """Dokument aus der Liste und seine Datei(en) entfernen - wiederherstellbar (Papierkorb bzw. '_Geloescht';
        Rueckgaengig holt Liste und '_Geloescht'-Dateien zurueck).

        Offenes Dokument: das Original im Eingang (nicht, wenn darin noch weitere offene Dokumente stehen).
        Abgelegtes Dokument: die abgelegte Datei samt XML, Steuerkopie und Kopie am zweiten Ort."""
        from app.storage.trash import remove
        d = self.docs[i]
        files, kept = self.delete_plan(i)
        self.checkpoint(f"Löschen: {d.label}")
        entry = self.undo_stack[-1]
        entry["deleted"] = []
        msgs = []
        self.release_files()                         # Vorschau gibt die Dateien frei
        for f in files:
            root = (d.root if d.filed and d.root and fscache_under(f, d.root) else None) or f.parent
            try:
                self.local.forget(f)
                how, moved = remove(f, root, remote=self.local._is_remote(f))
            except Exception as e:
                msgs.append(f"Nicht gelöscht: {f} ({type(e).__name__}: {e})")
                continue
            entry["deleted"].append((f, moved))
            msgs.append(f"Gelöscht: {f}" + (" (Papierkorb)" if how == "papierkorb" else f" -> {moved}"))
            if not d.filed:
                self.forget_file(f)
        for f in kept:
            msgs.append(f"Datei bleibt (enthält weitere Dokumente): {f.name} – nur aus der Liste entfernt")
        del self.docs[i]
        self.replan()
        return msgs or [f"Aus der Liste entfernt: {d.label}"]

    # ------------------------------------------------------------ Ausblenden und Loeschen vormerken
    def _hide_snapshot(self) -> dict:
        return {"hf": set(self.hidden_files), "hp": set(self.hidden_pages), "df": set(self.delete_files),
                "dp": dict(self.delete_pages)}

    def _hide_restore(self, snap: dict) -> None:
        self.hidden_files, self.hidden_pages = set(snap["hf"]), set(snap["hp"])
        self.delete_files, self.delete_pages = set(snap["df"]), dict(snap["dp"])

    def _load_hidden(self, raw: dict) -> None:
        def paths(key):
            return {Path(x) for x in raw.get(key) or [] if isinstance(x, str) and x}
        self.hidden_files, self.delete_files = paths("dateien"), paths("loeschen_dateien")
        self.hidden_pages = set()
        for item in raw.get("seiten") or []:
            try:
                self.hidden_pages.add((Path(item[0]), int(item[1])))
            except (TypeError, ValueError, IndexError):
                pass
        self.delete_pages = {}
        for item in raw.get("loeschen_seiten") or []:
            try:
                self.delete_pages[(Path(item[0]), int(item[1]))] = str(item[2])
            except (TypeError, ValueError, IndexError):
                pass

    def hidden_count(self) -> dict:
        """Wie viel ausgeblendet bzw. zum Loeschen vorgemerkt ist."""
        del_pages = {k for k in self.delete_pages if k[0] not in self.delete_files}
        only_hidden = {k for k in self.hidden_pages if k not in self.delete_pages and k[0] not in self.hidden_files}
        return {"dateien": len(self.hidden_files - self.delete_files), "seiten": len(only_hidden),
                "loeschen_dateien": len(self.delete_files), "loeschen_seiten": len(del_pages)}

    def _drop_pages(self, gone: set[tuple[Path, int]]) -> int:
        """Seiten aus den offenen Dokumenten nehmen; leere Dokumente fallen weg. Liefert Anzahl entfernter Dok."""
        removed, keep = 0, []
        for d in self.docs:
            if d.filed or not any(pg in gone for pg in d.pages):
                keep.append(d)
                continue
            rest = [pg for pg in d.pages if pg not in gone]
            if not rest:
                removed += 1
                continue
            d.parts = self._parts_of(rest)
            d.checked = False
            for k in [k for k in d.tables if k in gone]:
                d.tables.pop(k, None)
            keep.append(d)
        self.docs = keep
        return removed

    def _file_pages(self, f: Path) -> set[tuple[Path, int]]:
        """Alle bekannten Seiten einer Datei (aus den Dokumenten der Liste und dem Seiten-Speicher)."""
        out = {pg for d in self.docs for pg in d.pages if pg[0] == f}
        out |= {(f, k + 1) for k in range(len(self.pages.get(f) or []))}
        return out

    def hide(self, i: int, what: str = "dokument", page: int | None = None, delete: bool = False) -> list[str]:
        """Seite, Dokument oder ganze Datei ausblenden (delete=True: zusaetzlich zum Loeschen vormerken).

        what: 'seite' (page = Seitenindex im Dokument, 0-basiert), 'dokument' oder 'datei' (Datei der Seite
        page bzw. der ersten Seite). Ausgeblendetes kommt mit 'Neu einlesen' zurueck. Zum Loeschen
        Vorgemerktes wird beim Ablegen ausgefuehrt: Dateien in den Papierkorb, Seiten/Dokumente beim
        Archivieren aus dem Original genommen und daneben als eigene PDF mit Vermerk abgelegt."""
        from app.formats import keeps_original, origin_of
        d = self.docs[i]
        if d.filed:
            raise ValueError("Abgelegte Dokumente lassen sich nicht ausblenden (zuerst Rückgängig)")
        pages = d.pages
        k = min(max(page or 0, 0), len(pages) - 1)
        if what == "seite":
            chosen = [pages[k]]
        elif what == "datei":
            chosen = [pages[k]]
        else:
            chosen = list(pages)
        files = {origin_of(f) for f, _ in chosen}
        # Mails, Office, Bilder: nur als ganze Datei; Seiten sind dort nicht einzeln abzulegen
        whole = what == "datei" or any(keeps_original(f) for f, _ in chosen)
        verb = "Zum Löschen vorgemerkt" if delete else "Ausgeblendet"
        ref = (d.target.filename if d.target else "") or d.label
        self.checkpoint(f"{'Löschen' if delete else 'Ausblenden'}: {what} – {d.label}")
        msgs = []
        if whole:
            for f in files:
                related = {f} | {p.pdf for x in self.docs for p in x.parts if origin_of(p.pdf) == f}
                gone = set().union(*(self._file_pages(r) for r in related))
                self._drop_pages(gone)
                self.hidden_files.add(f)
                if delete:
                    self.delete_files.add(f)
                self.hidden_pages -= {pg for pg in self.hidden_pages if origin_of(pg[0]) == f}
                for key in [key for key in self.delete_pages if origin_of(key[0]) == f]:
                    self.delete_pages.pop(key, None)
                msgs.append(f"{verb} (Datei): {f.name}")
        else:
            gone = set(chosen)
            self._drop_pages(gone)
            self.hidden_pages |= gone
            if delete:
                for pg in gone:
                    self.delete_pages[pg] = ref
            nums = ", ".join(str(n) for _, n in sorted(gone))
            msgs.append(f"{verb}: {'Seite' if len(gone) == 1 else 'Seiten'} {nums} – {d.label}")
            # alle Seiten einer Datei weg und nichts davon abgelegt: dann gilt es fuer die ganze Datei
            for f in {f for f, _ in gone}:
                if any(p.pdf == f for x in self.docs + self.filed_docs for p in x.parts):
                    continue
                pgs = {pg for pg in self.hidden_pages if pg[0] == f}
                if not (self._file_pages(f) - pgs):          # keine Seite der Datei mehr in der Liste
                    self.hidden_files.add(f)
                    if all(pg in self.delete_pages for pg in pgs):
                        self.delete_files.add(f)
                    self.hidden_pages -= pgs
                    for pg in pgs:
                        self.delete_pages.pop(pg, None)
        self.replan()
        if delete:
            msgs.append("Wird beim Ablegen der Abgehakten gelöscht (bis dahin: Neu einlesen oder Strg+Z).")
        return msgs

    def reread_hidden(self, include_deleted: bool = True) -> list[Path]:
        """'Neu einlesen': Ausgeblendetes wieder anzeigen. Liefert die Dateien, die neu erkannt werden muessen
        (ganze Dateien); einzelne Seiten kommen sofort als eigene Dokumente zurueck."""
        self.checkpoint("Neu einlesen")
        files = set(self.hidden_files) if include_deleted else set(self.hidden_files - self.delete_files)
        pages = {pg for pg in self.hidden_pages if include_deleted or pg not in self.delete_pages}
        self.hidden_files -= files
        self.hidden_pages -= pages
        if include_deleted:
            self.delete_files -= files
            for pg in pages:
                self.delete_pages.pop(pg, None)
        for f in files:                                   # ganze Datei: neu lesen und erkennen
            self.pages.pop(f, None)
            self._restored_files.discard(f)
        new_docs = []
        by_file: dict[Path, list[int]] = {}
        for f, n in sorted(pages):
            if f not in files:
                by_file.setdefault(f, []).append(n)
        for f, nums in by_file.items():
            for part in self._parts_of([(f, n) for n in nums]):
                try:
                    new_docs.append(self._doc_from_row([part], self._analyze_parts([part], ki=False)))
                except Exception as e:                    # Datei weg/kaputt: Seite bleibt eben weg
                    self.errors.append((f, f"Seite {part.page_from}: {type(e).__name__}: {e}"))
        for nd in new_docs:
            self.insert_sorted([nd])
        self.replan()
        return sorted(files, key=natural_key)

    def _delete_marked_files(self) -> list[str]:
        """Beim Ablegen: zum Loeschen vorgemerkte ganze Dateien in den Papierkorb (bzw. '_Geloescht')."""
        from app.storage.trash import remove
        if not self.delete_files:
            return []
        entry = self.undo_stack[-1] if self.undo_stack else {}
        entry.setdefault("deleted", [])
        msgs = []
        self.release_files()
        for f in sorted(self.delete_files):
            try:
                if not f.exists():
                    msgs.append(f"Zum Löschen vorgemerkt, aber nicht mehr da: {f}")
                else:
                    self.local.forget(f)
                    how, moved = remove(f, self.input_dir or f.parent, remote=self.local._is_remote(f))
                    entry["deleted"].append((f, moved))
                    msgs.append(f"Gelöscht: {f}" + (" (Papierkorb)" if how == "papierkorb" else f" -> {moved}"))
            except Exception as e:
                msgs.append(f"Nicht gelöscht: {f} ({type(e).__name__}: {e})")
                continue
            self.delete_files.discard(f)
            self.hidden_files.discard(f)
            self.forget_file(f)
        return msgs

    def stamp_user(self) -> str:
        """Name im Bezahlt-Stempel (Profil, allgemeine Einstellung oder Windows-Benutzer)."""
        return self.profile.stamp_user(self.settings)

    def stamp_position(self, d: Doc) -> str:
        return d.stamp_pos or getattr(self.settings, "stempel_ort", "") or "automatisch"

    def _stamp_obstacles(self, d: Doc) -> list:
        """Scan: Woerter der Texterkennung auf der ersten Seite (sonst sieht der Stempel nur das Pixelbild)."""
        if not d.parts:
            return []
        pdf, no = d.parts[0].pdf, d.parts[0].page_from
        try:
            return list(self.words_for(pdf, no)) if self.needs_ocr_words(pdf, no) else []
        except Exception:
            return []

    def stamp_filed(self, i: int, date: str, position: str | None = None) -> str:
        """Bezahlt-Stempel auf ein bereits abgelegtes PDF setzen ('' = entfernen). Liefert eine Meldung.
        position: Ort ('' / None = wie beim Dokument eingestellt)."""
        from app.pdf import stamp
        d = self.docs[i]
        if not d.filed or not d.path or Path(d.path).suffix.lower() != ".pdf" or not Path(d.path).exists():
            return "Stempel nur auf abgelegte PDF-Dateien"
        if position is not None:
            d.stamp_pos = position
        pos, user = self.stamp_position(d), self.stamp_user()
        try:
            where = stamp.stamp_file(d.path, date, user, pos)
            for extra in (d.tax_path, d.copy_path):            # Steuerkopie und zweiter Ort gleich mit
                if extra and Path(extra).exists():
                    stamp.stamp_file(extra, date, user, pos)
        except Exception as e:
            return f"Stempel nicht möglich: {type(e).__name__}: {e}"
        d.values["Bezahlt"] = date
        if not date:
            return f"Bezahlt-Stempel entfernt: {d.path}"
        return f"Bezahlt-Stempel {date} gesetzt ({where.where}): {d.path}" + (f"\n⚠ {where.note}" if where.note else "")

    def add_tax_marker(self, i: int, text: str) -> str:
        """Text aus dem PDF als Steuer-Marker merken und das Dokument als Steuerunterlage markieren."""
        from app.recognition.tax import add_marker
        d = self.docs[i]
        if d.filed:
            return ""
        self.checkpoint("Steuer-Marker übernehmen")            # Rueckgaengig: Marker und Haken
        m = add_marker(text)
        if m:
            d.values["Steuer"] = "ja"
        else:
            self.undo_stack.pop()
        return m

    def learn_doc(self, i: int) -> list[str]:
        """Korrekturen dieses Dokuments merken (gelernt.json, lieferanten.json).

        Danach erkennt 'Neu erkennen' (und jede spaetere Erkennung) diese Werte selbst.
        """
        d = self.docs[i]
        self.checkpoint("Korrekturen lernen")
        msgs = self._learn_corrections(d)
        try:
            if self.learn_logo(d):
                msgs.append(f"{d.values.get('Lieferant')}: Logo gemerkt")
            if self.learn_example(d):
                msgs.append("als Beispiel für die KI gemerkt")
        except Exception:
            pass
        self.supplier_settings = load_supplier_settings()
        self.aliases = supplier_aliases(self.supplier_settings)
        return msgs

    def _learn_corrections(self, d: Doc, quiet: bool = False) -> list[str]:
        """Regeln, Beschriftungen, Lagen, Namen und IBAN aus den Korrekturen (gelernt.json, lieferanten.json)."""
        from app.recognition.learned import learn
        msgs = learn(d.values, d.detected, d.row, d.row.get("text", ""), zones=self.zones_for(d))
        if quiet:
            msgs = [m for m in msgs if not m.startswith(("Keine Änderungen", "Nichts gelernt"))]
            self.supplier_settings = load_supplier_settings()
            self.aliases = supplier_aliases(self.supplier_settings)
        return msgs

    def zones_for(self, d: Doc) -> dict:
        """Lage der korrigierten Werte: markierter Bereich, sonst dort, wo der Wert im Dokument steht."""
        from app.recognition.layout import locate_value, zone_from_rect
        from app.recognition.learned import LABEL_FIELDS
        zones = {}
        pages = d.pages
        for key in LABEL_FIELDS:
            new = d.values.get(key, "")
            if not new or new == d.detected.get(key, ""):
                continue
            try:
                pick = d.picks.get(key)
                if pick and (pick[0], pick[1]) in pages:
                    lay = self.layout_for(pick[0], pick[1])
                    if lay:
                        zones[key] = zone_from_rect(lay, pick[2], pages.index((pick[0], pick[1])) + 1)
                    continue
                for k, (pdf, no) in enumerate(pages[:3], 1):      # Wert auf den ersten Seiten suchen
                    lay = self.layout_for(pdf, no)
                    rect = locate_value(lay, key, new) if lay else None
                    if rect:
                        zones[key] = zone_from_rect(lay, rect, k)
                        break
            except Exception:                         # Lage ist nur ein Zusatz zum Lernen
                continue
        return zones

    def archive_root(self) -> Path | None:
        if self.profile.archiv:
            return Path(self.profile.archiv)
        return self.input_dir / "_Archiv" if self.input_dir else None

    def _archive(self, writer: Writer) -> list[str]:
        root = self.archive_root()
        if root is None:
            return []
        msgs = []
        from app.formats import is_attachment, origin_of
        cands = list(self.pages) + [origin_of(p.pdf) for d in self.docs + self.filed_docs for p in d.parts]
        for pdf in dict.fromkeys(cands):
            if is_attachment(pdf):                      # ausgepackter Anhang: die Mail wird archiviert
                continue
            docs = [d for d in self.docs + self.filed_docs if any(origin_of(p.pdf) == pdf for p in d.parts)]
            if not pdf.exists() or not docs or not all(d.filed for d in docs):
                continue
            res = writer.archive(pdf, root)
            gone = sorted(n for (f, n) in self.delete_pages if f == pdf)
            if res.status == "archiviert" and gone and str(pdf).lower().endswith(".pdf"):
                refs = list(dict.fromkeys(self.delete_pages[(pdf, n)] for n in gone))
                r2 = writer.remove_pages(res.path, gone, " + ".join(refs))
                msgs.append(f"Gelöschte Seiten von {pdf.name}: " + (r2.message or r2.status))
            if res.status == "archiviert":
                for n in gone:
                    self.delete_pages.pop((pdf, n), None)
                self.hidden_pages = {k for k in self.hidden_pages if k[0] != pdf}
                self.forget_file(pdf)                   # archiviert: kommt sie zurueck, ist sie wieder neu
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


# ---------------------------------------------------------------- zweiter Ort: letzte Ordner
COPY_HISTORY = 20


def copy_history() -> list[str]:
    """Die letzten Ordner fuer 'zweiter Ort' (neueste zuerst)."""
    st = Settings.load()
    return [str(x) for x in (getattr(st, "kopie_verlauf", None) or []) if str(x).strip()][:COPY_HISTORY]


def remember_copy_dir(folder: str) -> None:
    folder = (folder or "").strip()
    if not folder:
        return
    st = Settings.load()
    key = os.path.normcase(os.path.normpath(folder))
    old = [x for x in (st.kopie_verlauf or []) if os.path.normcase(os.path.normpath(str(x))) != key]
    st.kopie_verlauf = ([folder] + old)[:COPY_HISTORY]
    st.save()


def fscache_under(path, root) -> bool:
    """Liegt path unter root? (ohne Laufwerkszugriff)"""
    from app import fscache
    return fscache.norm(path).startswith(fscache.norm(root) + os.sep)
