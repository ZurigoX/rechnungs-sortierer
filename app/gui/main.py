"""Hauptfenster: Dokumentliste (Reihenfolge der Verarbeitung) | Seitenvorschau | Angaben / Positionen.

Start:  python -m app.gui
"""
from __future__ import annotations

import sys
import time
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QThread, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QInputDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QMenu, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QStyledItemDelegate,
                               QTableView, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from app.gui.pageview import PageView
from app import debuglog
from app.gui.geometry import remember_geometry
from app.gui.preload import DocCache, ImageCache, Preloader, render_image
from app.gui.positions import PositionsPanel
from app.pdf.reader import PdfProblem
from app.profiles import load_profiles, remember_last_profile, startup_profile
from app.session import FIELDS, Doc, Session, normalize_value
from app.settings import Settings
from app import __version__

VERSION = __version__.split()[0]

COLUMNS = ["✓", "Datei / Seiten", "Empfänger", "Typ", "Lieferant", "Datum", "Leistung", "Betrag", "Ziel", "Status"]
VALUE_COL = {2: "Empfaenger", 3: "Typ", 4: "Lieferant", 5: "Datum", 6: "Leistung", 7: "Betrag"}
LABELS = {"Empfaenger": "Empfänger", "Waehrung": "Währung", "Steuer": "Steuerunterlage",
          "Stempelort": "Ort des Bezahlt-Stempels"}
COLUMN_KEYS = {COLUMNS[c]: k for c, k in VALUE_COL.items()}
# Kurze Erklaerung je Feld (Mouseover auf Beschriftung und Feld)
HELP = {
    "Empfaenger": "An wen das Dokument gerichtet ist. Bestimmt die Ablage (jeder Empfänger hat seine eigene).\n"
                  "'?' = nicht eindeutig erkannt.",
    "Lieferant": "Wer das Dokument geschickt hat: Firma, Amt, Arztpraxis, Person.\n"
                 "Ist zugleich der Ordner in der Ablage. Ein neuer Name legt einen neuen Lieferanten an.",
    "Typ": "Was für ein Papier: Rechnung, Mahnung, Gutschrift, Vertrag, Police, Kontoauszug …\n"
           "Bestimmt den Unterordner (z. B. 'Rechnungen').",
    "Leistungsart": "Budget-Rubrik: WOFÜR das Geld ausgegeben wurde (Strom, Krankenkasse, Auto, Gesundheit …).\n"
                    "Wenige, feste Einträge – bearbeiten unter Listen › Leistungsarten.",
    "Leistung": "WAS genau – kurz und neutral, z. B. 'Internet + TV', 'Halbtax-Abo', 'Prämie Grundversicherung'.\n"
                "Kommt in den Dateinamen.",
    "Zusatz": "Freier Zusatz für den Dateinamen, z. B. die Behandlung beim Arzt ('Knie MRI').\n"
              "Wird nicht gelernt; mit 'PDF' aus dem Dokument markierbar. Leer = fällt im Namen weg.",
    "Nummer": "Rechnungs- bzw. Dokumentnummer (nicht die Kunden- oder Vertragsnummer).",
    "Datum": "Datum des Dokuments (Rechnungsdatum), Format jjjj.mm.tt.",
    "Leistungsdatum": "Tag oder Zeitraum der Leistung, z. B. 2026.12.01-2026.12.31.",
    "Betrag": "Zu bezahlender Gesamtbetrag, z. B. 56.45 (Gutschrift: negativ).\n"
              "Rechnen geht: 12.50+7.30, 3*19.90, (100-20)/2 – Enter rechnet aus.\n"
              "Aus dem PDF: mit gedrückter Strg-Taste weitere Beträge markieren = dazuzählen.",
    "Waehrung": "Währung des Betrags: CHF, EUR, USD …",
}
C_FILED, C_ERROR, C_UNSURE = QColor("#d9f2d9"), QColor("#f8d0d0"), QColor("#fff4c2")
C_GROUP = (QColor("#ffffff"), QColor("#e8eef6"))
C_TEXT = QColor("#000000")
EDIT_COLS = {2: "Empfaenger", 3: "Typ", 4: "Lieferant", 5: "Datum", 6: "Leistung", 7: "Betrag"}


def light_palette() -> QPalette:
    """Immer helles Farbschema mit dunkler Schrift (auch wenn Windows auf 'dunkel' steht)."""
    p = QPalette()
    for role, col in ((QPalette.ColorRole.Window, "#f0f0f0"), (QPalette.ColorRole.WindowText, "#000000"),
                      (QPalette.ColorRole.Base, "#ffffff"), (QPalette.ColorRole.AlternateBase, "#f3f6fa"),
                      (QPalette.ColorRole.Text, "#000000"), (QPalette.ColorRole.Button, "#e6e6e6"),
                      (QPalette.ColorRole.ButtonText, "#000000"), (QPalette.ColorRole.ToolTipBase, "#ffffe0"),
                      (QPalette.ColorRole.ToolTipText, "#000000"), (QPalette.ColorRole.Highlight, "#2f6fd0"),
                      (QPalette.ColorRole.HighlightedText, "#ffffff"), (QPalette.ColorRole.PlaceholderText, "#777777"),
                      (QPalette.ColorRole.Link, "#1a56c4")):
        p.setColor(role, QColor(col))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#9a9a9a"))
    return p


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setPalette(light_palette())


# ---------------------------------------------------------------- Liste
class DocModel(QAbstractTableModel):
    checkedChanged = Signal()
    valueEdited = Signal(int)
    failed = Signal(str)             # z. B. Rechnung im Betrag nicht lesbar

    def __init__(self, session: Session):
        super().__init__()
        self.s = session
        self._groups: list[int] | None = None

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.s.docs)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            key = COLUMN_KEYS.get(COLUMNS[section])
            return HELP.get(key) if key else None
        return None

    def flags(self, index):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if not self.s.docs[index.row()].filed:
            if index.column() == 0:
                f |= Qt.ItemFlag.ItemIsUserCheckable
            elif index.column() in EDIT_COLS:
                f |= Qt.ItemFlag.ItemIsEditable          # Doppelklick oder F2: Wert direkt in der Liste aendern
        return f

    def _group(self, row: int) -> int:
        """Wechselnde Hintergrundfarbe je Datei: Dokumente einer Datei stehen erkennbar zusammen."""
        docs = self.s.docs
        if self._groups is None or len(self._groups) != len(docs):
            g, prev, out = 0, None, []
            for d in docs:
                pdf = d.parts[0].pdf
                if prev is not None and pdf != prev:
                    g += 1
                prev = pdf
                out.append(g % 2)
            self._groups = out
        return self._groups[row]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        d: Doc = self.s.docs[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and c == 0:
            return Qt.CheckState.Checked if (d.checked or d.filed) else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.EditRole and c in EDIT_COLS:
            return d.values.get(EDIT_COLS[c], "")
        if role == Qt.ItemDataRole.ForegroundRole:
            return QBrush(C_TEXT)
        if role == Qt.ItemDataRole.DisplayRole:
            if c == 1:
                return d.label
            if c in VALUE_COL:
                return d.values.get(VALUE_COL[c], "")
            if c == 8:
                return d.target.relative() if d.target else ""
            if c == 9:
                return d.status + (" ✎" if d.changed() and not d.filed else "")
        if role == Qt.ItemDataRole.BackgroundRole:
            if d.filed:
                return QBrush(C_FILED)
            if d.status == "Fehler":
                return QBrush(C_ERROR)
            if c in VALUE_COL and VALUE_COL[c] in d.unsure():
                return QBrush(C_UNSURE)
            return QBrush(C_GROUP[self._group(index.row())])
        if role == Qt.ItemDataRole.ToolTipRole:
            tips = []
            if d.unsure():
                tips.append("Bitte prüfen: " + ", ".join(LABELS.get(k, k) for k in d.unsure()))
            if d.message:
                tips.append(d.message)
            if d.path:
                tips.append(str(d.path))
            return "\n".join(tips) or None
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role == Qt.ItemDataRole.EditRole and index.column() in EDIT_COLS:
            d = self.s.docs[index.row()]
            if d.filed:
                return False
            try:
                self.s.set_value(index.row(), EDIT_COLS[index.column()], str(value))
            except ValueError as e:
                self.failed.emit(str(e))
                return False
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.s.docs) - 1, len(COLUMNS) - 1))
            self.valueEdited.emit(index.row())
            return True
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0:
            d = self.s.docs[index.row()]
            if d.filed:
                return False
            self.s.set_checked(index.row(), Qt.CheckState(value) == Qt.CheckState.Checked)
            self.dataChanged.emit(index, index)
            self.checkedChanged.emit()
            return True
        return False

    def refresh(self) -> None:
        self._groups = None
        self.beginResetModel()
        self.endResetModel()

    def append(self, docs: list) -> None:
        """Neue Dokumente anhaengen, ohne die Auswahl zu verlieren (waehrend des Erkennens)."""
        old = len(self.s.docs)
        self._groups = None
        if docs:
            self.beginInsertRows(QModelIndex(), old, old + len(docs) - 1)
            self.s.add(docs)
            self.endInsertRows()
        if self.s.docs:                     # Ziele koennen sich verschoben haben (_2 ...)
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.s.docs) - 1, len(COLUMNS) - 1))


class ListDelegate(QStyledItemDelegate):
    """Bearbeiten in der Liste: Auswahl fuer Empfaenger/Typ, Auswahl mit freier Eingabe fuer den Lieferanten."""

    def __init__(self, window: "MainWindow"):
        super().__init__(window)
        self.w = window

    def createEditor(self, parent, option, index):
        key = EDIT_COLS.get(index.column())
        s = self.w.session
        items = {"Empfaenger": s.recipients(), "Typ": s.doctype_names(), "Lieferant": s.known_folders()}.get(key)
        if items is None:
            return super().createEditor(parent, option, index)
        cb = QComboBox(parent)
        cb.addItems(items)
        cb.setEditable(key in ("Lieferant", "Typ"))     # neuer Lieferant = neuer Ordner, neuer Typ wird gemerkt
        return cb

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            val = index.data(Qt.ItemDataRole.EditRole) or ""
            if editor.findText(val) < 0 and val:
                editor.addItem(val)
            editor.setCurrentText(val)
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText(), Qt.ItemDataRole.EditRole)
        else:
            super().setModelData(editor, model, index)


# ---------------------------------------------------------------- Erkennen im Hintergrund
class _Cancelled(Exception):
    """Erkennen abgebrochen (Profilwechsel, anderer Eingang) - zwischen zwei Seiten."""


class AnalyzeThread(QThread):
    fileDone = Signal(list, int, int, str)
    fileFailed = Signal(str, str)
    pageProgress = Signal(int, int, int, int, int, int, str)   # Seite, Seiten, Datei, Dateien, gesamt fertig, gesamt, Name
    status = Signal(str)            # Meldung (auch ins Logfenster)
    phase = Signal(str)             # nur Anzeige neben dem Balken (z. B. 'Dokument 3 von 20 wird erkannt')
    collected = Signal(list, str)   # eingelesene Dateien, Hinweis (wenn das Einlesen im Hintergrund lief)

    def __init__(self, session: Session, pdfs: list[Path] | None, collect_dir: Path | None = None):
        super().__init__()
        from app.cancel import CancelToken
        self.session, self.pdfs, self.stop = session, pdfs, False
        self.collect_dir = collect_dir
        self.token = CancelToken()               # trennt eine laufende KI-Anfrage beim Abbrechen sofort
        self.user_cancelled = False              # Esc / 'Abbrechen' (nicht Profilwechsel)

    def cancel(self, by_user: bool = False) -> None:
        """Anhalten: nach der aktuellen Seite; eine laufende KI-Anfrage wird sofort getrennt."""
        self.stop = True
        self.user_cancelled = self.user_cancelled or by_user
        self.token.cancel()

    def run(self) -> None:
        from app.cancel import active as cancellable
        with cancellable(self.token):
            self._run()

    def _run(self) -> None:
        import pymupdf
        if self.pdfs is None:            # Eingang im Hintergrund lesen (Netzlaufwerk kann langsam sein)
            self.phase.emit("Eingang wird gelesen …")
            try:
                self.pdfs = self.session.collect(self.collect_dir)
            except Exception as e:                   # Laufwerk weg, ungueltiger Pfad ...: melden, nicht abbrechen
                self.pdfs, self.session.collect_note = [], f"Eingang nicht lesbar: {e}"
            self.collected.emit(list(self.pdfs), self.session.collect_note or "")
            if not self.pdfs or self.stop:
                return
        n = len(self.pdfs)
        counts = []
        for k, pdf in enumerate(self.pdfs, 1):
            if self.session.local._is_remote(pdf):
                self.status.emit(f"Datei {k} von {n} wird vom Netzlaufwerk geholt: {pdf.name}")
            try:
                with pymupdf.open(str(self.session.local_path(pdf))) as d:
                    counts.append(d.page_count)
            except Exception:
                counts.append(1)
        total, done = sum(counts), 0
        for k, pdf in enumerate(self.pdfs, 1):
            if self.stop:
                break
            pages = counts[k - 1]

            def prog(i, _total, k=k, base=done, pages=pages, name=pdf.name):
                if self.stop:                    # nicht erst nach der ganzen Datei (30 Seiten OCR) anhalten
                    raise _Cancelled
                self.pageProgress.emit(min(i + 1, pages), pages, k, n, base + i, total, name)
            def stat(text: str) -> None:
                if self.stop:
                    raise _Cancelled
                self.phase.emit(text)
            from app.cancel import Cancelled as _KiCancelled
            try:
                docs = self.session.analyze_pdf(pdf, progress=prog, status=stat)
                self.fileDone.emit(docs, k, len(self.pdfs), pdf.name)
            except (_Cancelled, _KiCancelled):
                break
            except PdfProblem as e:
                self.fileFailed.emit(pdf.name, str(e))
            except Exception as e:  # eine kaputte Datei darf den Lauf nicht beenden
                self.fileFailed.emit(pdf.name, f"{type(e).__name__}: {e}")
            done += pages


class KiBackfill(QObject):
    """KI im Hintergrund: fragt die beim Erkennen vorgemerkten Dokumente nacheinander (Session.ki_row).

    Die Liste ist schon da und bedienbar; jedes Ergebnis wird sofort uebernommen, sofern das Dokument noch nicht
    angefasst wurde. Eigener Python-Thread (daemon): eine Anfrage kann ohne Grafikkarte Minuten dauern und laesst
    sich nicht abbrechen - das Schliessen der App darf darauf nicht warten."""

    rowReady = Signal(object, int, object)      # Session, uid, Ergebnis
    progress = Signal(object, int, int)         # Session, fertig, gesamt
    finishedAll = Signal(object, int)           # Session, Anzahl gefragt

    def __init__(self, session: Session, uids: list[int]):
        super().__init__()
        import threading
        from app.cancel import CancelToken
        self.session, self.uids, self.stop = session, list(uids), False
        self.token = CancelToken()               # Abbrechen trennt die laufende Anfrage - Ollama hoert dann auf
        self._thread = threading.Thread(target=self._run, daemon=True, name="ki-hintergrund")

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def cancel(self) -> None:
        self.stop = True
        self.token.cancel()

    def _run(self) -> None:
        from app.cancel import active as cancellable
        with cancellable(self.token):
            self._run_all()

    def _run_all(self) -> None:
        from app.cancel import Cancelled as _KiCancelled
        n, asked = len(self.uids), 0
        for k, uid in enumerate(self.uids):
            if self.stop or not self.session.ki.active:
                break
            self.progress.emit(self.session, k, n)
            try:
                row = self.session.ki_row(uid)
            except _KiCancelled:
                break
            except Exception as e:                 # ein Dokument darf den Rest nicht aufhalten
                debuglog.log("KI im Hintergrund: Fehler", uid=uid, fehler=f"{type(e).__name__}: {e}")
                row = None
            if row is not None:
                asked += 1
                if not self.stop:
                    self.rowReady.emit(self.session, uid, row)
        self.finishedAll.emit(self.session, asked)


class RowLoader(QThread):
    """Berechnet Erkennungs-Ergebnisse wiederhergestellter Dokumente nacheinander im Hintergrund."""
    ready = Signal(int)              # uid

    def __init__(self):
        super().__init__()
        import threading
        self._queue: list = []
        self._cv = threading.Condition()
        self.stop = False

    def add(self, d) -> None:
        with self._cv:
            if all(x is not d for x in self._queue):
                self._queue.insert(0, d)              # zuletzt angezeigtes zuerst
            self._cv.notify()

    def run(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self.stop:
                    self._cv.wait(1.0)
                if self.stop:
                    return
                d = self._queue.pop(0)
            try:
                with debuglog.timed("Erkennung nachladen", dokument=d.label):
                    d.row._load()
                self.ready.emit(d.uid)
            except Exception:
                pass

    def finish(self) -> None:
        with self._cv:
            self.stop = True
            self._cv.notify()


class NewFilesThread(QThread):
    """Neue Dateien im Eingang suchen (Netzlaufwerk: nicht im Hauptfenster). done(fertige, noch geschrieben)."""
    done = Signal(list, bool, object)            # fertige neue, noch geschrieben, ganze Liste (None: Fehler)

    def __init__(self, session: Session, folder: Path, known: set, prev: dict | None = None, force: bool = False):
        super().__init__()
        self.session, self.folder, self.known = session, folder, known
        self.seconds = 0.0
        self.prev = dict(prev or {})          # Netzlaufwerk: Stand neuer Dateien bei der letzten Suche
        self.stamps: dict = {}
        self.force = force

    def run(self) -> None:
        import time
        from app import fscache
        ready, busy, listing = [], False, None
        t0 = time.monotonic()
        try:
            listing = self.session.collect(self.folder)
            if not listing and not self.folder.is_dir():
                listing = None                           # Eingang nicht erreichbar: nichts daraus schliessen
            import os
            remote = self.session.local._is_remote(self.folder)
            for p in listing:
                if p in self.known:
                    continue
                try:
                    # Netzlaufwerk: neue Dateien frisch fragen (die Ordnerliste des Servers kann Sekunden alt sein)
                    st = os.stat(p) if remote else fscache.stat(p)
                except OSError:
                    continue
                stamp = (st.st_size, st.st_mtime_ns)
                self.stamps[p] = stamp
                if not self.force and self.session.not_ready.get(p, ()) == stamp:
                    continue                             # schon ohne Seiten gelesen und seither unveraendert
                stable = not remote or self.prev.get(p) == stamp   # Netz: zweimal gleich gross = fertig
                if st.st_size > 0 and time.time() - st.st_mtime > 2 and stable:
                    ready.append(p)
                else:
                    busy = True                          # Scanner schreibt noch
        except Exception:                                # Eingang weg/ungueltig: einfach nichts Neues
            listing = None
        self.seconds = time.monotonic() - t0
        self.done.emit(ready, busy, listing)


class FoldersThread(QThread):
    """Lieferanten-Ordner der Ablagen im Hintergrund lesen (Netzlaufwerk)."""
    done = Signal()

    def __init__(self, session: Session):
        super().__init__()
        self.session = session

    def run(self) -> None:
        try:
            with debuglog.timed("Lieferanten-Ordner lesen"):
                self.session.known_folders()
        except Exception:
            pass
        self.done.emit()


class StartupThread(QThread):
    """Start/Profilwechsel im Hintergrund: gibt es den Eingang? Gespeicherte Liste laden (prueft jede Datei auf
    dem Netzlaufwerk). done('fehlt' | 'liste' | 'neu', neue Dateien)."""
    done = Signal(str, object)

    def __init__(self, session: Session, folder: Path):
        super().__init__()
        self.session, self.folder = session, folder

    def run(self) -> None:
        try:
            if not self.folder.is_dir():
                self.done.emit("fehlt", None)
                return
            try:
                self.session.known_folders()         # Lieferanten-Ordner fuer die Auswahl (Netzlaufwerk)
            except Exception:
                pass
            pending = self.session.restore_state()
            if pending is not None:                  # Dateien der Liste schon jetzt lokal holen (Vorschau)
                files = list(dict.fromkeys(p.pdf for d in self.session.docs if not d.filed for p in d.parts))

                def fetch(pdf):
                    try:
                        self.session.local.get(pdf)
                    except Exception:
                        pass
                # Kopieren mehrere gleichzeitig: beim Netzlaufwerk bremst vor allem die Wartezeit je Datei
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=4) as ex:
                    list(ex.map(fetch, files))
                for pdf in files:                    # Vorschau-PDF (Office ueber Word: nacheinander)
                    try:
                        self.session.local_path(pdf)
                    except Exception:
                        pass
        except OSError:
            self.done.emit("fehlt", None)
            return
        except Exception as e:                       # nie haengen bleiben: melden (sonst wartet das Fenster ewig)
            self.error = f"{type(e).__name__}: {e}"
            self.done.emit("fehler", None)
            return
        self.done.emit("neu" if pending is None else "liste", pending)


def _guarded(label: str):
    """Aktion, die Ordner/Dateien beruehrt: fehlt ein Pfad (Laufwerk nicht verbunden, Ordner umbenannt, keine
    Rechte, ungueltiger Name), gibt es eine Meldung statt eines Absturzes."""
    def deco(fn):
        import functools

        @functools.wraps(fn)
        def wrap(self, *a, **k):
            try:
                return fn(self, *a, **k)
            except (OSError, ValueError) as e:
                where = getattr(e, "filename", None)
                msg = f"{label}: {type(e).__name__}: {e}" + (f"\n({where})" if where and str(where) not in str(e) else "")
                try:
                    QApplication.restoreOverrideCursor()
                    self.say("⚠ " + msg)
                    self.warn(label, msg + "\n\nIst das Laufwerk verbunden und der Ordner vorhanden?")
                except Exception:
                    pass
                return None
        return wrap
    return deco


def _timed_method(label: str):
    """Dauer einer Methode im Debug-Protokoll (Hauptfenster: '!! LANGSAM' ab 0.5 s)."""
    def deco(fn):
        import functools
        import inspect
        params = list(inspect.signature(fn).parameters.values())
        var = any(p.kind == p.VAR_POSITIONAL for p in params)
        npos = sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params)

        @functools.wraps(fn)
        def wrap(*a, **k):
            if not var:
                a = a[:npos]              # Qt uebergibt ggf. mehr Signal-Argumente als die Methode nimmt
            with debuglog.timed(label):
                return fn(*a, **k)
        return wrap
    return deco


# ---------------------------------------------------------------- Hauptfenster
class MainWindow(QMainWindow):
    def __init__(self, profile: str | None = None, use_ocr: bool = True, ablage: str | None = None):
        super().__init__()
        self.setWindowTitle("Rechnungs-Sortierer")
        self.resize(1500, 900)
        self.use_ocr, self.ablage = use_ocr, ablage
        self.thread: AnalyzeThread | None = None
        self._newfiles_again = False
        self._old_threads: list[AnalyzeThread] = []
        self._missing_pkgs: set[str] = set()          # beim Erkennen fehlende Pakete (Nachinstallieren)   # abgebrochene Laeufe, die noch eine Seite beenden
        self.page_index = 0                     # Seite innerhalb des aktuellen Dokuments
        self._gp: list[tuple[int, int]] = []    # Vorschau: globale Seite -> (Dokument, Seite im Dokument)
        self._start: list[int] = []             # erste globale Seite je Dokument
        self._syncing = False                   # Auswahl folgt dem Scrollen (nicht zurueckspringen)
        # ohne --profil: festgelegtes Standardprofil, sonst das zuletzt verwendete
        self.session = Session(profile=profile or startup_profile(Settings.load()) or None, use_ocr=use_ocr,
                               ablage=ablage)
        remember_last_profile(self.session.profile.name)
        self.model = DocModel(self.session)
        self.images = ImageCache(60)
        self._docs = DocCache()
        self.preloader = Preloader(self.images, lambda pdf, no: self.session.words_for(pdf, no),
                                   lambda pdf: self.session.local_path(pdf))
        self.preloader.start()
        self._build()
        self._load_profile_combo()
        self._update_title()
        self.restore_layout()

    # ------------------------------------------------------------ Aufbau
    def _build(self) -> None:
        tb = QToolBar("Aktionen")
        tb.setMovable(False)
        self.addToolBar(tb)
        tb.addWidget(QLabel(" Profil: "))
        self.cb_profile = QComboBox()
        self.cb_profile.setMinimumWidth(140)
        tb.addWidget(self.cb_profile)
        self.act_open = QAction("Ordner wählen…", self)
        self.act_run = QAction("Erkennen", self)
        self.act_file = QAction("Abgehakte ablegen", self)
        self.act_undo = QAction("Rückgängig", self)
        for a in (self.act_open, self.act_run, self.act_file, self.act_undo):
            tb.addAction(a)
        self.act_new = QAction("Neue Dateien erkennen", self)
        self.act_new.setToolTip("PDFs, die seit dem Erkennen in den Eingang gelegt wurden, dazunehmen")
        tb.addAction(self.act_new)
        self.act_reread = QAction("Neu einlesen", self)
        self.act_reread.setToolTip("Ausgeblendete (und zum Löschen vorgemerkte) Seiten, Dokumente und Dateien "
                                   "dieses Profils wieder in die Liste holen")
        self.act_reread.triggered.connect(lambda: self.reread_hidden())
        self.act_reread.setEnabled(False)
        tb.addAction(self.act_reread)
        self.act_update_tb = QAction("⬆ Update", self)
        self.act_update_tb.setToolTip("Eine neue Version ist auf GitHub – herunterladen und installieren")
        self.act_update_tb.triggered.connect(lambda: self.check_update())
        self.act_update_tb.setVisible(False)
        tb.addAction(self.act_update_tb)
        self.chk_auto = QCheckBox("automatisch")
        self.chk_auto.setToolTip("Neue PDFs im Eingang selbst erkennen (Ordner wird überwacht)")
        self.chk_auto.setChecked(bool(self.session.settings.neue_automatisch))
        tb.addWidget(self.chk_auto)
        tb.addSeparator()
        self.chk_xml = QCheckBox("XML neben PDF speichern")
        self.chk_xml.setToolTip("Beim Ablegen die erkannten/geänderten Angaben als .xml neben das PDF schreiben.\n"
                                "Gilt für das aktive Profil (wird im Profil gespeichert).")
        self.chk_xml.setChecked(self.session.xml_on)
        tb.addWidget(self.chk_xml)
        self.chk_hide_filed = QCheckBox("Abgelegte ausblenden")
        self.chk_hide_filed.setToolTip("Nach dem Ablegen die abgelegten Dokumente aus der Liste nehmen.\n"
                                       "Rückgängig holt sie zurück; nachträglich stempeln: Rechtsklick › "
                                       "«Abgelegtes PDF stempeln…».")
        self.chk_hide_filed.setChecked(bool(getattr(self.session.settings, "abgelegte_ausblenden", True)))
        self.chk_hide_filed.toggled.connect(self._hide_filed_toggled)
        tb.addWidget(self.chk_hide_filed)
        self.lbl_input = QLabel()
        self.statusBar().addPermanentWidget(self.lbl_input)     # Pfad unten: Werkzeugleiste bleibt schmal
        # Menue
        mb = self.menuBar()
        m_file = mb.addMenu("&Datei")
        self.act_profiles = m_file.addAction("Profile verwalten…")
        self.act_profiles.setShortcut(QKeySequence("Ctrl+Shift+P"))
        m_file.addAction("Profile exportieren…", lambda: self.export_profiles()).setToolTip(
            "Gewählte Profile (Ordner, Empfänger, Namensvorlagen) in eine Datei schreiben")
        m_file.addAction("Profile importieren…", lambda: self.import_profiles()).setToolTip(
            "Profile aus einer Datei übernehmen – mit Auswahl, gleichnamige umbenennen/ersetzen, Pfade anpassen")
        m_file.addSeparator()
        self.act_app_export = m_file.addAction("Ganze App exportieren (für anderen Rechner)…")
        self.act_data_export = m_file.addAction("Nur Benutzerdaten exportieren…")
        self.act_data_import = m_file.addAction("Benutzerdaten importieren…")
        self.act_models_import = m_file.addAction("KI-Modelle importieren…")
        m_file.addAction("Speicherort der Benutzerdaten…", lambda: self.choose_data_dir()).setToolTip(
            "Wo Einstellungen, Profile, Gelerntes und Protokolle liegen – ändern kopiert die Daten dorthin")
        m_file.addSeparator()
        self._build_menu(m_file)
        m_file.addSeparator()
        m_file.addAction("Beenden", self.close)
        m_lists = mb.addMenu("&Listen")
        m_lists.setToolTipsVisible(True)
        for label, tab, tip in (("Lieferanten…", "lieferanten", "Namen, weitere Namen/Webadressen, Typ-Unterordner"),
                                ("Dokumenttypen…", "typen", "Typen mit ihren Stichwörtern und Ordnernamen"),
                                ("Leistungsarten und Leistungen…", "leistungsarten",
                                 "Leistungsarten mit Stichwörtern und genaueren Leistungen"),
                                ("Gelernte Regeln…", "regeln", "Was aus 'Korrekturen lernen' gemerkt wurde"),
                                ("Steuerunterlagen (Marker)…", "steuerunterlagen",
                                 "Texte, an denen Steuerunterlagen erkannt werden")):
            a = m_lists.addAction(label, lambda t=tab: self.open_lists(t))
            a.setToolTip(tip)
        m_lists.addAction("Gelerntes zurücksetzen…", self.reset_learned).setToolTip(
            "Gelernte Regeln, IBAN, Logos, KI-Beispiele, Tabellenvorlagen löschen – ganz oder für einen "
            "Lieferanten, mit Sicherung")
        m_lists.addSeparator()
        sh = m_lists.addMenu("Gelerntes teilen")
        sh.setToolTipsVisible(True)
        sh.addAction("Mein Gelerntes teilen (exportieren)…", lambda: self.share_learned()).setToolTip(
            "Schreibt einen Beitrag (nur Allgemeines: Lieferanten, Regeln, Lagen, Logos, Typen … – ohne IBAN, "
            "Namen, Adressen, Pfade) in einen gemeinsamen Ordner")
        sh.addAction("Gelerntes anderer zusammenführen…", lambda: self.merge_learned()).setToolTip(
            "Beiträge aus einem Ordner übernehmen; je Eintrag gilt, was die meisten gelernt haben")
        self.act_git_share = sh.addAction("Mein Gelerntes an Git senden", lambda: self.send_learned_to_git())
        self.act_git_share.setToolTip("Nur in der Entwicklungsumgebung: Beitrag nach gemeinsam/beitraege "
                                      "schreiben, committen und pushen")
        from app import shared
        self.act_git_share.setVisible(shared.git_repo() is not None)
        m_lists.addSeparator()
        m_lists.addAction("Empfänger und Profile…", self.manage_profiles)
        self._build_ki_menu(mb.addMenu("&KI"))
        m_help = mb.addMenu("&Hilfe")
        self.act_handbook = m_help.addAction("Handbuch", self.show_handbook)
        self.act_handbook.setShortcut(QKeySequence("F1"))
        self.act_handbook.setToolTip("Handbuch für Benutzer und Administratoren")
        m_help.addSeparator()
        self.act_debug = m_help.addAction("Debug-Protokoll aufzeichnen", self.toggle_debug)
        self.act_debug.setCheckable(True)
        self.act_debug.setToolTip("Zeichnet fast alles mit Zeit und Dauer in debug.log auf (Datenordner) – "
                                  "für die Fehlersuche. Macht die App etwas langsamer.")
        m_help.addAction("Debug-Protokoll öffnen", self.open_debug_log)
        m_help.addAction("Protokolle (Grösse, aufräumen)…", lambda: self.show_logs()).setToolTip(
            "Wie gross debug.log, fehler.log, haenger.log und die Ablage-Protokolle sind; alte jetzt aufräumen")
        m_help.addSeparator()
        self.act_syscheck = m_help.addAction("Systemprüfung (Texterkennung, Ollama, KI-Modelle, Ordner)…",
                                             lambda: self.system_check())
        self.act_update = m_help.addAction("Nach Updates suchen…", lambda: self.check_update())
        self.act_update.setToolTip("Neueste Version von GitHub holen und installieren (Benutzerdaten bleiben)")
        m_chan = m_help.addMenu("Update-Kanal")
        from PySide6.QtGui import QActionGroup
        grp = QActionGroup(m_chan)
        self.update_channel_actions = {}
        from app.updater import CHANNELS
        for key, label in CHANNELS.items():
            a = m_chan.addAction(label, lambda k=key: self.set_update_channel(k))
            a.setCheckable(True)
            a.setChecked((getattr(self.session.settings, "update_kanal", "release") or "release") == key)
            grp.addAction(a)
            self.update_channel_actions[key] = a
        m_chan.setToolTipsVisible(True)
        self.update_channel_actions["rc"].setToolTip(
            "Auch Vorabversionen (z. B. v1.2.2-rc1) anbieten – zum Testen neuer Funktionen vor dem Release")
        m_help.addAction("Update-Zugang (GitHub-Token)…", lambda: self.set_update_token()).setToolTip(
            "Für ein privates Repo: Token mit Leserecht eintragen (wird verschlüsselt gespeichert)")
        m_help.addSeparator()
        m_help.addAction("Fensteraufteilung zurücksetzen", self.reset_layout).setToolTip(
            "Liste, Vorschau und rechte Seite wieder in der Standard-Aufteilung")
        self.act_about = m_help.addAction(f"Über Rechnungs-Sortierer (Version {VERSION})…", self.about)
        self.lbl_version = QLabel(f"  Version {VERSION}  ")
        self.lbl_version.setToolTip(f"Rechnungs-Sortierer {__version__}")
        tb.insertAction(self.act_open, self.act_profiles)
        self.lbl_progress = QLabel()
        self.lbl_progress.hide()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.lbl_ki_bg = QLabel()                         # KI im Hintergrund: 'KI: 3 von 12 …'
        self.lbl_ki_bg.hide()
        self.statusBar().addPermanentWidget(self.lbl_progress)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().addPermanentWidget(self.lbl_ki_bg)
        self.statusBar().addPermanentWidget(self.lbl_version)

        # Liste
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Mehrfachauswahl: Strg+Klick einzelne, Umschalt+Klick Bereich (Rechtsklick: fuer alle markierten)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(False)                   # Reihenfolge = Verarbeitung (nach Namen)
        self.table.setItemDelegate(ListDelegate(self))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for c, w in enumerate((28, 170, 110, 90, 140, 80, 140, 70, 260, 90)):
            self.table.setColumnWidth(c, w)

        list_w = QWidget()
        ll = QVBoxLayout(list_w)
        ll.setContentsMargins(0, 0, 0, 0)
        lbar = QHBoxLayout()
        self.btn_up = QToolButton()
        self.btn_up.setText("▲")
        self.btn_down = QToolButton()
        self.btn_down.setText("▼")
        self.btn_file_up = QToolButton()
        self.btn_file_up.setText("▲ Datei")
        self.btn_file_down = QToolButton()
        self.btn_file_down.setText("▼ Datei")
        self.btn_up.setToolTip("Dokument eine Zeile nach oben (Strg+↑)")
        self.btn_down.setToolTip("Dokument eine Zeile nach unten (Strg+↓)")
        self.btn_file_up.setToolTip("Alle Dokumente dieser Datei vor die vorherige Datei (Strg+Umschalt+↑)")
        self.btn_file_down.setToolTip("Alle Dokumente dieser Datei hinter die nächste Datei (Strg+Umschalt+↓)")
        lbar.addWidget(QLabel("Reihenfolge:"))
        for b in (self.btn_up, self.btn_down, self.btn_file_up, self.btn_file_down):
            lbar.addWidget(b)
        lbar.addStretch(1)
        ll.addLayout(lbar)
        ll.addWidget(self.table, 1)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        # Vorschau
        self.view = PageView()
        self.view.image_provider = self._image
        self.view.path_mapper = lambda pdf: self.session.local_path(pdf)
        self.lbl_page = QLabel()
        from PySide6.QtWidgets import QSizePolicy
        self.lbl_page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # kleine Bildschirme
        self.lbl_page.setMinimumWidth(60)
        self.btn_prev = QPushButton("◀")
        self.btn_next = QPushButton("▶")
        self.btn_zin = QPushButton("+")
        self.btn_zout = QPushButton("−")
        self.btn_fit = QPushButton("Breite")
        nav = QHBoxLayout()
        for w in (self.btn_prev, self.btn_next):
            nav.addWidget(w)
        nav.addStretch(1)
        for w in (self.btn_zout, self.btn_zin, self.btn_fit):
            w.setMaximumWidth(60)
            nav.addWidget(w)
        for b in (self.btn_prev, self.btn_next, self.btn_zout, self.btn_zin):
            b.setMaximumWidth(40)
        self.btn_merge = QPushButton("⤒ Zusammenführen")
        self.btn_merge.setToolTip("Dieses Dokument an das vorherige anhängen - auch aus einer anderen Scan-Datei")
        self.btn_split = QPushButton("✂ Ab hier trennen")
        self.btn_split.setToolTip("Ab der angezeigten Seite ein neues Dokument beginnen")
        self.btn_rot_l = QPushButton("⟲")
        self.btn_rot_l.setToolTip("Angezeigte Seite 90° nach links drehen (Strg+Umschalt+L)\n"
                                  "Rechtsklick in der Vorschau: 180° oder ganzes Dokument")
        self.btn_rot_r = QPushButton("⟳")
        self.btn_rot_r.setToolTip("Angezeigte Seite 90° nach rechts drehen (Strg+Umschalt+R)\n"
                                  "Rechtsklick in der Vorschau: 180° oder ganzes Dokument")
        for b in (self.btn_rot_l, self.btn_rot_r):
            b.setMaximumWidth(40)
        tools = QHBoxLayout()
        tools.addWidget(self.btn_merge)
        tools.addWidget(self.btn_split)
        tools.addWidget(self.btn_rot_l)
        tools.addWidget(self.btn_rot_r)
        tools.addWidget(self.lbl_page, 1)
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addLayout(nav)
        ml.addLayout(tools)
        ml.addWidget(self.view, 1)

        # Angaben
        form_w = QWidget()
        form = QFormLayout(form_w)
        self.inputs: dict[str, QWidget] = {}
        self.pick_buttons: dict[str, QToolButton] = {}
        self.clear_buttons: dict[str, QToolButton] = {}
        self.pick_key: str | None = None
        for key in FIELDS:
            if key in ("Empfaenger", "Lieferant", "Typ", "Leistungsart", "Leistung"):
                w = QComboBox()
                w.setEditable(key in ("Lieferant", "Leistungsart", "Typ", "Leistung"))
                w.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                if w.isEditable():
                    w.lineEdit().editingFinished.connect(lambda k=key: self._edited(k))
                    w.lineEdit().textEdited.connect(lambda _t, k=key: self._mark_dirty(k))
                w.activated.connect(lambda _=0, k=key: self._edited(k))
            else:
                w = QLineEdit()
                w.editingFinished.connect(lambda k=key: self._edited(k))
                w.textEdited.connect(lambda _t, k=key: self._mark_dirty(k))
            self.inputs[key] = w
            pick = QToolButton()
            pick.setText("PDF")
            pick.setToolTip("Wert im PDF markieren: Knopf drücken, dann Bereich in der Vorschau aufziehen "
                            "(Esc = abbrechen)")
            pick.setCheckable(True)
            pick.clicked.connect(lambda on, k=key: self.start_pick(k) if on else self.stop_pick())
            self.pick_buttons[key] = pick
            clr = QToolButton()
            clr.setText("✕")
            clr.setToolTip(f"{LABELS.get(key, key)} leeren")
            clr.setAutoRaise(True)
            clr.clicked.connect(lambda _=False, k=key: self.clear_field(k))
            self.clear_buttons[key] = clr
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(clr)
            rl.addWidget(w, 1)
            rl.addWidget(pick)
            lbl = QLabel(LABELS.get(key, key))
            lbl.setToolTip(HELP.get(key, ""))
            w.setToolTip(HELP.get(key, ""))
            form.addRow(lbl, row_w)
        # Steuerunterlage: Haken + Marker aus dem PDF uebernehmen
        self.chk_tax = QCheckBox("Steuerunterlage")
        self.chk_tax.setToolTip("Wird normal abgelegt und zusätzlich in den Steuerordner des Profils kopiert.\n"
                                "Automatisch gesetzt, wenn ein Marker im Text steht (Listen › Steuerunterlagen).")
        self.chk_tax.toggled.connect(self._tax_toggled)
        self.btn_tax_pick = QToolButton()
        self.btn_tax_pick.setText("PDF")
        self.btn_tax_pick.setCheckable(True)
        self.btn_tax_pick.setToolTip("Marker aus dem PDF übernehmen: Knopf drücken, dann den Text in der Vorschau "
                                     "markieren\n(z. B. «für das Ausfüllen Ihrer Steuererklärung»). Künftig "
                                     "werden Dokumente mit diesem Text automatisch markiert.")
        self.btn_tax_pick.clicked.connect(lambda on: self.start_pick("Steuer") if on else self.stop_pick())
        self.pick_buttons["Steuer"] = self.btn_tax_pick
        tax_w = QWidget()
        tl = QHBoxLayout(tax_w)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.chk_tax, 1)
        tl.addWidget(self.btn_tax_pick)
        form.addRow("Steuer", tax_w)
        # Bezahlt-Stempel
        self.ed_paid = QLineEdit()
        self.ed_paid.setPlaceholderText("jjjj.mm.tt – leer = kein Stempel")
        self.ed_paid.setToolTip("Datum der Zahlung. Beim Ablegen kommt auf Seite 1 ein roter Stempel "
                                "«Bezahlt: 2026.12.24» mit dem Benutzernamen darunter\n(an eine freie Stelle, siehe "
                                "«Ort»). Auch 24.12.2026 oder 25. Dezember 2026 wird verstanden.\nBereits abgelegte "
                                "PDFs: Rechtsklick in der Liste › Bezahlt-Stempel.")
        self.ed_paid.editingFinished.connect(self._paid_edited)
        self.btn_paid_today = QToolButton()
        self.btn_paid_today.setText("Heute")
        self.btn_paid_today.clicked.connect(lambda: self._set_paid(__import__("datetime").date.today()
                                                                   .strftime("%Y.%m.%d")))
        self.btn_paid_clear = QToolButton()
        self.btn_paid_clear.setText("✕")
        self.btn_paid_clear.setToolTip("Kein Bezahlt-Stempel")
        self.btn_paid_clear.clicked.connect(lambda: self._set_paid(""))
        self.btn_paid_cal = QToolButton()
        self.btn_paid_cal.setText("📅")
        self.btn_paid_cal.setToolTip("Datum im Kalender wählen")
        self.btn_paid_cal.clicked.connect(self._paid_calendar)
        self.btn_paid_pick = QToolButton()
        self.btn_paid_pick.setText("PDF")
        self.btn_paid_pick.setCheckable(True)
        self.btn_paid_pick.setToolTip("Zahlungsdatum im PDF markieren: Knopf drücken, dann Bereich in der Vorschau "
                                      "aufziehen\n(auch «bezahlt am 25. Dezember 2026» wird verstanden)")
        self.btn_paid_pick.clicked.connect(lambda on: self.start_pick("Bezahlt") if on else self.stop_pick())
        self.pick_buttons["Bezahlt"] = self.btn_paid_pick
        self.btn_paid_hint = QToolButton()               # Vorschlag aus dem Text ('bezahlt am ...')
        self.btn_paid_hint.setAutoRaise(True)
        self.btn_paid_hint.setVisible(False)
        self.btn_paid_hint.clicked.connect(lambda: self._set_paid(self.btn_paid_hint.property("datum") or ""))
        paid_w = QWidget()
        pl = QHBoxLayout(paid_w)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.btn_paid_clear)
        pl.addWidget(self.ed_paid, 1)
        pl.addWidget(self.btn_paid_cal)
        pl.addWidget(self.btn_paid_today)
        pl.addWidget(self.btn_paid_pick)
        form.addRow("Bezahlt", paid_w)
        # Ort des Stempels
        from app.pdf.stamp import POSITIONS
        self.cb_paid_pos = QComboBox()
        self.cb_paid_pos.addItem("wie eingestellt", "")
        for ptxt in POSITIONS:
            self.cb_paid_pos.addItem(ptxt, ptxt)
        self.cb_paid_pos.setToolTip("Wo der Stempel auf Seite 1 hinkommt. «automatisch» sucht eine Stelle, unter der "
                                    "nichts steht\n(auch bei Scans und Bildern). Ohne freie Stelle: Hinweis im Log, "
                                    "dann hier eine Ecke wählen oder in der Vorschau markieren.")
        self.cb_paid_pos.activated.connect(lambda _=0: self._set_paid_pos(self.cb_paid_pos.currentData() or ""))
        self.btn_paid_pos_pick = QToolButton()
        self.btn_paid_pos_pick.setText("PDF")
        self.btn_paid_pos_pick.setCheckable(True)
        self.btn_paid_pos_pick.setToolTip("Stelle für den Stempel in der Vorschau markieren (Seite 1 des Dokuments; "
                                          "linke obere Ecke des Bereichs)")
        self.btn_paid_pos_pick.clicked.connect(lambda on: self.start_pick("Stempelort") if on else self.stop_pick())
        self.pick_buttons["Stempelort"] = self.btn_paid_pos_pick
        pos_w = QWidget()
        ql = QHBoxLayout(pos_w)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.addWidget(self.btn_paid_hint)
        ql.addStretch(1)
        ql.addWidget(QLabel("Ort:"))
        ql.addWidget(self.cb_paid_pos)
        ql.addWidget(self.btn_paid_pos_pick)
        form.addRow("", pos_w)
        self.lbl_target = QLabel()
        self.lbl_target.setWordWrap(True)
        self.lbl_target.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_target.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_target.setToolTip("📂 öffnet den Zielordner (gibt es ihn noch nicht: den nächsten vorhandenen "
                                   "darüber)\n✎ ändert den Ort: nur für dieses Dokument oder gemerkt für "
                                   "Lieferant/Typ")
        self.lbl_target.linkActivated.connect(self._target_link)
        self._target_dirs: list = []
        self.btn_open_targets = QToolButton()
        self.btn_open_targets.setText("📂 Zielordner öffnen")
        self.btn_open_targets.setToolTip("Alle Zielordner dieses Dokuments öffnen (Ablage, Steuerordner, zweiter Ort)")
        self.btn_open_targets.setEnabled(False)
        self.btn_open_targets.clicked.connect(lambda: self.open_target_dirs())
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setStyleSheet("color: #555")
        targets_w = QWidget()
        tl = QHBoxLayout(targets_w)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.btn_open_targets)
        tl.addStretch(1)
        form.addRow("Ablage", self.lbl_target)
        form.addRow("", targets_w)
        form.addRow("", self.lbl_info)
        self.btn_ok = QPushButton("✓ Geprüft – nächstes  (Strg+Enter)")
        self.btn_again = QPushButton("Neu erkennen")
        self.btn_again.setToolTip("Dokument neu erkennen - mit allem, was bisher gelernt wurde")
        self.btn_learn = QPushButton("Korrekturen lernen")
        self.btn_learn.setToolTip(
            "Geänderte Felder sofort merken – ohne abzuhaken. Beim Abhaken (Geprüft) wird ohnehin\n"
            "automatisch gelernt (Menü KI).")
        self.btn_why = QPushButton("Warum? – Erkennung erklären  (Strg+I)")
        self.btn_why.setToolTip("Welche Regel hat zu welchem Wert geführt – und wo man sie ändert")
        self.btn_ki = QPushButton("KI fragen  (Strg+K)")
        self.btn_ki.setToolTip("Die lokale KI (Ollama) liest dieses Dokument und schlägt alle Felder vor.\n"
                               "Ein oder mehrere Modelle, mit Seitenbild, nur Text oder beides (wird gemerkt).\n"
                               "Je Feld den gewünschten Wert anklicken und übernehmen.")
        for b in (self.btn_ok, self.btn_learn, self.btn_again, self.btn_why, self.btn_ki):
            form.addRow(b)

        self.positions = PositionsPanel(self.session.settings, self.use_ocr,
                                        words_provider=lambda pdf, no: self.session.words_for(pdf, no))
        pos_w = self.positions
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(6, 0, 6, 6)
        title = QLabel("<b>Positionen</b> (alle Seiten, so wie sie in die XML gehen)")
        title.setWordWrap(True)
        bl.addWidget(title)
        head = QHBoxLayout()
        self.btn_no_table = QPushButton("Ohne Tabelle")
        self.btn_no_table.setToolTip("Falsch erkannte Tabelle dieser Seite verwerfen (nicht kopieren, nicht in die XML)")
        self.btn_copy_all = QPushButton("Kopieren")
        self.btn_edit_pos = QPushButton("Bearbeiten…")
        self.btn_edit_pos.setToolTip("Bereich und Spalten der angezeigten Seite anpassen")
        head.addWidget(self.btn_edit_pos)
        head.addWidget(self.btn_no_table)
        head.addWidget(self.btn_copy_all)
        head.addStretch(1)
        bl.addLayout(head)
        self.lbl_pages = QLabel()
        self.lbl_pages.setWordWrap(True)
        self.lbl_sum = QLabel()
        self.lbl_sum.setWordWrap(True)
        bl.addWidget(self.lbl_pages)
        bl.addWidget(self.lbl_sum)
        from PySide6.QtWidgets import QTableWidget
        self.all_grid = QTableWidget()
        self.all_grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.all_grid.setAlternatingRowColors(True)
        bl.addWidget(self.all_grid, 1)
        from PySide6.QtWidgets import QScrollArea
        form_scroll = QScrollArea()                  # kleine Bildschirme: Angaben scrollen statt abschneiden
        form_scroll.setWidget(form_w)
        form_scroll.setWidgetResizable(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(form_scroll, "Angaben")
        pos_scroll = QScrollArea()                   # Positionen bearbeiten: auch in kleiner Hoehe bedienbar
        pos_scroll.setWidget(pos_w)
        pos_scroll.setWidgetResizable(True)
        self.tabs.addTab(pos_scroll, "Positionen bearbeiten")
        self.pos_tab = pos_scroll
        # rechts: oben Angaben bzw. Bearbeiten, unten immer die Positionen des Dokuments (Vorschau)
        self.right = QSplitter(Qt.Orientation.Vertical)
        self.right.addWidget(self.tabs)
        self.right.addWidget(box)
        self.right.setSizes([560, 260])

        split = QSplitter()
        split.addWidget(list_w)
        split.addWidget(mid)
        split.addWidget(self.right)
        split.setSizes([620, 520, 380])
        self.split = split
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        from app.logs import LOG_LINES
        self.log.setMaximumBlockCount(LOG_LINES)          # nur die letzten Zeilen; nach dem Neustart leer
        self.log.setMinimumHeight(30)
        central = QSplitter(Qt.Orientation.Vertical)
        central.addWidget(split)
        central.addWidget(self.log)
        central.setSizes([780, 110])
        self.central = central
        self._resizable_panes(list_w, mid, box)
        self.setCentralWidget(central)

        # Verbindungen
        self.act_open.triggered.connect(self.choose_folder)
        self.act_new.triggered.connect(lambda: self.check_new(force=True))
        self.chk_auto.toggled.connect(self._auto_toggled)
        # Eingang ueberwachen: Meldung des Dateisystems (lokal) und alle 20 s nachsehen (Netzlaufwerk)
        from PySide6.QtCore import QFileSystemWatcher, QTimer
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self._check_soon())
        self.poll = QTimer(self)
        self.poll.setInterval(20000)
        self.poll.timeout.connect(self.check_new)
        self.poll.start()
        self._recheck = QTimer(self)
        self._recheck.setSingleShot(True)
        self._recheck.timeout.connect(self.check_new)
        # Listen (Lieferanten, Typen, Leistungsarten) ueberwachen: auch von aussen geaendert -> Auswahl neu
        self.list_watcher = QFileSystemWatcher(self)
        self.list_watcher.fileChanged.connect(lambda _: self._lists_timer.start())
        self._lists_timer = QTimer(self)
        self._lists_timer.setSingleShot(True)
        self._lists_timer.setInterval(600)
        self._lists_timer.timeout.connect(self._lists_changed_on_disk)
        self._watch_lists()
        self._append_mode = False
        self.act_profiles.triggered.connect(self.manage_profiles)
        self.act_app_export.triggered.connect(self.export_app)
        self.act_data_export.triggered.connect(self.export_data)
        self.act_data_import.triggered.connect(self.import_data)
        self.act_models_import.triggered.connect(lambda: self.import_models())
        self.act_run.triggered.connect(lambda: self.run_menu())
        self.act_file.triggered.connect(self.file_checked)
        self.act_undo.triggered.connect(self.undo)
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.positions.beforeEdit.connect(lambda label: self.session.checkpoint(label))
        self.positions.tableChanged.connect(self._update_undo)
        self.cb_profile.activated.connect(self._profile_changed)
        self.table.selectionModel().currentRowChanged.connect(lambda cur, _prev: self.show_doc(cur.row()))
        self.btn_prev.clicked.connect(lambda: self.view.goto(self.view.current - 1))
        self.btn_next.clicked.connect(lambda: self.view.goto(self.view.current + 1))
        self.btn_up.clicked.connect(lambda: self.move_doc(-1))
        self.btn_down.clicked.connect(lambda: self.move_doc(+1))
        self.btn_file_up.clicked.connect(lambda: self.move_file(-1))
        self.btn_file_down.clicked.connect(lambda: self.move_file(+1))
        self.table.customContextMenuRequested.connect(self._list_menu)
        self.table.doubleClicked.connect(lambda idx: self.open_doc_file(idx.row()))
        sc = QShortcut(QKeySequence("Ctrl+Shift+C"), self.table)
        sc.activated.connect(lambda: self.copy_doc_path())
        self.view.contextRequested.connect(self._view_menu)
        self.sc_delete = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table,
                                   activated=lambda: self.hide_selected(delete=True))
        self.sc_hide = QShortcut(QKeySequence("Ctrl+H"), self.table, activated=lambda: self.hide_selected())
        self.sc_hide.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.table.setAcceptDrops(True)                 # Dateien/Ordner auf die Liste ziehen
        self.table.viewport().setAcceptDrops(True)
        self.table.viewport().installEventFilter(self)
        self.sc_delete.setContext(Qt.ShortcutContext.WidgetShortcut)   # nur in der Liste (nicht beim Tippen)
        QShortcut(QKeySequence("Ctrl+Up"), self.table, activated=lambda: self.move_doc(-1))
        QShortcut(QKeySequence("Ctrl+Down"), self.table, activated=lambda: self.move_doc(+1))
        QShortcut(QKeySequence("Ctrl+Shift+Up"), self.table, activated=lambda: self.move_file(-1))
        QShortcut(QKeySequence("Ctrl+Shift+Down"), self.table, activated=lambda: self.move_file(+1))
        self.btn_zin.clicked.connect(lambda: self.view.zoom(1.2))
        self.btn_zout.clicked.connect(lambda: self.view.zoom(1 / 1.2))
        self.btn_fit.clicked.connect(self.view.fit_width)
        self.btn_ok.clicked.connect(self.check_and_next)
        self.btn_merge.clicked.connect(self.merge)
        self.btn_split.clicked.connect(self.split_here)
        self.btn_rot_l.clicked.connect(lambda: self.rotate_page(270))
        self.btn_rot_r.clicked.connect(lambda: self.rotate_page(90))
        QShortcut(QKeySequence("Ctrl+Shift+L"), self, activated=lambda: self.rotate_page(270))
        QShortcut(QKeySequence("Ctrl+Shift+R"), self, activated=lambda: self.rotate_page(90))
        self.btn_again.clicked.connect(self.reanalyze)
        self.model.checkedChanged.connect(self._update_title)
        self.model.checkedChanged.connect(self._say_learned)
        self.tabs.currentChanged.connect(lambda _: self._tab_changed())
        self.btn_no_table.clicked.connect(self.no_table_here)
        self.btn_copy_all.clicked.connect(self.copy_all_positions)
        self.btn_edit_pos.clicked.connect(lambda: self.tabs.setCurrentWidget(self.pos_tab))
        self.btn_learn.clicked.connect(self.learn_corrections)
        self.btn_why.clicked.connect(self.explain_current)
        self.btn_ki.clicked.connect(self.ask_ki)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.ask_ki)
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self.explain_current)
        self.preloader.done.connect(self._preloaded)
        self.positions.tableChanged.connect(self._sync_table_overlay)
        self.positions.modeChanged.connect(self.view.set_mode)
        self.positions.message.connect(self.say)
        self.view.areaChanged.connect(self._area_drawn)
        self.view.picked.connect(self._picked)
        self.view.currentPageChanged.connect(self._on_page)
        self.positions.tableChanged.connect(self._remember_table)
        self.model.valueEdited.connect(self._list_edited)
        self.model.failed.connect(lambda msg: self.say(f"⚠ {msg}"))
        self.chk_xml.toggled.connect(self._xml_toggled)
        QShortcut(QKeySequence("Escape"), self, activated=self.escape)
        self.view.boundsChanged.connect(self.positions.set_bounds)
        self.view.tableClicked.connect(self.positions.select)
        from app.pdf.tables import snap_to_gap
        self.view.snap = lambda x, area: snap_to_gap(self.positions.words, area, x)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.check_and_next)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self.check_and_next)
        QShortcut(QKeySequence("PgDown"), self, activated=lambda: self.view.goto(self.view.current + 1))
        QShortcut(QKeySequence("PgUp"), self, activated=lambda: self.view.goto(self.view.current - 1))

    # ------------------------------------------------------------ Wert aus dem PDF markieren
    def _paid_edited(self) -> None:
        from app.pdf.stamp import normalize_date
        text = self.ed_paid.text().strip()
        val = normalize_date(text) if text else ""
        if text and not val:
            self.say(f"⚠ Kein gültiges Datum: «{text}» (z. B. 2026.12.24 oder 24.12.2026)")
            row = self.current()
            self.ed_paid.setText(self.session.docs[row].values.get("Bezahlt", "") if row >= 0 else "")
            return
        self._set_paid(val)

    def _set_paid(self, date: str) -> None:
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        d = self.session.docs[row]
        self.ed_paid.setText(date)
        if d.values.get("Bezahlt", "") == date:
            return
        self.session.set_value(row, "Bezahlt", date)
        self._show_paid_hint(self.session.docs[row])
        self.say(f"Bezahlt-Stempel {date}: {d.label}" if date else f"Kein Bezahlt-Stempel: {d.label}")
        self._show_target(self.session.docs[row])
        self._update_undo()

    # ------------------------------------------------------------ Orte aendern (✎ je Zielzeile)
    def _pick_folder(self, title: str, start: str = "") -> str:
        from PySide6.QtWidgets import QFileDialog
        while start and not Path(start).is_dir() and Path(start).parent != Path(start):
            start = str(Path(start).parent)
        return QFileDialog.getExistingDirectory(self, title, start) or ""

    def place_menu(self, kind: str, row: int | None = None) -> QMenu | None:
        """Menue hinter ✎ einer Zielzeile: kind 'ablage' | 'steuer' | 'kopie'."""
        from app.session import copy_history
        self._commit_pending()
        row = self.current() if row is None else row
        if row < 0 or self.session.docs[row].filed:
            return None
        d = self.session.docs[row]
        s = self.session
        sup = d.values.get("Lieferant", "").strip()
        what = f"{sup or '?'} / {d.values.get('Typ') or 'alle Typen'}"
        m = QMenu(self)
        if kind == "ablage":
            m.addAction("Anderen Ordner – nur für dieses Dokument…", lambda: self.choose_doc_place(row=row))
            a = m.addAction(f"Anderen Ordner – merken für {what}…", lambda: self.choose_place(row=row))
            a.setEnabled(bool(sup))
            m.addSeparator()
            a = m.addAction("Eigenen Ort dieses Dokuments entfernen", lambda: self.choose_doc_place("", row=row))
            a.setEnabled(bool(d.place_dir))
            a = m.addAction("Gelernten Ort entfernen (wieder nach Vorlage)", lambda: self.choose_place("", row=row))
            a.setEnabled(bool(s.place_for(d.values)))
        elif kind == "steuer":
            m.addAction("Anderen Ordner für dieses Dokument…", lambda: self.choose_tax_dir(row=row))
            a = m.addAction("Zurück auf den Steuerordner des Profils", lambda: self.choose_tax_dir("", row=row))
            a.setEnabled(bool(d.tax_dir_override))
        elif kind == "kopie":
            m.addAction("Ordner wählen – nur für dieses Dokument…", lambda: self.choose_copy_dir(row=row))
            recent = [f for f in copy_history() if f != s.copy_dir_for(d)]
            if recent:
                sub = m.addMenu("Letzte Orte – nur für dieses Dokument")
                for f in recent:
                    sub.addAction(f, lambda f=f: self.choose_copy_dir(f, row=row))
            a = m.addAction(f"Ordner wählen – merken für {what}…", lambda: self.choose_copy_learned(row=row))
            a.setEnabled(bool(sup))
            m.addSeparator()
            a = m.addAction("Gelernten zweiten Ort entfernen", lambda: self.choose_copy_learned("", row=row))
            a.setEnabled(bool(s.place_for(d.values, "kopie")))
            a = m.addAction("Keine Kopie (dieses Dokument)", lambda: self.choose_copy_dir("", row=row))
            a.setEnabled(bool(s.copy_dir_for(d)))
        else:
            return None
        return m

    def _place_done(self, row: int, msg: str, refresh: bool = False) -> str:
        if refresh:
            self.model.refresh()
            self.table.selectRow(row)
        if 0 <= row < len(self.session.docs):
            self._show_target(self.session.docs[row])
        self._update_undo()
        self.save_state()
        if msg:
            self.say(msg)
        return msg

    def _place_row(self, row: int | None):
        self._commit_pending()
        row = self.current() if row is None else row
        if row < 0 or row >= len(self.session.docs) or self.session.docs[row].filed:
            return -1, None
        return row, self.session.docs[row]

    @_guarded("Ablageort wählen")
    def choose_doc_place(self, folder: str | None = None, row: int | None = None) -> str:
        """Ablageort nur fuer dieses Dokument (nichts wird gelernt). '' = entfernen."""
        row, d = self._place_row(row)
        if d is None:
            return ""
        if folder is None:
            folder = self._pick_folder(f"Ablageort nur für {d.label}",
                                       str(Path(self.session.target_text(d)).parent) if d.target else "")
            if not folder:
                return ""
        return self._place_done(row, self.session.set_doc_place(row, folder))

    @_guarded("Ablageort wählen")
    def choose_place(self, folder: str | None = None, row: int | None = None) -> str:
        """Ablageort von Hand waehlen (gelernt je Lieferant/Typ). folder None: Ordner-Dialog; '' = entfernen."""
        row, d = self._place_row(row)
        if d is None:
            return ""
        if not d.values.get("Lieferant", "").strip():
            self.warn("Ablageort wählen", "Zuerst den Lieferanten angeben – der Ablageort wird je Lieferant und "
                      "Typ gelernt.")
            return ""
        if folder is None:
            folder = self._pick_folder(
                f"Ablageort für {d.values.get('Lieferant')} / {d.values.get('Typ') or 'alle Typen'}",
                str(Path(self.session.target_text(d)).parent) if d.target else "")
            if not folder:
                return ""
        try:
            msg = self.session.set_place(row, folder)
        except ValueError as e:
            self.warn("Ablageort wählen", str(e))
            return ""
        return self._place_done(row, msg, refresh=True)

    @_guarded("Steuerordner wählen")
    def choose_tax_dir(self, folder: str | None = None, row: int | None = None) -> str:
        """Steuerordner nur fuer dieses Dokument ('' = wie im Profil). Wird nicht gelernt."""
        row, d = self._place_row(row)
        if d is None:
            return ""
        if folder is None:
            cur = self.session.tax_dir(d)
            folder = self._pick_folder(f"Steuerordner nur für {d.label}", str(cur) if cur else "")
            if not folder:
                return ""
        return self._place_done(row, self.session.set_doc_tax_dir(row, folder))

    @_guarded("Zweiter Ort")
    def choose_copy_dir(self, folder: str | None = None, row: int | None = None) -> str:
        """Zweiter Ort nur fuer dieses Dokument ('' = keine Kopie)."""
        row, d = self._place_row(row)
        if d is None:
            return ""
        if folder is None:
            from app.session import copy_history
            folder = self._pick_folder("Zweiter Ort: Ordner wählen",
                                       self.session.copy_dir_for(d) or next(iter(copy_history()), ""))
            if not folder:
                return ""
        self.session.set_copy_dir(row, folder)
        return self._place_done(row, f"Zweiter Ort: {folder}" if folder else
                                f"Keine Kopie an einen zweiten Ort: {d.label}")

    @_guarded("Zweiter Ort")
    def choose_copy_learned(self, folder: str | None = None, row: int | None = None) -> str:
        """Zweiten Ort fuer Lieferant/Typ lernen ('' = gelernten entfernen)."""
        row, d = self._place_row(row)
        if d is None:
            return ""
        if folder is None:
            folder = self._pick_folder(
                f"Zweiter Ort für {d.values.get('Lieferant')} / {d.values.get('Typ') or 'alle Typen'}",
                self.session.copy_dir_for(d))
            if not folder:
                return ""
        try:
            msg = self.session.set_copy_learned(row, folder)
        except ValueError as e:
            self.warn("Zweiter Ort", str(e))
            return ""
        return self._place_done(row, msg, refresh=True)

    def _set_copy_dir(self, folder: str) -> None:
        self.choose_copy_dir(folder)

    # ------------------------------------------------------------ Loeschen
    @_guarded("Dokument löschen")
    def delete_doc(self, row: int | None = None, confirm: bool = True) -> list[str]:
        """Dokument aus der Liste und seine Datei(en) loeschen (Papierkorb bzw. '_Geloescht'; Strg+Z)."""
        row = self._row_or_current(row)
        if row < 0 or (self.thread and self.thread.isRunning()):
            return []
        d = self.session.docs[row]
        files, kept = self.session.delete_plan(row)
        if confirm:
            text = f"Dokument {row + 1} «{d.label}» löschen?\n\n"
            if files:
                text += "Diese Dateien kommen in den Papierkorb (Netzlaufwerk: in den Ordner _Geloescht):\n" + \
                    "\n".join(f"  {f}" for f in files[:8]) + ("\n  …" if len(files) > 8 else "") + "\n"
            if kept:
                text += "\nBleibt (enthält weitere Dokumente der Liste):\n" + \
                    "\n".join(f"  {f.name}" for f in kept) + "\n"
            if not files and not kept:
                text += "Keine Datei mehr vorhanden – nur aus der Liste entfernen.\n"
            text += "\nRückgängig (Strg+Z) holt die Liste und Dateien aus _Geloescht zurück."
            if QMessageBox.question(self, "Dokument löschen", text) != QMessageBox.StandardButton.Yes:
                return []
        self._docs.close()                               # Vorschau gibt die Datei frei
        self.session.release_hooks = [self._docs.close]
        msgs = self.session.delete_doc(row)
        self.say("\n".join(msgs))
        self.model.refresh()
        self._start = []
        self.rebuild_preview()
        if self.session.docs:
            new = min(row, len(self.session.docs) - 1)
            self.table.selectRow(new)
            self.show_doc(new)
        else:
            self.show_doc(-1)
        self._update_undo()
        self._update_title()
        self.save_state()
        return msgs

    # ------------------------------------------------------------ Ausblenden / Loeschen vormerken
    def _update_reread(self) -> None:
        c = self.session.hidden_count()
        hidden = c["dateien"] + c["seiten"]
        dels = c["loeschen_dateien"] + c["loeschen_seiten"]
        parts = ([f"{hidden} ausgeblendet"] if hidden else []) + ([f"{dels} zum Löschen"] if dels else [])
        self.act_reread.setText("Neu einlesen" + (f" ({', '.join(parts)})" if parts else ""))
        self.act_reread.setEnabled(bool(hidden or dels))

    def hide_item(self, what: str = "dokument", row: int | None = None, page: int | None = None,
                  delete: bool = False) -> list[str]:
        """Seite / Dokument / ganze Datei ausblenden bzw. zum Loeschen vormerken (je Profil, Strg+Z)."""
        self._commit_pending()
        row = self._row_or_current(row)
        if row < 0 or (self.thread and self.thread.isRunning()):
            return []
        if page is None:
            page = self.page_index if row == self.current() else 0
        try:
            msgs = self.session.hide(row, what, page=page, delete=delete)
        except (ValueError, IndexError) as e:
            self.say(f"⚠ {e}")
            return []
        self.say("\n".join(msgs))
        self._after_list_change(row)
        return msgs

    def reread_hidden(self, include_deleted: bool | None = None) -> list[Path]:
        """Knopf 'Neu einlesen': Ausgeblendetes zurueckholen (ganze Dateien werden neu erkannt)."""
        if self.thread and self.thread.isRunning():
            self.say("Bitte warten, bis das Erkennen fertig ist.")
            return []
        c = self.session.hidden_count()
        if not any(c.values()):
            self.say("Nichts ausgeblendet.")
            return []
        if include_deleted is None:
            include_deleted = True
            if c["loeschen_dateien"] or c["loeschen_seiten"]:
                B = QMessageBox.StandardButton
                ans = QMessageBox.question(
                    self, "Neu einlesen",
                    f"Auch die zum Löschen vorgemerkten ({c['loeschen_dateien']} Datei(en), "
                    f"{c['loeschen_seiten']} Seite(n)) zurückholen?\n\nNein: nur Ausgeblendetes zurückholen.",
                    B.Yes | B.No | B.Cancel, B.No)
                if ans == B.Cancel:
                    return []
                include_deleted = ans == B.Yes
        row = self.current()
        files = self.session.reread_hidden(include_deleted)
        self.say("Neu einlesen: Ausgeblendetes wieder in der Liste" + (
            f", {len(files)} Datei(en) werden neu erkannt" if files else "") + ".")
        self._after_list_change(max(row, 0))
        if files:
            self.analyze_new(files)
        return files

    def _after_list_change(self, row: int) -> None:
        self.model.refresh()
        self._start = []
        self.page_index = 0
        self.rebuild_preview()
        if self.session.docs:
            new = min(row, len(self.session.docs) - 1)
            self.table.selectRow(new)
            self.show_doc(new)
        else:
            self.show_doc(-1)
        self._update_undo()
        self._update_title()
        self._update_reread()
        self.save_state()

    # ------------------------------------------------------------ Gelerntes teilen / zusammenfuehren
    def _share_dir(self, title: str) -> Path | None:
        from PySide6.QtWidgets import QFileDialog
        from app import shared
        st = self.session.settings
        start = getattr(st, "gemeinsam_ordner", "") or str(shared.default_folder() or "")
        folder = QFileDialog.getExistingDirectory(self, title, start)
        if not folder:
            return None
        self._save_setting(gemeinsam_ordner=folder)
        return Path(folder)

    @_guarded("Gelerntes teilen")
    def share_learned(self, folder: Path | None = None) -> Path | None:
        from app import shared
        folder = folder or self._share_dir("Gemeinsamer Ordner für Beiträge (z. B. Netzlaufwerk oder Git-Repo)")
        if folder is None:
            return None
        out, n, dropped = shared.export(folder)
        self.say(f"Gelerntes geteilt: {out} – {n} Einträge" + (
            f", {dropped} mit persönlichen Angaben (Name/Adresse/IBAN) weggelassen" if dropped else ""))
        return out

    @_guarded("Gelerntes zusammenführen")
    def merge_learned(self, folder: Path | None = None, confirm: bool = True) -> dict | None:
        from app import shared
        folder = folder or self._share_dir("Ordner mit Beiträgen (*.json) anderer Benutzer")
        if folder is None:
            return None
        p = shared.plan([folder])
        if not p["beitraege"]:
            self.say(f"Keine Beiträge in {folder}.")
            return p
        if not p["eintraege"]:
            self.say(f"Gelerntes zusammengeführt: {p['beitraege']} Beitrag/Beiträge – nichts Neues.")
            return p
        if confirm and QMessageBox.question(
                self, "Gelerntes zusammenführen",
                shared.describe(p) + "\n\nÜbernehmen? (Vorher wird gesichert; zurück: Listen › Gelerntes "
                "zurücksetzen › Sicherung zurückspielen.)") != QMessageBox.StandardButton.Yes:
            return None
        self.session.checkpoint("Gelerntes zusammenführen")
        res = shared.merge([folder])
        self.session.reload_lists()
        self._refresh_choices()
        self.say(shared.describe(res) + f"\nSicherung: {res['sicherung']}")
        self._update_undo()
        return res

    @_guarded("An Git senden")
    def send_learned_to_git(self, confirm: bool = True, runner=None) -> bool:
        from app import shared
        repo = shared.git_repo()
        if repo is None:
            self.say("Nur in der Entwicklungsumgebung (Ordner mit .git und installiertem git).")
            return False
        if confirm and QMessageBox.question(
                self, "Gelerntes an Git senden",
                f"Mein Gelerntes (ohne IBAN, Namen, Adressen, Pfade) nach\n{repo / 'gemeinsam' / 'beitraege'}\n"
                "schreiben und nur diese Datei committen und pushen?\n\n"
                "git add · git commit · git pull --rebase --autostash · git push") != QMessageBox.StandardButton.Yes:
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok = shared.send_to_git(runner=runner, log=self.say)
        finally:
            QApplication.restoreOverrideCursor()
        self.say("An Git gesendet." if ok else "⚠ Senden an Git fehlgeschlagen (siehe oben).")
        return ok

    # ------------------------------------------------------------ Dateien auf die Liste ziehen
    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        try:
            vp = self.table.viewport()
        except (AttributeError, RuntimeError):
            return False
        from app import maildrop
        if obj is vp and ev.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if ev.mimeData().hasUrls() or maildrop.is_mail_drop(ev.mimeData()):
                ev.setDropAction(Qt.DropAction.CopyAction)   # aus Outlook: kopieren, die Mail bleibt
                ev.accept()
                return True
        if obj is vp and ev.type() == QEvent.Type.Drop and ev.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in ev.mimeData().urls() if u.isLocalFile()]
            ev.acceptProposedAction()
            self.add_dropped(paths)
            return True
        if obj is vp and ev.type() == QEvent.Type.Drop and maildrop.is_mail_drop(ev.mimeData()):
            ev.setDropAction(Qt.DropAction.CopyAction)
            ev.accept()
            self.add_from_mail(ev.mimeData())
            return True
        return super().eventFilter(obj, ev)

    @_guarded("Aus Mail hinzufügen")
    def add_from_mail(self, mime, wait: bool = False) -> list[Path]:
        """Aus Outlook gezogene Mails/Anhaenge (Issue #7): in den Eingang speichern und erkennen. Die erste Datei
        kommt direkt aus dem Gezogenen, die uebrigen kurz danach ueber Outlook (waehrend des Ziehens ist Outlook
        beschaeftigt und nimmt keine Anfragen an)."""
        from app import maildrop
        from app.formats import is_supported
        wanted = maildrop.names(mime)
        if not wanted:
            self.say("⚠ Aus der Mail kam nichts Lesbares an. Bitte den Anhang zuerst speichern und dann hineinziehen.")
            return []
        usable = [n for n in wanted if n.lower().endswith(".msg") or is_supported(Path(n))]
        if len(usable) < len(wanted):
            self.say(f"{len(wanted) - len(usable)} gezogene(s) Element(e) übersprungen (keine unterstützte Datei): "
                     + ", ".join(n for n in wanted if n not in usable)[:200])
        if not usable:
            return []
        folder = maildrop.target_dir(self.session.input_dir)
        try:
            saved = maildrop.save_first(mime, folder, usable) if usable[0] == wanted[0] else []
        except OSError as e:
            self.say(f"⚠ Konnte nicht in {folder} speichern: {e}")
            return []
        rest = usable[len(saved):]

        def finish(files: list[Path]) -> list[Path]:
            if not files:
                return []
            self.say(f"Aus Mail gespeichert in {folder}: " + ", ".join(f.name for f in files))
            if self.thread and self.thread.isRunning():
                self.say("Erkennen läuft noch – die Datei(en) liegen im Eingang und kommen danach dazu"
                         + ("." if self.chk_auto.isChecked() else " («Neue Dateien erkennen»)."))
                return files
            return self.add_dropped(files, wait=wait)

        if not rest:
            return finish(saved)

        def later() -> list[Path]:
            try:
                more, missing = maildrop.save_from_outlook(rest, folder)
            except Exception as e:                   # noqa: BLE001 - Outlook weg o. ae.: melden, nicht abstuerzen
                more, missing = [], list(rest)
                debuglog.log("Aus Mail: Outlook-Fehler", fehler=f"{type(e).__name__}: {e}")
            if missing:
                self.say(f"⚠ {len(missing)} Element(e) konnte(n) nicht aus Outlook geholt werden: "
                         + ", ".join(missing)[:200] + " – bitte einzeln hineinziehen oder zuerst speichern.")
            return finish(saved + more)
        if wait:                                     # Tests
            return later()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(300, later)
        return saved

    @_guarded("Dateien hinzufügen")
    def add_dropped(self, paths: list[Path], wait: bool = False) -> list[Path]:
        """Auf die Liste gezogene Dateien/Ordner erkennen und einreihen. Sie bleiben an ihrem Ort; beim Ablegen
        werden sie wie Dateien aus dem Eingang archiviert."""
        from app import cli
        from app.formats import is_supported
        if self.thread and self.thread.isRunning():
            self.say("Bitte warten, bis das Erkennen fertig ist – dann nochmals hineinziehen.")
            return []
        found: list[Path] = []
        skipped = 0
        for p in paths:
            try:
                got = cli.collect_pdfs(p, True) if p.is_dir() else ([p] if p.is_file() and is_supported(p) else [])
            except OSError:
                got = []
            found += got
            if not got:
                skipped += 1
        if skipped:
            self.say(f"{skipped} hineingezogene(s) Element(e) übersprungen (keine unterstützte Datei).")
        hidden = self.session.hidden_files | self.session.delete_files
        if any(f in hidden for f in found):
            self.say("Ausgeblendete Dateien kommen mit «Neu einlesen» zurück.")
        known = set(self.session.known_files())
        new = [f for f in dict.fromkeys(found) if f not in known]
        if not new:
            if found:
                self.say("Die Datei(en) sind schon in der Liste.")
            return []
        self.say(f"Hineingezogen: {len(new)} Datei(en)")
        self.analyze_new(new, wait=wait)
        return new

    # ------------------------------------------------------------ Schliessen
    def _ask_file_on_close(self) -> bool:
        """Beim Schliessen: geprüfte, noch nicht abgelegte Dokumente jetzt ablegen? False = nicht schliessen."""
        self._commit_pending()
        if self.thread and self.thread.isRunning():
            return True
        n = sum(1 for d in self.session.docs if d.checked and not d.filed)
        if not n:
            return True
        B = QMessageBox.StandardButton
        ans = QMessageBox.question(
            self, "Ablegen vor dem Schliessen",
            f"{n} geprüfte Dokument(e) sind noch nicht abgelegt.\n\nJetzt ablegen?\n"
            "(Nein: bleiben in der Liste und werden beim nächsten Start wieder angezeigt.)",
            B.Yes | B.No | B.Cancel, B.Yes)
        if ans == B.Cancel:
            return False
        if ans == B.Yes:
            self.file_checked()
            failed = [d for d in self.session.docs if d.checked and not d.filed]
            if failed:
                return QMessageBox.question(
                    self, "Ablegen vor dem Schliessen",
                    f"{len(failed)} Dokument(e) konnten nicht abgelegt werden (siehe Log). Trotzdem schliessen?"
                ) == B.Yes
        return True

    def _paid_calendar(self) -> None:
        """Kalender unter dem Knopf; ein Klick auf einen Tag uebernimmt ihn."""
        import datetime
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QCalendarWidget, QMenu, QWidgetAction
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        menu = QMenu(self)
        cal = QCalendarWidget(menu)
        cal.setGridVisible(True)
        cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        cur = self.session.docs[row].values.get("Bezahlt", "")
        try:
            y, m, d = (int(x) for x in cur.split("."))
            cal.setSelectedDate(QDate(y, m, d))
        except ValueError:
            cal.setSelectedDate(QDate.currentDate())
        cal.setMaximumDate(QDate.currentDate().addYears(1))
        act = QWidgetAction(menu)
        act.setDefaultWidget(cal)
        menu.addAction(act)
        self._paid_cal = cal                              # Tests
        cal.clicked.connect(lambda qd: (self._set_paid(f"{qd.year():04d}.{qd.month():02d}.{qd.day():02d}"),
                                        menu.close()))
        menu.popup(self.btn_paid_cal.mapToGlobal(self.btn_paid_cal.rect().bottomLeft()))

    def _set_paid_pos(self, pos: str) -> None:
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        self.session.set_stamp_pos(row, pos)
        self._show_paid_pos(self.session.docs[row])
        self._show_target(self.session.docs[row])
        self._update_undo()

    def _show_paid_pos(self, d) -> None:
        cb = self.cb_paid_pos
        cb.blockSignals(True)
        k = cb.findData(d.stamp_pos)
        if k < 0:                                          # in der Vorschau markierte Stelle
            label = f"markiert ({d.stamp_pos})"
            k = cb.findText(label)
            if k < 0:
                for j in range(cb.count() - 1, -1, -1):
                    if cb.itemText(j).startswith("markiert"):
                        cb.removeItem(j)
                cb.addItem(label, d.stamp_pos)
                k = cb.count() - 1
        cb.setCurrentIndex(k)
        cb.blockSignals(False)

    def _show_paid_hint(self, d) -> None:
        """Vorschlag 'Bezahlt am ...' aus dem Text anzeigen (nur wenn das Feld leer ist)."""
        from app.pdf.stamp import find_paid_date
        from app.session import row_ready
        hint = ""
        if not d.filed and not d.values.get("Bezahlt") and row_ready(d):
            try:
                hint = find_paid_date(d.row.get("text", ""))
            except Exception:
                hint = ""
        self.btn_paid_hint.setProperty("datum", hint)
        self.btn_paid_hint.setText(f"Im PDF: bezahlt {hint} – übernehmen" if hint else "")
        self.btn_paid_hint.setVisible(bool(hint))

    @_guarded("Bezahlt-Stempel")
    def stamp_filed(self, row: int | None = None, date: str | None = None, position: str | None = None) -> str:
        """Rechtsklick: Bezahlt-Stempel auf ein schon abgelegtes PDF setzen oder entfernen.
        date/position gegeben (Tests): ohne Dialog."""
        row = self._row_or_current(row)
        if row < 0:
            return ""
        d = self.session.docs[row]
        if date is None:
            from app.gui.stamp_dialog import StampDialog
            dlg = StampDialog(self, d.values.get("Bezahlt", ""), self.session.stamp_position(d),
                              self.session.stamp_user())
            if not dlg.exec():
                return ""
            date, position = dlg.result_values()
        msg = self.session.stamp_filed(row, date, position)
        self.say(msg)
        self._docs.close()                               # Vorschau neu laden
        self.rebuild_preview()
        return msg

    def _tax_toggled(self, on: bool) -> None:
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        self.session.set_value(row, "Steuer", "ja" if on else "")
        d = self.session.docs[row]
        self.say(f"Steuerunterlage {'ja' if on else 'nein'}: {d.label}")
        self._say_learned()
        self.model.refresh()
        self._syncing = True
        self.table.selectRow(row)
        self._syncing = False
        self._show_target(d)
        self._update_undo()

    def start_pick(self, key: str) -> None:
        if self.current() < 0:
            self.pick_buttons[key].setChecked(False)
            return
        for k, b in self.pick_buttons.items():
            b.setChecked(k == key)
        self.pick_key = key
        self.tabs.setCurrentIndex(0)
        self.positions.btn_area.setChecked(False)
        self.positions.btn_cols.setChecked(False)
        self.view.set_mode("pick")
        self.statusBar().showMessage(f"{LABELS.get(key, key)}: Bereich in der Vorschau aufziehen (Esc = abbrechen)")

    def escape(self) -> None:
        """Esc: zuerst Markieren im PDF beenden; sonst laufende Arbeit abbrechen - Erkennen (auch eine laufende
        KI-Anfrage), danach KI im Hintergrund. Dialoge, Fortschrittsfenster und das Bearbeiten einer Zelle
        behandeln Esc selbst (schliessen bzw. verwerfen die Eingabe)."""
        if self.pick_key or self.view.mode == "pick":
            self.stop_pick()
            return
        if self.thread and self.thread.isRunning():
            self.cancel_run()
            return
        if getattr(self, "_ki_bg", None) is not None:
            self._stop_ki_bg()
            self.say("KI im Hintergrund abgebrochen (Esc). Die übrigen Dokumente bleiben ohne KI-Vorschlag; "
                     "nach dem nächsten Erkennen ergänzt die KI sie wieder.")
            return
        self.statusBar().clearMessage()

    def cancel_run(self) -> None:
        """Laufendes Erkennen abbrechen (Esc oder 'Abbrechen'). Bisher Erkanntes bleibt in der Liste; die
        uebrigen Dateien werden nicht gleich wieder automatisch erkannt (siehe _new_files_found)."""
        if not (self.thread and self.thread.isRunning()):
            return
        if not self.thread.user_cancelled:
            self.say("Erkennen wird abgebrochen …")
        self.thread.cancel(by_user=True)
        self.lbl_progress.setText("Wird abgebrochen …")

    def stop_pick(self) -> None:
        self.pick_key = None
        for b in self.pick_buttons.values():
            b.setChecked(False)
        if self.view.mode == "pick":
            self.view.set_mode("none")
        self.statusBar().clearMessage()

    def _picked(self, gpage: int, rect: tuple) -> None:
        key, row = self.pick_key, self.current()
        if not key or row < 0 or gpage >= len(self._gp):
            return
        prow, page = self._gp[gpage]
        if prow != row:
            self.say("Bitte im angezeigten Dokument markieren (die Seite gehört zu einem anderen Dokument).")
            return
        from app.pdf.tables import group_lines
        pdf, no = self.session.docs[row].pages[page]
        x0, y0, x1, y1 = rect
        if key == "Stempelort":                     # Stelle fuer den Bezahlt-Stempel (nur Seite 1)
            self.stop_pick()
            if page != 0:
                self.say("Der Stempel kommt auf Seite 1 des Dokuments – bitte dort markieren.")
                return
            self._set_paid_pos(f"{x0:.0f},{y0:.0f}")
            self.say(f"Bezahlt-Stempel kommt an die markierte Stelle (links oben bei {x0:.0f},{y0:.0f} pt).")
            return
        words = [w for w in self.positions.words_for(pdf, no)
                 if (w.x0 + w.x1) / 2 >= x0 and (w.x0 + w.x1) / 2 <= x1 and w.yc >= y0 and w.yc <= y1]
        text = " ".join(" ".join(w.text for w in ln) for ln in group_lines(words))
        if key == "Steuer":                         # Marker fuer Steuerunterlagen aus dem PDF
            self._pick_tax_marker(row, text)
            return
        if key == "Bezahlt":                        # Zahlungsdatum aus dem PDF (auch ausgeschrieben)
            from app.pdf.stamp import normalize_date
            self.stop_pick()
            val = normalize_date(text)
            if not val:
                self.say(f"⚠ Im markierten Bereich kein Datum gefunden: «{text or '(kein Text)'}»")
                return
            self._set_paid(val)
            self.say(f"Bezahlt aus dem PDF übernommen: {val}  (markiert: {text})")
            return
        if not text and key == "Lieferant":         # Logo ohne Text: Schriftzug lesen, sonst die KI fragen
            self.session.docs[row].picks[key] = (pdf, no, tuple(rect))
            self._pick_logo(row, pdf, no, rect)
            return
        if not text:
            self.say("Im markierten Bereich wurde kein Text gefunden (bei Scans: Texterkennung nötig).")
            return
        value = normalize_value(key, text)
        mods = QApplication.keyboardModifiers()
        cur_amount = self.session.docs[row].values.get("Betrag", "")
        if key == "Betrag" and mods & Qt.KeyboardModifier.ControlModifier and cur_amount:
            return self._add_picked_amount(row, value, text)          # Strg: dazuzaehlen, Markieren bleibt an
        self.session.docs[row].picks[key] = (pdf, no, tuple(rect))   # Bereich zum Lernen merken
        w = self.inputs[key]
        if isinstance(w, QComboBox):
            if w.findText(value) < 0:
                w.addItem(value)
            w.setCurrentText(value)
        else:
            w.setText(value)
        self.stop_pick()
        self._edited(key)
        self.say(f"{LABELS.get(key, key)} aus dem PDF übernommen: {value}"
                 + (f"  (markiert: {text})" if text != value else ""))

    def _add_picked_amount(self, row: int, value: str, text: str) -> str:
        """Strg + markieren im Feld Betrag: markierten Betrag zum bisherigen dazuzaehlen."""
        from app.recognition.fields import parse_amount
        if parse_amount(value) is None:
            self.say(f"⚠ Im markierten Bereich kein Betrag gefunden: «{text}»")
            return ""
        d = self.session.docs[row]
        before = d.values.get("Betrag", "")
        try:
            self.session.set_value(row, "Betrag", f"{before}+{value}")
        except ValueError as e:
            self.say(f"⚠ {e}")
            return ""
        self.session.last_calc = ""
        d.picks.pop("Betrag", None)                  # Summe: kein einzelner Bereich zum Lernen
        self._set_input("Betrag", d.values["Betrag"])
        self.model.refresh()
        self.table.selectRow(row)
        self._show_target(d)
        self._update_undo()
        self.say(f"Betrag: {before} + {value} = {d.values['Betrag']}  (Strg gedrückt halten für weitere; "
                 "Esc beendet das Markieren)")
        return d.values["Betrag"]

    def _pick_tax_marker(self, row: int, text: str) -> str:
        """Markierten Text als Steuer-Marker uebernehmen (vorher kuerzen/anpassen moeglich)."""
        self.stop_pick()
        if not text:
            self.say("Im markierten Bereich wurde kein Text gefunden (bei Scans: Texterkennung nötig).")
            return ""
        marker = self._ask_tax_marker(text)
        if not marker:
            return ""
        m = self.session.add_tax_marker(row, marker)
        if not m:
            self.say("Marker zu kurz (mindestens 4 Zeichen).")
            return ""
        self.say(f"Steuer-Marker gemerkt: «{m}» – Dokumente mit diesem Text werden künftig als Steuerunterlage "
                 "markiert (Strg+Z = zurück).")
        self.show_doc(row)
        self.model.refresh()
        self._update_undo()
        return m

    def _ask_tax_marker(self, text: str) -> str:
        val, ok = QInputDialog.getText(self, "Marker für Steuerunterlagen",
                                       "Dieser Text kennzeichnet Steuerunterlagen (kürzen, was nicht immer gleich "
                                       "ist, z. B. Jahreszahlen):", text=" ".join(text.split())[:120])
        return val.strip() if ok else ""

    # ------------------------------------------------------------ Vorladen
    def _pick_logo(self, row: int, pdf, no: int, rect) -> None:
        """Markiertes Logo: erst Texterkennung des Ausschnitts, sonst das Bildmodell der KI."""
        import pymupdf
        from app.recognition.logo import _ocr
        from app.recognition.supplier import match_known
        self.stop_pick()
        known = self.session.known_folders()
        text = ""
        try:
            with pymupdf.open(str(self.session.local_path(pdf))) as doc:
                text = _ocr(doc[no - 1], pymupdf.Rect(rect), self.session.settings)
        except Exception:
            text = ""
        if text:
            name = match_known(text, known) or next(
                (match_known(w, known) for w in sorted(text.split(), key=len, reverse=True)
                 if len(w) >= 3 and match_known(w, known)), None)
            if name:
                self._set_input("Lieferant", name)
                self._edited("Lieferant")
                self.say(f"Lieferant aus dem Logo gelesen: {name} (Schriftzug «{text}»)")
                return
        if not self.session.settings.ollama_vision_model:
            self.say("Im Logo wurde kein bekannter Name gelesen"
                     + (f" (Texterkennung: «{text}»)" if text else "")
                     + ". Für Logos ohne lesbaren Schriftzug ein Bildmodell einstellen (Menü KI › Bildmodell).")
            return
        from app.gui.ki_dialog import KiWorker
        from app.llm.ollama import identify_logo, region_image
        settings, path = self.session.settings, self.session.local_path(pdf)
        uid = self.session.docs[row].uid
        self.say("Logo wird von der KI gelesen …")
        w = KiWorker(lambda: identify_logo(region_image(path, no, rect), settings, known), self)
        w.done.connect(lambda name, err, uid=uid: self._logo_done(uid, name, err))
        self._logo_worker = w
        w.start()

    def _logo_done(self, uid: int, name, err: str) -> None:
        from app.recognition.supplier import match_known
        self._logo_worker = None
        if err:
            self.say(f"KI: {err}")
            return
        if not name:
            self.say("Die KI hat das Logo nicht erkannt – Lieferant bitte von Hand wählen.")
            return
        row = next((i for i, d in enumerate(self.session.docs) if d.uid == uid), -1)
        if row < 0:
            return
        folder = match_known(name, self.session.known_folders()) or name
        if row != self.current():
            self.table.selectRow(row)
        self._set_input("Lieferant", folder)
        self._edited("Lieferant")
        self.say(f"Lieferant aus dem Logo (KI): {folder}" + (f" (gelesen: {name})" if folder != name else ""))

    def _image(self, pdf: Path, no: int):
        img = self.images.get((pdf, no))
        if img is None:
            img = render_image(self._docs.get(self.session.local_path(pdf)), no)
            self.images.put((pdf, no), img)
        return img

    def _schedule_preload(self, row: int) -> None:
        """Aktuelles Dokument zuerst, dann die naechsten drei, dann das vorherige."""
        docs = self.session.docs
        if not (0 <= row < len(docs)):
            return
        tasks = []
        cur = docs[row].pages
        tasks += [("bild", p, n) for p, n in cur]
        tasks += [("woerter", p, n) for p, n in cur]
        for k in (row + 1, row + 2, row + 3, row - 1):
            if 0 <= k < len(docs):
                tasks += [("bild", p, n) for p, n in docs[k].pages[:10]]
        if row + 1 < len(docs):
            tasks += [("woerter", p, n) for p, n in docs[row + 1].pages[:5]]
        self.preloader.schedule(tasks)

    def _preloaded(self, kind: str, pdf, no: int) -> None:
        row = self.current()
        if kind == "woerter" and row >= 0 and (pdf, no) in self.session.docs[row].pages:
            self._summary_soon()

    def _summary_soon(self) -> None:
        """Zusammenfassung der Positionen neu - gebuendelt: das Vorladen meldet jede Seite einzeln, und jede
        Neuberechnung geht ueber ALLE Seiten (bei 18 Seiten sonst 18 x 18 Seiten im Hauptfenster)."""
        if not hasattr(self, "_summary_timer"):
            from PySide6.QtCore import QTimer
            self._summary_timer = QTimer(self)
            self._summary_timer.setSingleShot(True)
            self._summary_timer.setInterval(400)
            self._summary_timer.timeout.connect(self._refresh_summary)
        self._summary_timer.start()

    # ------------------------------------------------------------ Positionen des Dokuments
    def _pos_visible(self) -> bool:
        return self.tabs.currentWidget() is self.pos_tab

    def _tab_changed(self) -> None:
        if self._pos_visible():
            row = self.current()
            if row >= 0:
                d = self.session.docs[row]
                self._load_positions()
                self._refresh_summary()
        self._sync_table_overlay()

    def _refresh_summary(self) -> None:
        row = self.current()
        from PySide6.QtWidgets import QTableWidgetItem
        if row < 0:
            self.all_grid.setRowCount(0)
            self.lbl_pages.setText("")
            self.lbl_sum.setText("")
            return
        d = self.session.docs[row]
        cols, rows, notes = self.session.all_positions(d, only_loaded=True)
        self.lbl_pages.setText(" · ".join(notes))
        total = self.session.positions_sum(cols, rows)
        amount = d.values.get("Betrag", "")
        if total is None:
            self.lbl_sum.setText("Keine Betrag-Spalte (Rolle 'Betrag' setzen) - keine Summenkontrolle.")
        else:
            try:
                diff = float(amount) - total if amount else None
            except ValueError:
                diff = None
            if diff is None:
                self.lbl_sum.setText(f"Summe Positionen: {total:.2f}")
            elif abs(diff) < 0.01:
                self.lbl_sum.setText(f"<span style='color:#1a7a1a'>Summe Positionen {total:.2f} = Betrag {amount} ✓</span>")
            else:
                self.lbl_sum.setText(f"<span style='color:#b36b00'>Summe Positionen {total:.2f} · Betrag {amount} · "
                                     f"Differenz {diff:+.2f} (z. B. MwSt, Rabatt, Rundung)</span>")
        self.all_grid.clear()
        self.all_grid.setColumnCount(len(cols))
        self.all_grid.setRowCount(len(rows))
        self.all_grid.setHorizontalHeaderLabels(cols)
        for i, r in enumerate(rows):
            for k, v in enumerate(r):
                self.all_grid.setItem(i, k, QTableWidgetItem(v))
        self.all_grid.resizeColumnsToContents()
        for k in range(len(cols)):
            self.all_grid.setColumnWidth(k, min(self.all_grid.columnWidth(k), 260))

    def _load_positions(self, force: bool = False) -> None:
        """Positionen der angezeigten Seite: von Hand bearbeitete Tabelle des Dokuments, sonst Vorlage/automatisch."""
        row = self.current()
        if row < 0 or row >= len(self.session.docs):
            return
        d = self.session.docs[row]
        if not d.pages:
            return
        key = d.pages[min(max(self.page_index, 0), len(d.pages) - 1)]
        sup = d.values.get("Lieferant", "")
        if key in d.tables:                       # gespeichert: von Hand bearbeitet oder 'ohne Tabelle'
            self.positions.show_table(*key, sup, d.tables[key])
        else:
            self.positions.load(*key, sup, force=force or self.positions._loaded == key
                                and self.positions.table is not None and self.positions.table.source == "von Hand")
        self._sync_table_overlay()

    def no_table_here(self) -> None:
        row = self.current()
        if row < 0:
            return
        self.session.checkpoint("Seite ohne Tabelle")
        key = self.session.docs[row].pages[self.page_index]       # angezeigte Seite
        self.session.docs[row].tables[key] = []
        if self.positions._loaded == key:
            self.positions.tables, self.positions.cur = [], -1
            self.positions.manual = True           # bewusst ohne Tabelle (bleibt so gespeichert)
            self.positions._show()
        self._refresh_summary()
        self.say("Tabelle dieser Seite verworfen ('Automatisch erkennen' holt sie zurück).")

    def copy_all_positions(self) -> None:
        row = self.current()
        if row < 0:
            return
        from app.pdf.tables import to_tsv
        cols, rows, _ = self.session.all_positions(self.session.docs[row])
        if not rows:
            self.say("Keine Positionen in diesem Dokument.")
            return
        QApplication.clipboard().setText(to_tsv([cols] + rows))
        self._refresh_summary()
        self.say(f"{len(rows)} Positionen aller Seiten kopiert - in Excel mit Strg+V einfügen.")

    def _remember_table(self) -> None:
        """Von Hand angepasste Tabelle beim Dokument merken (gilt fuer XML); sonst wird beim Ablegen
        mit dem dann gewaehlten Lieferanten (Vorlage) bzw. automatisch neu erkannt."""
        row, key = self.current(), self.positions._loaded
        if row < 0 or not key or key not in self.session.docs[row].pages:
            return
        tables = self.session.docs[row].tables
        tl = self.positions.tables
        if self.positions.manual or any(t.source == "von Hand" for t in tl):
            tables[key] = list(tl)                 # von Hand: alle Tabellen der Seite merken
        else:
            tables.pop(key, None)                  # 'Automatisch erkennen' hebt auch 'keine Tabelle' auf
        self._refresh_summary()

    def _list_edited(self, row: int) -> None:
        self._say_learned()
        self._update_title()
        if row == self.current():
            self.show_doc(row)

    def _hide_filed_toggled(self, on: bool) -> None:
        st = Settings.load()
        st.abgelegte_ausblenden = on
        st.save()
        self.session.settings.abgelegte_ausblenden = on
        if on:
            self._drop_filed()

    def _drop_filed(self, cur=None, row: int | None = None) -> None:
        """Abgelegte Dokumente aus der Liste nehmen; Auswahl bleibt beim gewaehlten bzw. in der Naehe."""
        if row is None:
            row = self.current()
        if cur is None and 0 <= row < len(self.session.docs):
            cur = self.session.docs[row]
        n = self.session.drop_filed()
        if not n:
            return
        self.model.refresh()
        self._start = []
        self.rebuild_preview()
        docs = self.session.docs
        if docs:
            new = docs.index(cur) if cur in docs else min(max(row, 0), len(docs) - 1)
            self.table.selectRow(new)
            self.show_doc(new)
        else:
            self.show_doc(-1)
        self._update_title()
        self.save_state()                         # sonst kamen sie nach einem Neustart aus der alten Liste zurueck
        self.say(f"{n} abgelegte(s) Dokument(e) aus der Liste genommen.")

    @_guarded("Bezahlt-Stempel")
    def stamp_any_pdf(self, path: str | None = None, date: str | None = None,
                      position: str | None = None) -> str:
        """Bezahlt-Stempel auf eine beliebige (abgelegte) PDF-Datei - auch wenn sie nicht mehr in der Liste ist."""
        from app.pdf import stamp
        if path is None:
            from PySide6.QtWidgets import QFileDialog
            start = str(self.session.profile.empfaenger[0].ablage) if self.session.profile.empfaenger else ""
            path, _ = QFileDialog.getOpenFileName(self, "Abgelegtes PDF stempeln", start, "PDF (*.pdf)")
            if not path:
                return ""
        if date is None:
            from app.gui.stamp_dialog import StampDialog
            try:
                import pymupdf
                with pymupdf.open(path) as doc:
                    cur = stamp.read(doc)
            except Exception:
                cur = ""
            dlg = StampDialog(self, cur, self.session.settings.stempel_ort or "automatisch",
                              self.session.stamp_user())
            if not dlg.exec():
                return ""
            date, position = dlg.result_values()
        try:
            where = stamp.stamp_file(path, date, self.session.stamp_user(), position or "automatisch")
        except Exception as e:
            msg = f"Stempel nicht möglich: {type(e).__name__}: {e}"
        else:
            msg = (f"Bezahlt-Stempel {date} gesetzt ({where.where}): {path}" if date
                   else f"Bezahlt-Stempel entfernt: {path}") + (f"\n⚠ {where.note}" if where.note else "")
        self.say(msg)
        return msg

    def _xml_toggled(self, on: bool) -> None:
        if on == self.session.xml_on:
            return
        self.session.set_xml(on)
        where = f" (Profil {self.session.profile.name})" if self.session.profile.name else ""
        self.say("XML-Dateien werden beim Ablegen " + ("mitgespeichert" if on else "nicht mehr gespeichert")
                 + where + ".")

    # ------------------------------------------------------------ Profile, Export, Import
    def _stop_thread(self) -> None:
        """Laufendes Erkennen beenden (z. B. vor einem Profilwechsel)."""
        self._stop_ki_bg()
        if self.thread and self.thread.isRunning():
            self.thread.cancel()
            self.thread.wait(15000)               # haelt nach der aktuellen Seite an
            QApplication.processEvents()
            if self.thread.isRunning():           # Seite dauert noch: im Hintergrund auslaufen lassen;
                self._old_threads.append(self.thread)   # seine Ergebnisse werden verworfen
        self.thread = None
        self.progress.hide()
        self.lbl_progress.hide()
        self.act_run.setText("Erkennen")

    def _reload_session(self, profile: str | None) -> None:
        """Einstellungen neu laden; die aktuelle Liste (Korrekturen) bleibt erhalten."""
        self._stop_thread()
        old = self.session
        try:
            new = Session(profile=profile or None, use_ocr=self.use_ocr, ablage=self.ablage)
        except KeyError:
            new = Session(use_ocr=self.use_ocr, ablage=self.ablage)
        new.docs, new.pages, new._words = old.docs, old.pages, old._words
        new.last_protocol, new.undo_stack, new.local = old.last_protocol, old.undo_stack, old.local
        same_input = Path(old.profile.eingang or ".") == Path(new.profile.eingang or ".")
        if old.input_dir and new.profile.name == old.profile.name and same_input:
            new.input_dir = old.input_dir             # z. B. per 'Ordner wählen' gewaehlter Eingang bleibt
        new.replan()
        self.session = new
        remember_last_profile(new.profile.name)
        self.model.s = new
        self.model.refresh()
        self._load_profile_combo()
        self.chk_xml.setChecked(new.xml_on)
        self._start = []
        row = self.current()
        if new.docs:
            self.rebuild_preview()
            self.table.selectRow(max(row, 0))
            self.show_doc(max(row, 0))
        self._update_title()

    @_guarded("Profile")
    def manage_profiles(self) -> None:
        from app.gui.profiles_dialog import ProfilesDialog
        dlg = ProfilesDialog(parent=self)
        remember_geometry(dlg, "profile")
        old_input = self.session.input_dir
        if self.session.profile.name in dlg.profiles:
            names = sorted(dlg.profiles, key=str.casefold)
            dlg.lst_prof.setCurrentRow(names.index(self.session.profile.name))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            keep = self.session.profile.name if self.session.profile.name in dlg.profiles else dlg.active
            self._reload_session(keep)
            self.say("Profile gespeichert.")
            new_input = Path(self.session.profile.eingang) if self.session.profile.eingang else None
            if new_input and (old_input is None or Path(old_input) != new_input):
                self.set_input(new_input, previous=old_input)     # Eingang geaendert: gleich lesen

    # ------------------------------------------------------------ Profile exportieren / importieren
    @_guarded("Profile exportieren")
    def export_profiles(self, names: list[str] | None = None, target: Path | None = None) -> Path | None:
        from PySide6.QtWidgets import QFileDialog
        from app import profile_io
        from app.gui.profile_io_dialog import ProfileExportDialog
        st = Settings.load()
        all_names = sorted(st.profile or {}, key=str.casefold)
        if not all_names:
            self.say("Es gibt noch keine Profile.")
            return None
        if names is None:
            dlg = ProfileExportDialog(self, all_names)
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.selected():
                return None
            names = dlg.selected()
        if target is None:
            import time
            start = str(Path(self._last_folder("daten") or Path.home()) / f"rechnungs-sortierer-profile_{time.strftime('%Y-%m-%d')}.json")
            path, _ = QFileDialog.getSaveFileName(self, "Profile speichern", start, "Profile (*.json)")
            if not path:
                return None
            target = Path(path)
        out, done = profile_io.export_profiles(target, names, st)
        self._remember_folder("daten", out.parent)
        self.say(f"Profile exportiert ({', '.join(done)}): {out}")
        return out

    @_guarded("Profile importieren")
    def import_profiles(self, source: Path | None = None, names: list[str] | None = None,
                        mode: str | None = None, mapping: list | None = None) -> dict | None:
        from PySide6.QtWidgets import QFileDialog
        from app import profile_io
        from app.gui.profile_io_dialog import ProfileImportDialog
        if source is None:
            path, _ = QFileDialog.getOpenFileName(self, "Profile importieren", self._last_folder("daten"),
                                                  "Profile (*.json)")
            if not path:
                return None
            source = Path(path)
        try:
            profiles = profile_io.read_file(source)
        except ValueError as e:
            self.warn("Profile importieren", f"{source}\n\n{e}")
            return None
        existing = set(Settings.load().profile or {})
        if names is None:
            dlg = ProfileImportDialog(self, sorted(profiles, key=str.casefold), existing, profile_io.roots(profiles))
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.selected():
                return None
            names, mode, mapping = dlg.selected(), dlg.chosen_mode(), dlg.mapping()
        rep = profile_io.import_profiles(profiles, names, mode or "umbenennen", mapping or [])
        self._remember_folder("daten", source.parent)
        text = profile_io.describe(rep)
        self.say("Profile importiert:\n" + text)
        keep = self.session.profile.name
        self._reload_session(keep if keep in (Settings.load().profile or {}) else None)
        if rep["fehlende_ordner"]:
            self.warn("Profile importiert", text + "\n\nOrdner anlegen oder Pfade ändern: Datei › Profile verwalten.")
        return rep

    # ------------------------------------------------------------ Speicherort der Benutzerdaten
    @_guarded("Speicherort der Benutzerdaten")
    def choose_data_dir(self, folder: Path | None = None, confirm: bool = True):
        from PySide6.QtWidgets import QFileDialog
        from app import datadir
        from app.settings import data_dir, default_data_dir
        cur = data_dir()
        if folder is None:
            path = QFileDialog.getExistingDirectory(
                self, f"Speicherort der Benutzerdaten (jetzt: {cur})", str(cur.parent))
            if not path:
                return None
            folder = Path(path)
        if confirm and QMessageBox.question(
                self, "Speicherort der Benutzerdaten",
                f"Benutzerdaten (Einstellungen, Profile, Gelerntes, Protokolle) künftig hier speichern?\n\n{folder}"
                f"\n\nDie Daten werden von\n{cur}\nhierher kopiert (der alte Ordner bleibt). Gilt ab dem nächsten "
                f"Start der App. Standard wäre: {default_data_dir()}") != QMessageBox.StandardButton.Yes:
            return None
        pointer, n = datadir.move_to(folder)
        self.say(f"Speicherort der Benutzerdaten: {folder} ({n} Dateien kopiert; gilt ab dem nächsten Start). "
                 f"Festgehalten in {pointer}.")
        return pointer

    # ------------------------------------------------------------ Update von GitHub
    def _update_fetch(self, done) -> QThread:
        """Neuestes Release im Hintergrund holen; done(Release | UpdateError)."""
        from app import updater
        repo = self.session.settings.update_repo or updater.DEFAULT_REPO
        channel = getattr(self.session.settings, "update_kanal", "release") or "release"

        class Fetch(QThread):
            result = Signal(object)

            def run(job):
                try:
                    job.result.emit(updater.latest(repo, channel=channel))
                except updater.UpdateError as e:
                    job.result.emit(e)
                except Exception as e:                       # nie abstuerzen
                    job.result.emit(updater.UpdateError(f"{type(e).__name__}: {e}"))
        job = Fetch(self)
        job.result.connect(done)
        self._update_job = job
        job.start()
        return job

    def set_update_channel(self, channel: str) -> str:
        """Hilfe › Update-Kanal: 'release' (nur stabile Versionen) oder 'rc' (auch Release Candidates)."""
        from app.updater import CHANNELS
        if channel not in CHANNELS:
            raise ValueError(channel)
        self._save_setting(update_kanal=channel)
        for k, a in getattr(self, "update_channel_actions", {}).items():
            a.setChecked(k == channel)
        self._update_rel = None
        self.act_update_tb.setVisible(False)
        self.say(f"Update-Kanal: {CHANNELS[channel]}"
                 + (" – Rückweg auf eine ältere stabile Version: deren Setup von GitHub von Hand installieren."
                    if channel == "release" and "rc" in VERSION.lower() else ""))
        return channel

    def set_update_token(self, value: str | None = None, test: bool = True) -> bool:
        """Hilfe › Update-Zugang: GitHub-Token fuer ein privates Repo (leer = entfernen)."""
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        from app import secret, updater
        st = self.session.settings
        if value is None:
            src = updater.token_source(st)
            value, ok = QInputDialog.getText(
                self, "Update-Zugang (GitHub-Token)",
                f"Token für github.com/{st.update_repo} (privates Repo).\n"
                "Erstellen: GitHub › Settings › Developer settings › Fine-grained tokens › nur dieses Repo, "
                "Recht «Contents: Read-only».\n"
                + (f"Jetzt: Token vorhanden ({src}). " if src else "Jetzt: kein Token. ")
                + "Leer lassen und OK = eingetragenen Token entfernen.",
                QLineEdit.EchoMode.Password, "")
            if not ok:
                return False
        value = (value or "").strip()
        if value and test:
            try:
                rel = updater.latest(st.update_repo or updater.DEFAULT_REPO, tok=value)
                self.say(f"Update-Zugang geprüft: neuestes Release {rel.tag}.")
            except updater.UpdateError as e:
                if QMessageBox.question(self, "Update-Zugang", f"{e}\n\nToken trotzdem speichern?") \
                        != QMessageBox.StandardButton.Yes:
                    return False
        self._save_setting(update_token=secret.protect(value))
        self._update_rel = None
        self.say("Update-Zugang gespeichert (verschlüsselt)." if value else "Update-Zugang entfernt.")
        return True

    def show_logs(self, show: bool = True):
        """Hilfe › Protokolle: Groessen, 'Jetzt aufraeumen', 'Ordner oeffnen'."""
        from app import logs
        from app.settings import data_dir
        dlg = QDialog(self)
        dlg.setWindowTitle("Protokolle")
        dlg.resize(620, 300)
        lay = QVBoxLayout(dlg)
        lbl = QLabel(logs.text(self.session.settings))
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(lbl)
        row = QHBoxLayout()
        b_clean = QPushButton("Jetzt aufräumen")
        b_open = QPushButton("Ordner öffnen")
        b_close = QPushButton("Schliessen")

        def clean():
            res = self.cleanup_logs()
            lbl.setText(logs.text(self.session.settings))
            return res
        b_clean.clicked.connect(clean)
        b_open.clicked.connect(lambda: self._open_folder(data_dir()))
        b_close.clicked.connect(dlg.accept)
        for b in (b_clean, b_open):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(b_close)
        lay.addLayout(row)
        dlg.clean, dlg.label = clean, lbl
        if show:
            dlg.exec()
        return dlg

    def cleanup_logs(self) -> dict:
        from app import logs
        res = logs.cleanup(self.session.settings)
        self.say(f"Protokolle aufgeräumt: {res['geloescht']} alte Dateien gelöscht ({res['frei_mb']:g} MB), "
                 f"{res['zusammengefuehrt']} Ablage-Protokolle je Jahr zusammengeführt.")
        return res

    def auto_cleanup_logs(self, wait: bool = False):
        """Beim Start hoechstens einmal am Tag still im Hintergrund aufraeumen."""
        import threading
        import time
        from app import logs
        today = time.strftime("%Y.%m.%d")
        if getattr(self.session.settings, "protokoll_letzte_pflege", "") == today:
            return None
        self._save_setting(protokoll_letzte_pflege=today)
        settings = self.session.settings

        def run():
            try:
                logs.cleanup(settings)
            except Exception as e:                 # nie stoeren
                debuglog.log("Protokolle aufraeumen fehlgeschlagen", fehler=f"{type(e).__name__}: {e}")
        t = threading.Thread(target=run, daemon=True, name="protokolle")
        t.start()
        if wait:
            t.join()
        return t

    def auto_update_check(self) -> None:
        """Beim Start: hoechstens einmal am Tag still nachsehen; bei neuer Version den Knopf ⬆ Update zeigen."""
        import time
        st = self.session.settings
        today = time.strftime("%Y.%m.%d")
        if not st.update_pruefen or st.update_letzte_pruefung == today:
            return
        self._save_setting(update_letzte_pruefung=today)
        self._update_fetch(lambda r: self._update_found(r, quiet=True))

    def _update_found(self, rel, quiet: bool) -> None:
        from app import updater
        self._update_rel = None
        if isinstance(rel, Exception):
            if not quiet:
                self.warn("Nach Updates suchen", str(rel))
            return
        if not updater.is_newer(rel.tag, VERSION):
            self.act_update_tb.setVisible(False)
            if not quiet:
                QMessageBox.information(self, "Nach Updates suchen",
                                        f"Du hast die neueste Version ({VERSION}).\nNeuestes Release: {rel.tag}")
            return
        self._update_rel = rel
        self.act_update_tb.setText(f"⬆ Update {rel.tag}" + (" (RC)" if rel.prerelease else ""))
        self.act_update_tb.setVisible(True)
        self.say(f"Neue Version auf GitHub: {rel.tag} – Knopf «⬆ Update» oder Hilfe › Nach Updates suchen.")
        if not quiet:
            self.offer_update(rel)

    def check_update(self, wait: bool = False):
        """Hilfe › Nach Updates suchen (und Knopf ⬆ Update)."""
        rel = getattr(self, "_update_rel", None)
        if rel is not None:
            return self.offer_update(rel)
        self.say("Suche nach Updates …")
        job = self._update_fetch(lambda r: self._update_found(r, quiet=False))
        if wait:
            job.wait()
            QApplication.processEvents()
        return job

    def offer_update(self, rel, confirm: bool = True, wait: bool = False):
        """Neue Version anbieten: herunterladen (mit Fortschritt), dann App schliessen und Setup starten."""
        from PySide6.QtWidgets import QProgressDialog
        from app import updater
        from app.settings import data_dir, is_frozen
        notes = (rel.notes or "").strip()
        if not is_frozen():
            text = (f"Neue Version {rel.tag} (du hast {VERSION}).\n\nDas ist die Python-Version (Entwicklung): "
                    "aktualisieren mit «git pull» bzw. einem neuen Paket. Release-Seite öffnen?")
            if not confirm or QMessageBox.question(self, "Update", text) == QMessageBox.StandardButton.Yes:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl(rel.url))
            return None
        if confirm:
            box = QMessageBox(QMessageBox.Icon.Question, "Update",
                              f"Neue Version {rel.tag} (du hast {VERSION})."
                              + ("\nDas ist ein Release Candidate (Vorabversion zum Testen)." if rel.prerelease
                                 else "") + "\n\nJetzt herunterladen "
                              f"({rel.size / 1e6:.0f} MB) und installieren? Die App wird dafür geschlossen; "
                              "Einstellungen, Profile und Gelerntes bleiben.",
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            if notes:
                box.setDetailedText(notes)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return None
        dlg = QProgressDialog(f"{rel.tag} wird heruntergeladen …", "Abbrechen", 0, 1000, self)
        dlg.setWindowTitle("Update")
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)

        class Get(QThread):
            step = Signal(object, object)           # Bytes: als Python-Zahl (Qt-int endet bei 2.1 GB)
            result = Signal(object)

            def run(job):
                try:
                    job.result.emit(updater.download(rel, progress=lambda a, b: job.step.emit(a, b),
                                                     cancelled=dlg.wasCanceled))
                except updater.UpdateError as e:
                    job.result.emit(e)
                except Exception as e:
                    job.result.emit(updater.UpdateError(f"{type(e).__name__}: {e}"))

        def step(done: int, total: int) -> None:
            if total:
                dlg.setValue(int(done * 1000 / total))
                dlg.setLabelText(f"{rel.tag}: {done / 1e6:.0f} von {total / 1e6:.0f} MB")

        def finished(res) -> None:
            dlg.close()
            self._update_setup = res
            if isinstance(res, Exception):
                self.warn("Update", str(res))
                return
            self.say(f"Update heruntergeladen: {res}")
            self.save_state()
            if self.close():                              # fragt ggf. nach dem Ablegen; Abbrechen = kein Update
                updater.start_installer(res, data_dir())
                QApplication.quit()
            else:
                self.say(f"Update nicht gestartet (App bleibt offen). Setup liegt in {res}")

        job = Get(self)
        job.step.connect(step)
        job.result.connect(finished)
        self._update_get = job
        job.start()
        if wait:
            job.wait()
            QApplication.processEvents()
        return job

    def _last_folder(self, kind: str) -> str:
        """Zuletzt gewaehlter Ordner ('installation' oder 'daten'), sofern es ihn noch gibt."""
        d = getattr(Settings.load(), f"ordner_{kind}", "")
        return d if d and Path(d).is_dir() else ""

    def _remember_folder(self, kind: str, folder: Path) -> None:
        st = Settings.load()
        if getattr(st, f"ordner_{kind}", "") != str(folder):
            setattr(st, f"ordner_{kind}", str(folder))
            st.save()

    @_guarded("Ganze App exportieren")
    def export_app(self) -> None:
        from app.bundle import build, default_target
        with_data = QMessageBox.question(
            self, "Ganze App exportieren",
            "Benutzerdaten mitnehmen?\n(Profile, Empfänger, Gelerntes, Vorlagen, Lieferanten, Kategorien, "
            "Typen, Protokolle - keine PDFs)") == QMessageBox.StandardButton.Yes
        models = self.choose_models()
        if models is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Installationspaket speichern – wohin?",
                                              str(default_target(with_data, self._last_folder("installation"))),
                                              "ZIP (*.zip)")
        if not path:
            return
        self._remember_folder("installation", Path(path).parent)
        if models and not self._fat32_ok(Path(path).parent, getattr(self, "_models_bytes", 0) + 300_000_000):
            return
        self.begin(f"App exportieren nach {path}" + (" (mit Benutzerdaten)" if with_data else "")
                   + (f" mit KI-Modellen: {', '.join(models)}" if models else ""))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        prog = self._byte_progress("KI-Modelle werden ins Paket geschrieben …") if models else None
        try:
            out = build(Path(path), with_data=with_data, models=models, progress=prog)
        except (OSError, ValueError) as e:
            self.warn("Ganze App exportieren", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self._close_progress()
        self.say(f"Installationspaket gespeichert: {out}\nAuf dem anderen Rechner entpacken und "
                 "Installieren.bat doppelklicken.")
        self.inform("Ganze App exportieren",
                                f"Gespeichert:\n{out}\n\nAuf dem anderen Rechner entpacken und "
                                "Installieren.bat doppelklicken.")

    @_guarded("Benutzerdaten exportieren")
    def export_data(self) -> None:
        from app.datenpaket import default_export_path, export_data
        path, _ = QFileDialog.getSaveFileName(self, "Benutzerdaten exportieren – wohin?",
                                              str(default_export_path(self._last_folder("daten"))), "ZIP (*.zip)")
        if not path:
            return
        self._remember_folder("daten", Path(path).parent)
        self.say(f"Benutzerdaten gespeichert: {export_data(Path(path))}")
        models = self.choose_models()
        if models and not self._fat32_ok(Path(path).parent, getattr(self, "_models_bytes", 0)):
            models = []
        if models:
            from app.llm.modelpack import export_models
            target = Path(path).with_name(Path(path).name.replace("-daten", "-modelle")
                                          if "-daten" in Path(path).name else "rechnungs-sortierer-modelle.zip")
            self.begin(f"KI-Modelle exportieren: {', '.join(models)}")
            prog = self._byte_progress("KI-Modelle werden geschrieben …")
            try:
                out = export_models(models, target, progress=prog)
            except (OSError, ValueError) as e:
                self.warn("KI-Modelle exportieren", str(e))
                return
            finally:
                self._close_progress()
            self.say(f"KI-Modelle gespeichert: {out}\nAuf dem neuen Rechner neben das Datenpaket legen "
                     "(Import fragt danach) oder Datei › KI-Modelle importieren…")

    def choose_models(self, with_mode: bool = False) -> list[str] | None:
        """Dialog: welche KI-Modelle mitnehmen? [] = keine, None = abgebrochen.

        Erscheint, sobald es Modell-Dateien gibt, Ollama Modelle meldet oder Bewertungen da sind - auch wenn die
        Dateien nicht gefunden werden (dann mit Hinweis und 'Ordner der Modelle…'). Vorher erschien er dann gar
        nicht, ohne Meldung."""
        from app.llm import modelpack
        from app.llm.ratings import load
        models = modelpack.list_models()
        api = modelpack.ollama_names() or []          # nur wirklich vorhandene (ohne Cloud/unvollstaendig)
        rated = sorted({e["modell"] for e in load()})  # nur fuer die Statistik, nicht als Modell
        debuglog.log("KI-Modelle fuer den Export", ordner=modelpack.models_dir(), dateien=len(models),
                     ollama=len(api), bewertet=len(rated))
        if not models and not api and not rated:
            self.say("Keine KI-Modelle gefunden (Ollama nicht erreichbar, keine Modell-Dateien in "
                     + "; ".join(str(p) for p in modelpack.candidate_dirs()) + ") – Export ohne Modelle.")
            return []
        from app.gui.models_dialog import ModelsDialog
        dlg = ModelsDialog(self, None, known=api, with_mode=with_mode)
        if not dlg.exec():
            return None
        sel = dlg.selected()
        self._models_internet = with_mode and dlg.mode == "internet"
        self._models_bytes = 0 if self._models_internet else dlg.size_of(sel)
        return sel

    def _fat32_ok(self, folder: str | Path, size: int) -> bool:
        """Ziel FAT32 und Datei ueber 4 GB? Dann warnen; True = trotzdem weiter."""
        from app.storage.volume import too_big_for
        warn = too_big_for(folder, size)
        if not warn:
            return True
        self.say("⚠ " + warn)
        return QMessageBox.question(self, "Ziel zu klein (FAT32)", warn + "\n\nTrotzdem weiter?") \
            == QMessageBox.StandardButton.Yes

    def _byte_progress(self, label: str):
        from PySide6.QtWidgets import QProgressDialog
        dlg = QProgressDialog(label, "", 0, 1000, self)
        dlg.setCancelButton(None)
        dlg.setWindowTitle("KI-Modelle")
        dlg.setMinimumDuration(300)
        self._prog_dlg = dlg

        def step(done: int, total: int) -> None:
            from app.llm.modelpack import size_text
            dlg.setValue(int(1000 * done / total) if total else 1000)
            dlg.setLabelText(f"{label}\n{size_text(done)} von {size_text(total)}")
            QApplication.processEvents()
        return step

    def _close_progress(self) -> None:
        dlg = getattr(self, "_prog_dlg", None)
        if dlg is not None:
            dlg.close()
            self._prog_dlg = None

    @_guarded("KI-Modelle importieren")
    def import_models(self, path: str | None = None) -> list[str]:
        """KI-Modelle aus einem Paket (ZIP oder Ordner ki-modelle) in Ollama einspielen."""
        from app.llm.modelpack import import_models
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "KI-Modelle importieren",
                                                  self._last_folder("daten") or str(Path.home()), "ZIP (*.zip)")
            if not path:
                return []
        self.begin(f"KI-Modelle importieren aus {path}")
        prog = self._byte_progress("KI-Modelle werden eingespielt …")
        try:
            msgs = import_models(Path(path), progress=prog)
        except (OSError, ValueError) as e:
            self.warn("KI-Modelle importieren", str(e))
            return []
        finally:
            self._close_progress()
        self.say("\n".join(msgs))
        return msgs

    @_guarded("Benutzerdaten importieren")
    def import_data(self) -> None:
        from app.datenpaket import import_data
        path, _ = QFileDialog.getOpenFileName(self, "Benutzerdaten importieren",
                                              self._last_folder("daten") or str(Path.home()), "ZIP (*.zip)")
        if not path:
            return
        self._remember_folder("daten", Path(path).parent)
        if QMessageBox.question(self, "Benutzerdaten importieren",
                                "Die aktuellen Einstellungen werden ersetzt (vorher gesichert). Weiter?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.begin(f"Benutzerdaten importieren aus {path}")
        try:
            msgs = import_data(Path(path))
        except (OSError, ValueError) as e:
            self.warn("Benutzerdaten importieren", str(e))
            return
        self.say("\n".join(msgs))
        from app.llm.modelpack import find_package
        pkg = find_package(Path(path).parent)
        if pkg is not None and QMessageBox.question(
                self, "KI-Modelle", f"Neben dem Datenpaket liegen KI-Modelle:\n{pkg}\n\nJetzt einspielen?") \
                == QMessageBox.StandardButton.Yes:
            self.import_models(str(pkg))
        self._reload_session(None)

    def _load_profile_combo(self) -> None:
        self.cb_profile.clear()
        names = list(load_profiles(self.session.settings))
        self.cb_profile.addItems(names or ["(ohne Profil)"])
        if self.session.profile.name in names:
            self.cb_profile.setCurrentText(self.session.profile.name)
        self.cb_profile.setEnabled(len(names) > 1)
        self._fill_choices()
        self.lbl_input.setText(f"  Eingang: {self.session.input_dir or '(nicht gesetzt)'}")
        if hasattr(self, "watcher"):
            self._watch_input()

    def _fill_choices(self) -> None:
        """Auswahllisten fuellen. Lieferanten-Ordner der Ablage: nur aus dem Zwischenspeicher - sind sie noch
        nicht gelesen (Netzlaufwerk), werden sie im Hintergrund gelesen und danach ergaenzt."""
        s = self.session
        suppliers = s.known_folders_cached()
        if suppliers is None:
            suppliers = sorted(s.router.registered(), key=str.casefold)
            self._load_folders_bg()
        row = self.current()
        cur = self.session.docs[row].values if 0 <= row < len(self.session.docs) else {}
        for key, items in (("Empfaenger", s.recipients()), ("Lieferant", suppliers),
                           ("Typ", s.doctype_names()), ("Leistungsart", [""] + s.category_names())):
            cb: QComboBox = self.inputs[key]
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(items)
            if cur.get(key):                         # angezeigten Wert behalten
                if cb.findText(cur[key]) < 0:
                    cb.addItem(cur[key])
                cb.setCurrentText(cur[key])
            cb.blockSignals(False)

    def _load_folders_bg(self) -> None:
        job = getattr(self, "_folders_job", None)
        if job is not None and job.isRunning() and job.session is self.session:
            return
        job = FoldersThread(self.session)
        self._folders_job = job
        self._old_threads.append(job)
        job.done.connect(self._folders_loaded)
        job.start()

    def _folders_loaded(self) -> None:
        if self.sender() is getattr(self, "_folders_job", None) and self.sender().session is self.session:
            self._fill_choices()

    @_timed_method("Profil wechseln")
    def _profile_changed(self) -> None:
        name = self.cb_profile.currentText()
        if name == self.session.profile.name:
            return
        self.begin(f"Profil wechseln: {name}")
        self.preloader.schedule([])              # Vorladen des alten Profils nicht mehr fortsetzen
        self._stop_thread()
        self.save_state()                        # Liste des bisherigen Profils bleibt gespeichert
        self.session = Session(profile=name, use_ocr=self.use_ocr, ablage=self.ablage)
        remember_last_profile(self.session.profile.name)
        self.model.s = self.session
        self.model.refresh()
        self._load_profile_combo()
        self._start = []
        self.rebuild_preview()
        self.show_doc(-1)
        self._update_title()
        self.autostart()                         # Eingang des neuen Profils gleich lesen

    # ------------------------------------------------------------ Programm bauen (ohne Python)
    def _build_menu(self, parent_menu) -> None:
        from app import buildtools as bt
        m = parent_menu.addMenu("Programm bauen (Zielrechner ohne Python)")
        m.setToolTipsVisible(True)
        ok, why = bt.can_build()
        self.build_actions = {}
        for variant, (label, tip) in bt.VARIANTS.items():
            a = m.addAction(label + "…", lambda v=variant: self.build_program(v))
            a.setToolTip(tip if ok else f"{tip}\n\n{why}")
            a.setEnabled(ok)
            self.build_actions[variant] = a
        m.addSeparator()
        self.act_build_setup = m.addAction("mit Setup (Installationsprogramm .exe)")
        self.act_build_setup.setCheckable(True)
        self.act_build_setup.setChecked(bool(self.session.settings.bau_setup))
        self.act_build_setup.setToolTip(bt.SETUP_TIP)
        self.act_build_setup.setEnabled(ok)
        self.act_build_setup.toggled.connect(self._build_setup_toggled)
        m.addSeparator()
        self.act_build_check = m.addAction("Voraussetzungen prüfen…", lambda: self.check_build_requirements())
        self.act_build_check.setToolTip("Prüft Python, Pakete, PyInstaller/Nuitka, Inno Setup, Tesseract, freien "
                                        "Platz und übersetzt setup.iss probeweise (ohne zu bauen)")
        self.act_build_check.setEnabled(ok)
        self.act_build_open = m.addAction("Ordner mit gebauten Programmen öffnen", self.open_dist)
        self.act_build_open.setToolTip(str(bt.dist_dir()))
        self.act_build_open.setEnabled(ok)
        self.build_menu = m
        self.build_proc = None
        self._build_out: list[str] = []

    def check_build_requirements(self, iscc: bool = True, show: bool = True) -> list:
        """Datei > Programm bauen > Voraussetzungen prüfen."""
        from app import build_check
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            items = build_check.check(iscc=iscc, want_setup=self.act_build_setup.isChecked())
        except Exception as e:
            items = []
            self.say(f"Prüfung nicht möglich: {type(e).__name__}: {e}")
        finally:
            QApplication.restoreOverrideCursor()
        if items:
            self.say("Voraussetzungen fürs Bauen:\n" + build_check.text(items))
        if show and items:
            from app.gui.syscheck_dialog import SysCheckDialog
            dlg = SysCheckDialog(self, items, "Programm bauen – Voraussetzungen",
                                 "Was der Bau-Rechner für «Programm bauen» braucht. ✘ = nötig, ⚠ = Hinweis:")
            self._build_check_dlg = dlg
            dlg.exec()
        return items

    def _build_setup_toggled(self, on: bool) -> None:
        st = Settings.load()
        st.bau_setup = on
        st.save()
        self.session.settings.bau_setup = on

    @_guarded("Ordner öffnen")
    def open_built_folder(self) -> None:
        """Ordner, in dem Setup/Paket tatsaechlich liegen (gewaehlter Ordner; vorher immer dist\\)."""
        folder = getattr(self, "_built_folder", None)
        if folder and Path(folder).exists():
            self._open_folder(Path(folder))
        else:
            self.open_dist()

    @_guarded("Ordner öffnen")
    def open_dist(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from app.buildtools import dist_dir
        dist_dir().mkdir(exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dist_dir())))

    def build_program(self, variant: str, ask: bool = True) -> bool:
        """packaging/bauen.py im Hintergrund starten; Ausgabe erscheint im Protokoll."""
        from PySide6.QtCore import QProcess
        from app import buildtools as bt
        if self.build_proc is not None:
            self.inform("Programm bauen", "Es wird schon ein Programm gebaut.")
            return False
        label = bt.VARIANTS[variant][0]
        setup = self.act_build_setup.isChecked()
        from app.build_check import iss_problems
        if setup and (probs := iss_problems()):            # kaputtes Setup-Skript: gleich sagen, nicht nach Minuten
            self.warn("Programm bauen", "Das Setup-Skript (packaging\\setup.iss) hat Fehler:\n\n" + "\n".join(probs)
                      + "\n\nDatei › Programm bauen › Voraussetzungen prüfen zeigt mehr.")
            return False
        if setup and not bt.find_iscc():
            r = QMessageBox.question(
                self, "Programm bauen", "Inno Setup ist nicht installiert – ohne Setup.exe bauen?\n\n"
                "(Installieren: winget install JRSoftware.InnoSetup, danach die App neu starten.)")
            if r != QMessageBox.StandardButton.Yes:
                return False
            setup = False
        if ask and QMessageBox.question(
                self, "Programm bauen",
                f"{label}{' mit Setup' if setup else ''} bauen?\n\n{bt.VARIANTS[variant][1]}\n\n"
                "Die App bleibt währenddessen bedienbar. Fortschritt im Protokoll unten.") \
                != QMessageBox.StandardButton.Yes:
            return False
        with_data = QMessageBox.question(
            self, "Programm bauen", "Benutzerdaten mitnehmen?\n(Profile, Empfänger, Gelerntes, Vorlagen, Lieferanten, "
            "Kategorien, Typen, Protokolle, KI-Bewertungen – keine PDFs)") == QMessageBox.StandardButton.Yes
        self._models_internet, self._models_bytes = False, 0
        models = self.choose_models(with_mode=True)     # KI-Modelle: als Datei oder aus dem Internet
        if models is None:
            return False
        target = self._ask_build_target()
        if target is None:
            return False
        if target and models and not self._fat32_ok(target, self._models_bytes + 500_000_000):
            return False
        self._build_target = target or ""
        internet = bool(getattr(self, "_models_internet", False))
        cmd = bt.build_command(variant, setup, target or None, with_data, models, internet)
        if models:
            self.say(f"KI-Modelle: {', '.join(models)} – " + ("auf dem neuen Rechner aus dem Internet laden"
                                                               if internet else "werden mitgenommen"))
        self._build_out = []
        proc = QProcess(self)
        proc.setWorkingDirectory(str(bt.script().parent.parent))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._build_output)
        proc.finished.connect(lambda code, _status, v=variant: self._build_finished(v, code))
        self.build_proc = proc
        for a in self.build_actions.values():
            a.setEnabled(False)
        self.say(f"Programm wird gebaut: {label}{' + Setup' if setup else ''} …")
        self._build_progress_start(label)
        proc.start(cmd[0], cmd[1:])
        return True

    # ------------------------------------------------------------ Rueckmeldung beim Bauen
    def _build_progress_start(self, label: str) -> None:
        """Statuszeile: Schritt, Balken (Prozent oder 'arbeitet'), Laufzeit - jede Sekunde neu."""
        import time as _t
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QProgressBar
        if getattr(self, "lbl_build", None) is None:
            self.lbl_build = QLabel()
            self.bar_build = QProgressBar()
            self.bar_build.setMaximumWidth(220)
            self.bar_build.setTextVisible(True)
            self.statusBar().addPermanentWidget(self.lbl_build)
            self.statusBar().addPermanentWidget(self.bar_build)
            self._build_timer = QTimer(self)
            self._build_timer.setInterval(1000)
            self._build_timer.timeout.connect(self._build_tick)
        self._build_t0 = _t.monotonic()
        self._build_last_output = _t.monotonic()
        self._build_step = f"Bauen: {label}"
        self._build_detail = ""
        self.bar_build.setRange(0, 0)                    # 'arbeitet' (laufender Balken)
        self.lbl_build.show()
        self.bar_build.show()
        self._build_timer.start()
        self._build_tick()

    def _build_tick(self) -> None:
        import time as _t
        sec = int(_t.monotonic() - getattr(self, "_build_t0", _t.monotonic()))
        quiet = int(_t.monotonic() - getattr(self, "_build_last_output", _t.monotonic()))
        text = f"{self._build_step}  –  läuft seit {sec // 60}:{sec % 60:02d}"
        if self._build_detail:
            text += f"  –  {self._build_detail}"
        if quiet >= 30:
            text += f"  (arbeitet, letzte Meldung vor {quiet} s)"
        self.lbl_build.setText(text)

    def _build_parse(self, line: str) -> None:
        import re
        import time as _t
        self._build_last_output = _t.monotonic()
        m = re.match(r"SCHRITT (\d+)/(\d+): (.*)", line)
        if m:
            self._build_step = f"Schritt {m.group(1)}/{m.group(2)}: {m.group(3)[:70]}"
            self._build_detail = ""
            self.bar_build.setRange(0, 0)
            self._build_tick()
            return
        m = re.match(r"FORTSCHRITT: (.*) (\d+) % \((.*)\)", line)
        if m:
            self.bar_build.setRange(0, 100)
            self.bar_build.setValue(int(m.group(2)))
            self._build_detail = f"{m.group(1)}: {m.group(3)}"
            self._build_tick()
            return
        if not line.startswith("... laeuft noch"):
            self._build_detail = line.strip()[:60]
        self._build_tick()

    def _build_progress_stop(self) -> None:
        if getattr(self, "lbl_build", None) is not None:
            self._build_timer.stop()
            self.lbl_build.hide()
            self.bar_build.hide()

    def _ask_build_target(self) -> str | None:
        """Ordner fuer Installationspaket und Setup (zuletzt gewaehlter vorgeschlagen). None = abgebrochen."""
        from app.buildtools import dist_dir
        start = self._last_folder("installation") or str(dist_dir())
        d = QFileDialog.getExistingDirectory(self, "Wohin sollen Installationspaket und Setup gespeichert werden?",
                                             start)
        if not d:
            return None
        self._remember_folder("installation", Path(d))
        return d

    def _build_output(self) -> None:
        if not self.build_proc:
            return
        text = bytes(self.build_proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in text.splitlines():
            if line.strip():
                self._build_out.append(line)
                if line.startswith("FORTSCHRITT: "):        # Prozent nur in der Statuszeile (nicht 100 Zeilen)
                    if line.rstrip().endswith(")") and " 100 % " in line:
                        self.log.appendPlainText("  " + line)
                else:
                    self.log.appendPlainText("  " + line)
                if getattr(self, "lbl_build", None) is not None:
                    self._build_parse(line)

    def _build_finished(self, variant: str, code: int) -> None:
        from app import buildtools as bt
        self._build_output()
        self.build_proc = None
        ok, _ = bt.can_build()
        for a in self.build_actions.values():
            a.setEnabled(ok)
        self._build_progress_stop()
        res = bt.parse_result("\n".join(self._build_out))
        if code == 0 and res:
            text = "\n".join(f"{k}: {v}" for k, v in res.items())
            ki = [ln for ln in self._build_out if ln.startswith(("KI-Modelle", "WARNUNG"))]
            if ki:
                text += "\n\n" + "\n".join(ki)
            self.say("Programm gebaut.\n" + text)
            box = QMessageBox(QMessageBox.Icon.Information, "Programm bauen",
                              f"Fertig ({bt.VARIANTS[variant][0]}):\n\n{text}", parent=self)
            open_btn = box.addButton("Ordner öffnen", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Close)
            box.setModal(False)
            made = res.get("Setup") or res.get("Paket")
            self._built_folder = Path(made).parent if made else None
            open_btn.clicked.connect(self.open_built_folder)
            box.show()
            self._build_box = box
        else:
            out = self._build_out
            idx = [i for i, ln in enumerate(out) if ln.startswith("FEHLER:")]
            tail = "\n".join(out[idx[-1]:][:16] if idx else out[-8:])   # Meldung des Werkzeugs, nicht der Traceback
            self.say(f"Bauen fehlgeschlagen (Code {code}).")
            self.warn("Programm bauen", f"Bauen fehlgeschlagen (Code {code}).\n\n{tail}")

    # ------------------------------------------------------------ Systempruefung (neuer Rechner)
    def system_check(self, only_if_missing: bool = False) -> list:
        """Zeigt, was fehlt (Tesseract, Ollama, Modelle, Ordner), mit Knöpfen zum Installieren.
        only_if_missing: nur zeigen, wenn Wichtiges fehlt (beim ersten Start einer neuen Version)."""
        from app import system_check as sc
        try:
            items = sc.check(self.session.settings, self.session.profile)
        except Exception as e:                           # Pruefung darf nie die App stoppen
            self.say(f"Systemprüfung nicht möglich: {type(e).__name__}: {e}")
            return []
        self.say("Systemprüfung:\n" + sc.text(items))
        if only_if_missing and all(i.ok or i.warn_only for i in items):
            return items
        from app.gui.syscheck_dialog import SysCheckDialog
        dlg = SysCheckDialog(self, items)
        self._syscheck_dlg = dlg
        dlg.exec()
        if dlg.changed:                                  # nach einer Installation: Einstellungen neu (Tesseract-Pfad)
            from app.settings import find_tesseract
            if not self.session.settings.tesseract_cmd or not Path(self.session.settings.tesseract_cmd).exists():
                self.session.settings.tesseract_cmd = find_tesseract()
        return items

    def _first_start_check(self) -> None:
        """Einmal je Version (z. B. auf dem neuen Rechner): Systemprüfung, wenn etwas Wichtiges fehlt."""
        st = Settings.load()
        if getattr(st, "systempruefung_version", "") == VERSION:
            return
        st.systempruefung_version = VERSION
        st.save()
        self.system_check(only_if_missing=True)

    def about_text(self) -> str:
        from app.settings import data_dir, is_frozen, program_dir
        kind = "fertiges Programm (ohne Python)" if is_frozen() else f"Python {sys.version.split()[0]}"
        return (f"Rechnungs-Sortierer\nVersion {__version__}\n\n"
                f"Ausführung: {kind}\nProgramm: {program_dir()}\nDaten: {data_dir()}\n"
                f"Texterkennung: {self.session.settings.tesseract_cmd or 'nicht gefunden'}")

    @_guarded("Handbuch")
    def show_handbook(self, modal: bool = False):
        """Hilfe > Handbuch (F1): bleibt neben der App offen."""
        from app.gui.handbook import HandbookDialog
        dlg = getattr(self, "_handbook", None)
        if dlg is None:
            dlg = HandbookDialog(self)
            remember_geometry(dlg, "handbuch")
            self._handbook = dlg
        if modal:
            dlg.exec()
        else:
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        return dlg

    def about(self) -> None:
        QMessageBox.about(self, "Über Rechnungs-Sortierer", self.about_text())

    # ------------------------------------------------------------ Meldungen
    def say(self, text: str) -> None:
        """Meldung ins Logfenster (mit Uhrzeit) und in die Statuszeile - sofort sichtbar, auch wenn danach
        eine laengere Arbeit folgt (das Fenster wird gleich neu gezeichnet)."""
        import time as _time
        if not text:
            return
        debuglog.log("MELDUNG " + text.replace("\n", " | "))
        lines = text.splitlines()
        stamp = _time.strftime("%H:%M:%S")
        self.log.appendPlainText(f"{stamp}  {lines[0]}" + "".join(f"\n          {ln}" for ln in lines[1:]))
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.statusBar().showMessage(lines[0], 8000)
        self.log.repaint()
        self.statusBar().repaint()

    def begin(self, text: str) -> None:
        """Start einer Aktion melden (vor der Arbeit)."""
        self.say(f"▶ {text} …")

    def warn(self, title: str, text: str, *args):
        """Warnung als Fenster und im Log."""
        self.say(f"⚠ {title}: {text.splitlines()[0] if text else ''}")
        return QMessageBox.warning(self, title, text, *args)

    def inform(self, title: str, text: str, *args):
        self.say(f"ℹ {title}: {text.splitlines()[0] if text else ''}")
        return QMessageBox.information(self, title, text, *args)

    def _update_title(self) -> None:
        docs = self.session.docs
        n_chk = sum(1 for d in docs if d.checked and not d.filed)
        n_filed = sum(1 for d in docs if d.filed)
        prof = self.session.profile.name or "ohne Profil"
        self.setWindowTitle(f"Rechnungs-Sortierer {VERSION} – {prof} – {len(docs)} Dokumente, "
                            f"{n_chk} abgehakt, {n_filed} abgelegt")
        self.act_file.setText(f"Abgehakte ablegen ({n_chk})")
        self._update_undo()

    # ------------------------------------------------------------ Erkennen
    @_guarded("Ordner wählen")
    def choose_folder(self) -> None:
        start = str(self.session.input_dir or "")
        d = QFileDialog.getExistingDirectory(self, "Eingangsordner wählen", start)
        if d:
            self.set_input(Path(d))

    _UNSET = object()

    def set_input(self, d: Path, previous=_UNSET) -> None:
        """Neuer Eingangsordner: sofort lesen (bei offenen Korrekturen wird vorher gefragt)."""
        old = self.session.input_dir if previous is MainWindow._UNSET else previous
        self.session.input_dir = d
        self.lbl_input.setText(f"  Eingang: {d}")
        self._watch_input()
        if old is not None and Path(old) == Path(d) and self.session.docs:
            return
        self._stop_thread()                               # laufendes Erkennen des alten Eingangs beenden
        self.say(f"Eingangsordner: {d}")
        if not self.run():
            self.session.input_dir = old                  # abgelehnt: alter Eingang bleibt
            self.lbl_input.setText(f"  Eingang: {old or '(nicht gesetzt)'}")
            self._watch_input()

    def _ask_run_scope(self, label: str, unfiled: int) -> str | None:
        """'aktuell' | 'alle' | None (abbrechen)."""
        box = QMessageBox(self)
        box.setWindowTitle("Erkennen")
        box.setText("Was soll neu erkannt werden?")
        box.setInformativeText(f"Nur das aktuelle Dokument «{label}» (eigene Korrekturen daran gehen verloren, "
                               f"Strg+Z holt sie zurück)\n\noder alle: den Eingang neu einlesen – {unfiled} nicht "
                               "abgelegte Dokumente und alle Korrekturen gehen verloren.")
        b_cur = box.addButton("Nur aktuelles Dokument", QMessageBox.ButtonRole.AcceptRole)
        b_all = box.addButton("Alle", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_cur)
        box.exec()
        return {b_cur: "aktuell", b_all: "alle"}.get(box.clickedButton())

    def run_menu(self) -> bool:
        """Knopf/Menue 'Erkennen': nur das aktuelle Dokument oder alle (Eingang neu lesen)?"""
        self._commit_pending()
        if self.thread and self.thread.isRunning():
            return self.run()                            # 'Abbrechen'
        row = self.current()
        unfiled = [d for d in self.session.docs if not d.filed]
        if row < 0 or not unfiled or self.session.docs[row].filed:
            return self.run()
        scope = self._ask_run_scope(self.session.docs[row].label, len(unfiled))
        if scope == "aktuell":
            self.reanalyze()
            self._update_undo()
            return True
        if scope == "alle":
            return self.run(ask=False)
        return False

    @_timed_method("Erkennen starten")
    def run(self, wait: bool = False, ask: bool = True) -> bool:
        """Eingang (neu) lesen. Liefert False, wenn abgebrochen."""
        if self.thread and self.thread.isRunning():
            self.cancel_run()
            return False
        self._auto_skip, self._skip_next_listing = set(), False   # ausdruecklich gestartet: nichts mehr auslassen
        if not self.session.input_dir:
            self.choose_folder()                         # liest den gewaehlten Ordner selbst
            return bool(self.session.input_dir)
        unfiled = [d for d in self.session.docs if not d.filed]
        if unfiled and not wait and ask and QMessageBox.question(
                self, "Neu erkennen", f"{len(unfiled)} nicht abgelegte Dokumente und Korrekturen gehen verloren. "
                                      "Weiter?") != QMessageBox.StandardButton.Yes:
            return False
        s = self.session
        s.docs.clear()
        s.pages.clear()
        s.errors.clear()
        s._restored_files.clear()
        self.model.refresh()
        self.rebuild_preview()
        self.lbl_input.setText(f"  Eingang: {s.input_dir}")
        self.begin(f"Eingang lesen: {s.input_dir}")
        self.progress.setRange(0, 0)                   # bis die Seiten gezaehlt sind: laufender Balken
        self.progress.setValue(0)
        self.progress.show()
        self.lbl_progress.setText("Eingang wird gelesen …")
        self.lbl_progress.show()
        self.act_run.setText("Abbrechen")
        self._stop_ki_bg()
        s.ki.defer = bool(getattr(s.settings, "ki_hintergrund", True))   # KI erst nach dem Erkennen
        self.thread = AnalyzeThread(s, None, Path(s.input_dir))   # Einlesen im Hintergrund
        self.thread.collected.connect(self._collected)
        self.thread.phase.connect(self._phase)
        self.thread.fileDone.connect(self._file_done)
        self.thread.pageProgress.connect(self._page_progress)
        self.thread.status.connect(self._thread_status)
        self.thread.fileFailed.connect(self._file_failed)
        self.thread.finished.connect(self._run_finished)
        self.thread.start()
        if wait:                       # fuer Tests: synchron
            self.thread.wait()
            QApplication.processEvents()
        return True

    @_timed_method("Liste speichern")
    def save_state(self) -> None:
        """Erkannte Liste des Profils speichern (beim Schliessen, Profilwechsel, nach dem Erkennen/Ablegen)."""
        if self.thread and self.thread.isRunning():
            return                                   # halbfertige Liste nicht speichern
        try:
            self.session.save_state()
        except Exception as e:                       # Speichern darf nie das Schliessen verhindern
            self.say(f"Liste konnte nicht gespeichert werden: {e}")

    def restore(self) -> bool:
        """Gespeicherte Liste des Profils laden; nur neue/geaenderte Dateien werden danach erkannt."""
        pending = self.session.restore_state()
        if pending is None:
            return False
        self._show_restored(pending)
        return True

    @_timed_method("Gespeicherte Liste anzeigen")
    def _show_restored(self, pending: list) -> None:
        if getattr(self.session.settings, "abgelegte_ausblenden", True):
            n = self.session.drop_filed()             # gespeicherte Liste mit abgelegten (aeltere Versionen)
            if n:
                self.say(f"{n} abgelegte(s) Dokument(e) aus der gespeicherten Liste genommen.")
        self.model.refresh()
        self._start = []
        self.rebuild_preview()
        if self.session.docs:
            self.table.selectRow(0)
            self.show_doc(0)
        else:
            self.show_doc(-1)
        self._update_title()
        self._watch_input()
        self.say(f"Gespeicherte Liste geladen: {len(self.session.docs)} Dokumente (ohne neues Einlesen)."
                 + (f" {len(pending)} neue/geänderte Datei(en) werden erkannt." if pending else ""))
        if pending:
            self.analyze_new(pending)

    @_timed_method("Start/Profilwechsel")
    def autostart(self, wait: bool = False) -> None:
        """Beim Start/Profilwechsel: gespeicherte Liste laden, sonst den Eingang erkennen.

        Alles, was den Eingang oder die Ablage beruehrt, laeuft im Hintergrund - ein langsames Netzlaufwerk
        darf das Fenster nicht einfrieren. wait=True (Tests): auf das Ergebnis warten."""
        d = self.session.input_dir
        if not d:
            self.say("Kein Eingangsordner eingestellt - 'Ordner wählen…' und dann 'Erkennen', oder dauerhaft: "
                     'python -m app.cli --profil NAME --einstellen eingang="C:\\..."')
            return
        self.begin(f"Eingang prüfen: {d}")
        self.lbl_progress.setText("Eingang wird geprüft …")
        self.lbl_progress.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        job = StartupThread(self.session, Path(d))
        self._startup = job
        self._old_threads.append(job)                 # bleibt erhalten, bis es fertig ist (Schliessen wartet)
        job.done.connect(self._startup_done)
        job.start()
        if wait:
            job.wait()
            QApplication.processEvents()

    @_timed_method("Start: Ergebnis übernehmen")
    def _startup_done(self, kind: str, pending: object) -> None:
        job = self.sender()
        if job is not getattr(self, "_startup", None) or job.session is not self.session:
            return                                   # Profil inzwischen gewechselt
        self._startup = None
        self.progress.hide()
        self.lbl_progress.hide()
        d = self.session.input_dir
        self._fill_choices()                         # Lieferanten-Ordner sind jetzt gelesen
        if kind == "fehlt":
            self.say(f"⚠ Eingang nicht erreichbar: {d} (Netzlaufwerk verbunden? Ordner umbenannt?)")
        elif kind == "fehler":
            self.say(f"⚠ Gespeicherte Liste konnte nicht geladen werden ({getattr(job, 'error', '')}) – "
                     "'Erkennen' liest den Eingang neu.")
        elif kind == "liste":
            self._show_restored(list(pending or []))
        else:
            self.run()

    def _page_progress(self, page: int, pages: int, k: int, n: int, done: int, total: int, name: str) -> None:
        if self.sender() is not self.thread:
            return
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.lbl_progress.setText(f"Seite {page} von {pages} aus Datei {k} von {n}")
        self.lbl_progress.setToolTip(name)

    # ------------------------------------------------------------ neue Dateien im Eingang
    def _watch_input(self) -> None:
        """Eingang beobachten. Netzlaufwerk: kein Datei-Waechter (blockiert das Fenster, unzuverlaessig),
        stattdessen alle 60 s im Hintergrund nach neuen Dateien sehen."""
        d = self.session.input_dir
        old = self.watcher.directories()
        if old:
            self.watcher.removePaths(old)
        if not hasattr(self, "_net_poll"):
            from PySide6.QtCore import QTimer
            self._net_poll = QTimer(self)
            self._net_poll.timeout.connect(lambda: self.check_new())
        self._net_poll.stop()
        self.poll.start(20000)
        if not d:
            return
        if self.session.local._is_remote(Path(d)):
            self.poll.stop()                         # Netzlaufwerk: nur der langsamere Takt (nicht 20 s UND 60 s)
            self._net_poll.start(60_000)
        elif d.is_dir():
            self.watcher.addPath(str(d))

    def _adapt_poll(self, seconds: float) -> None:
        """Netzlaufwerk: dauert das Lesen des Eingangs lange, seltener nachsehen (mindestens 60 s, sonst das
        Fuenffache der letzten Dauer, hoechstens 10 Minuten)."""
        t = getattr(self, "_net_poll", None)
        if t is None or not t.isActive():
            return
        ms = int(min(600, max(60.0, seconds * 5)) * 1000)
        if abs(t.interval() - ms) > 1000:
            t.setInterval(ms)

    def _check_soon(self) -> None:
        self._recheck.start(2500)                   # Datei wird evtl. noch geschrieben

    def _auto_toggled(self, on: bool) -> None:
        st = Settings.load()
        st.neue_automatisch = on
        st.save()
        self.session.settings.neue_automatisch = on
        if on:
            self.check_new()

    def new_files(self) -> tuple[list[Path], bool]:
        """(fertig geschriebene neue PDFs, ob noch welche geschrieben werden)."""
        import time
        d = self.session.input_dir
        if not d or not d.is_dir():
            return [], False
        known = self.session.known_files()
        if self.thread and self.thread.isRunning():
            known |= set(self.thread.pdfs)
        try:
            cands = [p for p in self.session.collect(d) if p not in known]
        except OSError:
            return [], False
        ready, busy = [], False
        for p in cands:
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size > 0 and time.time() - st.st_mtime > 2:
                ready.append(p)
            else:
                busy = True                          # Scanner schreibt noch
        return ready, busy

    @_timed_method("Neue Dateien prüfen")
    def check_new(self, force: bool = False, wait: bool = False) -> None:
        """Neue Dateien im Eingang suchen - im Hintergrund; Ergebnis in _new_files_found. wait: Tests."""
        if self.thread and self.thread.isRunning():
            if force:
                self.say("Erkennen läuft noch - neue Dateien werden danach dazugenommen.")
            return
        startup = getattr(self, "_startup", None)
        if startup is not None and startup.isRunning():
            return                   # Start/Profilwechsel liest den Eingang gerade selbst (nicht doppelt lesen)
        running = getattr(self, "_newfiles", None)
        if running is not None and running.isRunning() and running.session is self.session:
            if not wait:
                # danach noch einmal suchen - auf dem Netzlaufwerk nur auf ausdruecklichen Wunsch (sonst liest der
                # Takt den langsamen Ordner sofort ein zweites Mal)
                d0 = self.session.input_dir
                if force or not (d0 and self.session.local._is_remote(Path(d0))):
                    self._newfiles_again = True
                return
            running.wait()
            QApplication.processEvents()
        self._newfiles_again = False
        d = self.session.input_dir
        if not d:
            return
        known = set(self.session.known_files())
        if self.thread and self.thread.isRunning() and self.thread.pdfs:
            known |= set(self.thread.pdfs)
        job = NewFilesThread(self.session, Path(d), known, getattr(self, "_new_stamps", {}), force)
        self._newfiles = job
        self._old_threads.append(job)
        job.done.connect(self._new_files_found)
        job.start()
        if wait:
            job.wait()
            QApplication.processEvents()

    def _new_files_found(self, files: list, busy: bool, listing: object = None) -> None:
        job = self.sender()
        if job is None or job.session is not self.session:
            return                                       # anderes Profil
        self._new_stamps = getattr(job, "stamps", {})       # fuer 'fertig geschrieben?' bei der naechsten Suche
        if listing is not None:
            gone = self.session.note_listing(listing)   # abgelegte Originale, die nicht mehr im Eingang liegen
            if gone:
                debuglog.log("Abgelegte Dateien vergessen", dateien=[p.name for p in gone])
        self._adapt_poll(getattr(job, "seconds", 0.0))
        known = set(self.session.known_files())          # inzwischen schon erkannt/eingereiht?
        if self.thread and self.thread.isRunning() and self.thread.pdfs:
            known |= set(self.thread.pdfs)               # nur der laufende Durchgang (nicht fehlgeschlagene)
        files = [f for f in files if f not in known]
        force = getattr(job, "force", False)
        debuglog.log("Neue Dateien gefunden", dateien=[p.name for p in files], schreibt_noch=busy,
                     nochmals=self._newfiles_again, erkennen_laeuft=bool(self.thread and self.thread.isRunning()))
        if getattr(self, "_newfiles_again", False):        # waehrend der Suche verlangt: nochmals suchen
            self._newfiles_again = False
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self.check_new(force=force))
            return
        if self.thread and self.thread.isRunning():
            return
        self.act_new.setText(f"Neue Dateien erkennen ({len(files)})" if files else "Neue Dateien erkennen")
        if busy:
            self._check_soon()
        skip = getattr(self, "_auto_skip", set())
        if force:
            skip = self._auto_skip = set()                # ausdruecklich verlangt: alle
            self._skip_next_listing = False
        elif getattr(self, "_skip_next_listing", False):  # erste Suche nach Esc: was jetzt liegt, auslassen
            self._skip_next_listing = False
            skip = self._auto_skip = set(skip) | set(files)
            if files:
                debuglog.log("Nach Abbruch nicht automatisch erkennen", dateien=[p.name for p in files])
        auto = [f for f in files if f not in skip]
        if auto and (force or self.chk_auto.isChecked()):
            self.analyze_new(auto)
        elif force and not files:
            self.say("Keine neuen Dateien im Eingang." + (" (eine wird noch geschrieben)" if busy else ""))

    def analyze_new(self, pdfs: list[Path], wait: bool = False) -> None:
        """Nur die neuen Dateien erkennen und in die Liste einreihen (Liste und Korrekturen bleiben)."""
        s = self.session
        self.say(f"{len(pdfs)} neue Datei(en) im Eingang: " + ", ".join(p.name for p in pdfs[:5])
                 + (" …" if len(pdfs) > 5 else ""))
        self._append_mode = True
        self.progress.setRange(0, 0)
        self.progress.show()
        self.lbl_progress.setText("Neue Dateien …")
        self.lbl_progress.show()
        self.act_run.setText("Abbrechen")
        s.ki.defer = bool(getattr(s.settings, "ki_hintergrund", True))
        self.thread = AnalyzeThread(s, pdfs)
        self.thread.phase.connect(self._phase)
        self.thread.fileDone.connect(self._file_done)
        self.thread.pageProgress.connect(self._page_progress)
        self.thread.status.connect(self._thread_status)
        self.thread.fileFailed.connect(self._file_failed)
        self.thread.finished.connect(self._run_finished)
        self.thread.start()
        if wait:
            self.thread.wait()
            QApplication.processEvents()

    def _collected(self, pdfs: list, note: str) -> None:
        if self.sender() is not self.thread:
            return
        if not pdfs:
            self.say(note or f"Keine verarbeitbaren Dateien in {self.session.input_dir}")
            return
        if note:
            self.say(note)
        self.lbl_progress.setText("Seiten werden gezählt …")
        self.say(f"Erkenne {len(pdfs)} Datei(en) aus {self.session.input_dir} (Reihenfolge nach Dateinamen)…")

    def _phase(self, text: str) -> None:
        if self.sender() is self.thread:
            self.lbl_progress.setText(text)

    @_timed_method("Datei fertig (Liste ergänzen)")
    def _file_done(self, docs: list, k: int, n: int, name: str) -> None:
        if self.sender() is not self.thread or self.thread.session is not self.session:
            return                                  # Lauf eines frueheren Profils: verwerfen
        self.say(f"  {k}/{n} {name}: {len(docs)} Dokument(e)")
        from app import formats
        if formats.last_office_problem:
            self.say("⚠ " + formats.last_office_problem)
            formats.last_office_problem = ""
        first = len(self.session.docs) == 0
        if self._append_mode and self.session.docs:
            row = self.current()
            cur = self.session.docs[row].uid if row >= 0 else None
            pos = self.session.insert_sorted(docs)
            self.model.refresh()
            self._start = []
            self.rebuild_preview()
            keep = next((i for i, d in enumerate(self.session.docs) if d.uid == cur), pos)
            self._syncing = cur is not None
            self.table.selectRow(keep)
            self._syncing = False
            self._update_title()
            return
        self.model.append(docs)
        self.rebuild_preview()
        if first and self.session.docs:
            self.table.selectRow(0)
        self._update_title()

    def _thread_status(self, text: str) -> None:
        self.lbl_progress.setText(text)
        self.say(text)                                   # z. B. 'wird vom Netzlaufwerk geholt'

    def _file_failed(self, name: str, err: str) -> None:
        self.say(f"FEHLER {name}: {err}")
        from app.deps import package_from_message
        pkg = package_from_message(err)
        if pkg:
            self._missing_pkgs.add(pkg)

    def attach_hangwatch(self, watch) -> None:
        """Herzschlag fuer den Haenger-Waechter; nach einem Haenger Meldung im Logfenster."""
        self._hangwatch = watch
        watch.attach_timer(self)
        watch.timer.timeout.connect(self._report_hang)

    def _report_hang(self) -> None:
        w = getattr(self, "_hangwatch", None)
        msg = w.take_report() if w else ""
        if msg:
            self.say(msg)

    def toggle_debug(self) -> None:
        on = self.act_debug.isChecked()
        self._save_setting(debug_protokoll=on)
        debuglog.enable(on)
        self.say(f"Debug-Protokoll {'ein' if on else 'aus'}: {debuglog.path()}")

    @_guarded("Debug-Protokoll")
    def open_debug_log(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        p = debuglog.path()
        if not p.exists():
            self.say("Noch kein Debug-Protokoll – zuerst 'Debug-Protokoll aufzeichnen' einschalten.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def check_packages(self, startup: bool = True) -> list[str]:
        """Fehlende Python-Pakete (z. B. nach einem Update) anbieten zu installieren. Liefert installierte."""
        from app import deps
        if startup and not deps.needs_check():
            return []
        miss = deps.missing()
        if not miss:
            deps.mark_checked()
            return []
        return self.install_packages(miss)

    def install_packages(self, names: list[str], ask: bool = True) -> list[str]:
        from app import deps
        if ask and QMessageBox.question(
                self, "Pakete installieren",
                "Für einige Dateitypen fehlen Python-Pakete:\n  " + ", ".join(names)
                + "\n\nJetzt installieren? (braucht Internet, dauert etwa eine Minute)") \
                != QMessageBox.StandardButton.Yes:
            return []
        self.say("Installiere " + ", ".join(names) + " …")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, out = deps.install(names)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            self.say(out)
            self.warn("Pakete installieren", "Installation fehlgeschlagen:\n\n" + out[-1500:]
                                + "\n\nVon Hand: .venv\\Scripts\\python -m pip install -r requirements.txt")
            return []
        deps.mark_checked()
        self.say("Installiert: " + ", ".join(names))
        return names

    @_timed_method("Erkennen fertig")
    def _run_finished(self) -> None:
        if self.sender() is not None and self.sender() is not self.thread:
            return
        cancelled = bool(self.thread and getattr(self.thread, "user_cancelled", False))
        if cancelled:                                # Esc/Abbrechen: die noch liegenden Dateien nicht gleich
            self._skip_next_listing = True           # wieder automatisch erkennen
        self._append_mode = False
        self._watch_input()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(500, self.check_new)       # waehrenddessen dazugekommene Dateien
        self.progress.hide()
        self.lbl_progress.hide()
        self.act_run.setText("Erkennen")
        self.save_state()
        if self._missing_pkgs:                       # z. B. .msg ohne extract-msg: nachinstallieren anbieten
            pkgs, self._missing_pkgs = sorted(self._missing_pkgs), set()
            if self.install_packages(pkgs):
                QTimer.singleShot(300, lambda: self.check_new(force=True))   # betroffene Dateien jetzt lesen
        n = len(self.session.docs)
        unsure = sum(1 for d in self.session.docs if d.unsure())
        if cancelled:
            self.say(f"Abgebrochen: {n} Dokumente in der Liste, davon {unsure} mit gelb markierten Feldern. "
                     "Die übrigen Dateien bleiben im Eingang und werden nicht automatisch erkannt – "
                     "«Neue Dateien erkennen» nimmt sie dazu (die Liste bleibt).")
            return
        self.say(f"Fertig: {n} Dokumente, davon {unsure} mit gelb markierten Feldern zum Prüfen.")
        if self.session.ki.calls:
            self.say(f"KI-Anfragen: {self.session.ki.calls}")
        if self.session.ki.error:
            self.say(f"⚠ KI abgeschaltet: {self.session.ki.error}")
        self._start_ki_bg()
        if self.session.ki_learned:
            msgs, self.session.ki_learned = self.session.ki_learned, []
            self.say(f"{len(msgs)} Logo(s) aus KI-Übereinstimmung gelernt: " + "; ".join(msgs[:3])
                     + (" …" if len(msgs) > 3 else ""))

    # ------------------------------------------------------------ KI im Hintergrund
    def _start_ki_bg(self, wait: bool = False) -> KiBackfill | None:
        """Vorgemerkte Dokumente jetzt von der KI ergaenzen lassen (Liste bleibt bedienbar)."""
        s = self.session
        if self.thread and self.thread.isRunning():
            return None                              # nach dem laufenden Erkennen
        uids = s.ki_pending() if s.ki.active else []
        if not uids:
            return None
        self._stop_ki_bg()
        job = KiBackfill(s, uids)
        job.rowReady.connect(self._ki_bg_row)
        job.progress.connect(self._ki_bg_progress)
        job.finishedAll.connect(self._ki_bg_done)
        self._ki_bg = job
        self._ki_bg_changed = 0
        from app.llm import tuning
        slow = " – ohne Grafikkarte etwa 1 Min. pro Dokument" if tuning.cpu_only(s.settings) else ""
        self.say(f"KI ergänzt {len(uids)} unsichere(s) Dokument(e) im Hintergrund{slow}. Die Liste ist bedienbar; "
                 "bereits geänderte oder abgehakte Dokumente bleiben, wie sie sind.")
        self.lbl_ki_bg.setText(f"KI: 0 von {len(uids)} …")
        self.lbl_ki_bg.show()
        job.start()
        if wait:                                     # Tests
            job.wait()
            QApplication.processEvents()
        return job

    def _stop_ki_bg(self) -> None:
        job = getattr(self, "_ki_bg", None)
        if job is not None:
            job.cancel()                             # laufende Anfrage wird getrennt, Ollama hoert auf
        self._ki_bg = None
        if hasattr(self, "lbl_ki_bg"):
            self.lbl_ki_bg.hide()

    def _ki_bg_progress(self, session, k: int, n: int) -> None:
        if session is self.session and self.sender() is getattr(self, "_ki_bg", None):
            self.lbl_ki_bg.setText(f"KI: {k} von {n} …")
            self.lbl_ki_bg.setToolTip("KI im Hintergrund: unsichere Dokumente werden ergänzt "
                                      "(KI › KI im Hintergrund)")

    def _ki_bg_row(self, session, uid: int, row: dict) -> None:
        if session is not self.session or self.sender() is not getattr(self, "_ki_bg", None):
            return
        if self._dirty and self._dirty[1] == uid:    # wird gerade bearbeitet: nicht ueberschreiben
            return
        i = session.apply_ki_row(uid, row)
        if i < 0:
            return
        self._ki_bg_changed += 1
        self.model._groups = None
        self.model.layoutChanged.emit()
        if self.current() == i:
            self.show_doc(i)

    def _ki_bg_done(self, session, asked: int) -> None:
        if session is not self.session or self.sender() is not getattr(self, "_ki_bg", None):
            return
        self._ki_bg = None
        self.lbl_ki_bg.hide()
        n = getattr(self, "_ki_bg_changed", 0)
        if asked or n:
            self.say(f"KI im Hintergrund fertig: {n} Dokument(e) ergänzt.")
        if session.ki.error:
            self.say(f"⚠ KI abgeschaltet: {session.ki.error}")
        if session.ki_learned:
            msgs, session.ki_learned = session.ki_learned, []
            self.say(f"{len(msgs)} Logo(s) aus KI-Übereinstimmung gelernt: " + "; ".join(msgs[:3])
                     + (" …" if len(msgs) > 3 else ""))
        self.save_state()

    # ------------------------------------------------------------ Dokument anzeigen
    def current(self) -> int:
        idx = self.table.currentIndex()
        return idx.row() if idx.isValid() else -1

    @_timed_method("Dokument anzeigen")
    def show_doc(self, row: int) -> None:
        if self._dirty:
            uid = self._dirty[1]
            if not (0 <= row < len(self.session.docs) and self.session.docs[row].uid == uid):
                self._commit_pending()                   # Eingabe gehoert zum vorherigen Dokument
        self.page_index = 0
        if row < 0 or row >= len(self.session.docs):
            if not self.session.docs:
                self.rebuild_preview()
            for w in self.inputs.values():
                w.setEnabled(False)
            self.lbl_target.setText("")
            self.lbl_info.setText("")
            self.positions.load(None, 1, "")
            return
        d = self.session.docs[row]
        self._fill_services(d.values.get("Leistungsart", ""))
        for key, w in self.inputs.items():
            val = d.values.get(key, "")
            if isinstance(w, QComboBox):
                if w.findText(val) < 0 and val:
                    w.addItem(val)
                w.setCurrentText(val)
            else:
                w.setText(val)
            w.setEnabled(not d.filed)
            self.pick_buttons[key].setEnabled(not d.filed)
            self.clear_buttons[key].setEnabled(not d.filed and bool(val))
            unsure = key in d.unsure()
            w.setStyleSheet("background: #fff4c2; color: #000" if unsure else "")
        self.chk_tax.blockSignals(True)
        self.chk_tax.setChecked(d.values.get("Steuer") == "ja")
        self.chk_tax.blockSignals(False)
        self.chk_tax.setEnabled(not d.filed)
        self.btn_tax_pick.setEnabled(not d.filed)
        self.ed_paid.setText(d.values.get("Bezahlt", ""))
        for w in (self.ed_paid, self.btn_paid_today, self.btn_paid_clear, self.btn_paid_cal, self.btn_paid_pick,
                  self.cb_paid_pos, self.btn_paid_pos_pick):
            w.setEnabled(not d.filed)
        self._show_paid_pos(d)
        self._show_paid_hint(d)
        self._apply_tips(row)
        self._show_target(d)
        for b in (self.btn_merge, self.btn_split, self.btn_again, self.btn_ok):
            b.setEnabled(not d.filed)
        self.btn_learn.setEnabled(bool(d.changed()))
        from app.formats import keeps_original
        orig = any(keeps_original(p.pdf) for p in d.parts)
        prev_orig = row > 0 and any(keeps_original(p.pdf) for p in self.session.docs[row - 1].parts)
        self.btn_merge.setEnabled(not d.filed and row > 0 and not self.session.docs[row - 1].filed
                                  and not orig and not prev_orig)
        self._schedule_preload(row)
        if self._explain is not None and self._explain.isVisible():
            d0 = self.session.docs[row]
            self._explain.show_items(f"Dokument {row + 1}: {d0.label}", self.explain_items(row),
                                     d0.values.get("Lieferant", ""))
        if len(self._start) != len(self.session.docs):
            self.rebuild_preview()
        if self._syncing:                        # Auswahl folgt dem Scrollen: Vorschau bleibt, wo sie ist
            return
        self.page_index = -1
        self.view.goto(self._start[row], banner=True)
        if self.page_index < 0:
            self._on_page(self._start[row])

    def _apply_tips(self, row: int) -> None:
        """Tooltips 'Warum' und weitere Vorschlaege. Braucht das Erkennungs-Ergebnis: bei einer gespeicherten
        Liste wird es im Hintergrund berechnet (nicht im Hauptfenster - Netzlaufwerk!), danach nachgetragen."""
        from app.session import row_ready
        if not 0 <= row < len(self.session.docs):
            return
        d = self.session.docs[row]
        ready = row_ready(d)
        why = {}
        if ready:
            try:
                why = {e.key: e.reason for e in self.explain_items(row)}
            except Exception:                        # Erklaerung ist nur Zusatz
                why = {}
        else:
            self._request_row(d)
        for key, w in self.inputs.items():
            tip = self._alternatives(d, key) if ready else ""
            if why.get(key):
                tip = f"Warum: {why[key]}  (Strg+I: Details und Regel ändern)" + ("\n" + tip if tip else "")
            elif not ready:
                tip = "(Erklärung wird geladen …)"
            w.setToolTip(HELP.get(key, "") + ("\n\n" + tip if tip else ""))
        marker = d.row.get("steuer") if ready else ""
        self.chk_tax.setToolTip(("Erkannt am Marker: «" + marker + "»\n\n" if marker else "")
                                + "Wird normal abgelegt und zusätzlich in den Steuerordner des Profils kopiert.")

    def _request_row(self, d: Doc) -> None:
        """Erkennungs-Ergebnis eines wiederhergestellten Dokuments im Hintergrund berechnen."""
        loader = getattr(self, "_row_loader", None)
        if loader is None:
            loader = self._row_loader = RowLoader()
            loader.ready.connect(self._row_ready)
            loader.start()
        loader.add(d)

    def _row_ready(self, uid: int) -> None:
        row = self.current()
        if 0 <= row < len(self.session.docs) and self.session.docs[row].uid == uid:
            self._apply_tips(row)

    @staticmethod
    def _alternatives(d: Doc, key: str) -> str:
        r = d.row
        alt = {"Lieferant": r.get("supplier"), "Typ": r.get("doctype"), "Leistungsart": r.get("category"),
               "Leistung": r.get("service")}.get(key)
        tip = []
        if key in d.changed():
            tip.append(f"Erkannt war: {d.detected.get(key) or '(leer)'}")
        if alt is not None and getattr(alt, "alternatives", None):
            tip.append("Weitere Vorschläge: " + " | ".join(alt.alternatives))
        if key == "Empfaenger" and r.get("route_note"):
            tip.append(r["route_note"])
        return "\n".join(tip)

    def _show_target(self, d: Doc) -> None:
        """Ziel(e) rechts anzeigen - jeder Zielordner mit 📂 zum Oeffnen (Ablage, Steuerordner, zweiter Ort)."""
        from html import escape
        t = d.target
        self._target_dirs = []                           # [(Bezeichnung, Ordner, Datei oder None)]
        lines = []

        def link(label: str, folder, file=None) -> str:
            if folder is None:
                return ""
            self._target_dirs.append((label, Path(folder), Path(file) if file else None))
            return f" <a href='ordner:{len(self._target_dirs) - 1}'>📂</a>"

        def edit(kind: str) -> str:
            return "" if d.filed else f" <a href='aendern:{kind}' style='text-decoration:none'>✎</a>"

        def badge(text: str) -> str:
            return f" <span style='color:#2b6cb0'>[{escape(text)}]</span>"

        typ = d.values.get("Typ", "") or "alle Typen"
        sup = d.values.get("Lieferant", "")
        if d.filed:
            p = Path(d.path) if d.path else None
            lines.append(f"{escape(d.status)}: {escape(str(p or ''))}" + link("Ablage", p.parent if p else None, p))
        elif t:
            new = (" <span style='color:#b36b00'>(neuer Ordner: " + escape("\\".join(t.new_folders)) + ")</span>"
                   if t.new_folders else "")
            full = Path(self.session.target_text(d))
            src = self.session.place_source(d)
            mark = (badge("nur dieses Dokument") if src == "dokument" else
                    badge(f"gelernt: {sup} / {typ}") if src == "gelernt" else "")
            lines.append(escape(str(full)) + new + mark + (link("Ablage", full.parent) if d.root else "")
                         + edit("ablage"))
        warn = self.session.recipient_problem(d) if len(self.session.profile.empfaenger) else ""
        if warn:
            lines.append(f"<span style='color:#b36b00'>⚠ {escape(warn)}</span>")
        if d.values.get("Bezahlt") and not d.filed:
            user = self.session.stamp_user()
            pos = self.session.stamp_position(d)
            lines.append(f"+ Stempel «Bezahlt: {escape(d.values['Bezahlt'])}»" + (f" / {escape(user)}" if user else "")
                         + f" ({escape(pos)})")
        if d.values.get("Steuer") == "ja":
            if d.filed and d.tax_path:
                lines.append(f"Steuerordner: {escape(str(d.tax_path))}"
                             + link("Steuerordner", Path(d.tax_path).parent, d.tax_path))
            elif not d.filed:
                folder = self.session.tax_dir(d)
                mark = badge("nur dieses Dokument") if d.tax_dir_override else ""
                lines.append((f"+ Steuerordner: {escape(str(folder))}\\{escape(d.target.filename if d.target else '')}"
                              + mark + link("Steuerordner", folder)) if folder else
                             "<span style='color:#b36b00'>+ Steuerordner fehlt im Profil (Listen › Empfänger und "
                             "Profile)</span>")
                lines[-1] += edit("steuer")
        if d.filed:
            if d.copy_path:
                lines.append(f"Zweiter Ort: {escape(str(d.copy_path))}"
                             + link("Zweiter Ort", Path(d.copy_path).parent, d.copy_path))
        else:
            cdir = self.session.copy_dir_for(d)
            if cdir:
                src = self.session.copy_source(d)
                mark = badge(f"gelernt: {sup} / {typ}") if src == "gelernt" else ""
                lines.append(f"+ Zweiter Ort: {escape(cdir)}\\{escape(d.target.filename if d.target else '')}"
                             + mark + link("Zweiter Ort", cdir) + edit("kopie"))
            else:
                lines.append("<span style='color:#777'>+ Zweiter Ort hinzufügen</span>" + edit("kopie"))
        self.lbl_target.setText("<br>".join(lines))
        self.btn_open_targets.setEnabled(bool(self._target_dirs))
        self.btn_open_targets.setText("📂 Zielordner öffnen" if len(self._target_dirs) < 2 else
                                      f"📂 Alle {len(self._target_dirs)} Zielordner öffnen")
        info = []
        if d.unsure():
            info.append("Gelb = bitte prüfen.")
        if d.changed():
            info.append("Geändert: " + ", ".join(LABELS.get(k, k) for k in d.changed()))
        if d.message:
            info.append(d.message)
        self.lbl_info.setText(" ".join(info))

    # ------------------------------------------------------------ Vorschau ueber alle Dokumente
    @_timed_method("Vorschau aufbauen")
    def rebuild_preview(self) -> None:
        """Alle Dokumente der Liste als ein durchgehender Seitenstreifen (Balken vor jedem Dokument)."""
        docs = self.session.docs
        cur_row, cur_page = self.current(), max(self.page_index, 0)
        pages, groups, self._gp, self._start = [], [], [], []
        for row, d in enumerate(docs):
            self._start.append(len(pages))
            color = C_GROUP[self.model._group(row)].name() if docs else "#ffffff"
            files = " + ".join(p.label for p in d.parts)
            # Balkenfarbe wechselt mit der Datei (wie die Liste), damit Dateigrenzen auffallen
            groups.append((len(pages), f"Dokument {row + 1}  ·  {files}",
                           "#2f5f9e" if color == "#e8eef6" else "#4a5568"))
            for k, pg in enumerate(d.pages):
                pages.append(pg)
                self._gp.append((row, k))
        self._syncing = True
        try:
            self.view.set_pages(pages, groups=groups)
        finally:
            self._syncing = False
        if 0 <= cur_row < len(docs):
            self.view.goto(self._start[cur_row] + min(cur_page, len(docs[cur_row].pages) - 1),
                           banner=cur_page == 0)
            self._on_page(self.view.current)

    def goto_page(self, k: int) -> None:
        """Zur Seite k des aktuellen Dokuments scrollen."""
        row = self.current()
        if 0 <= row < len(self._start):
            self.view.goto(self._start[row] + k)

    def _on_page(self, g: int) -> None:
        """Aktuelle Seite der Vorschau hat gewechselt (Scrollen, Knoepfe) - auch in ein anderes Dokument."""
        if self._syncing or not (0 <= g < len(self._gp)):
            return
        row, k = self._gp[g]
        if row >= len(self.session.docs) or k >= len(self.session.docs[row].pages):
            self.rebuild_preview()                   # Vorschau passte nicht mehr zur Liste
            return
        if row != self.current():
            self._syncing = True                 # Liste folgt der Vorschau
            try:
                self.table.selectRow(row)
                self.show_doc(row)
            finally:
                self._syncing = False
        d = self.session.docs[row]
        pages = d.pages
        self.page_index = k
        pdf, no = pages[k]
        self.lbl_page.setText(f"Dok. {row + 1} · Seite {k + 1}/{len(pages)}  ·  {pdf.name} S.{no}")
        self.btn_prev.setEnabled(g > 0)
        self.btn_next.setEnabled(g < len(self._gp) - 1)
        from app.formats import keeps_original
        self.btn_split.setEnabled(not d.filed and k > 0 and not any(keeps_original(p.pdf) for p in d.parts))
        if self._pos_visible():                 # Positionen nur lesen, wenn der Reiter offen ist
            self._load_positions()
        else:
            self.positions.set_supplier(d.values.get("Lieferant", ""))
        self._refresh_summary()

    def _area_drawn(self, gpage: int, rect: tuple) -> None:
        """Bereich in der Vorschau aufgezogen - gilt fuer die Seite, auf der gezogen wurde."""
        row = self.current()
        if row < 0 or gpage >= len(self._gp) or self._gp[gpage][0] != row:
            self.say("Bitte den Bereich im angezeigten Dokument aufziehen.")
            return
        page = self._gp[gpage][1]
        d = self.session.docs[row]
        if self.positions._loaded != d.pages[page]:
            self.positions.load(*d.pages[page], d.values.get("Lieferant", ""))
        self.positions.set_area(rect)

    def _sync_table_overlay(self) -> None:
        t = self.positions.table
        on = self._pos_visible()
        row = self.current()
        page = 0
        if 0 <= row < len(self._start) and self.positions._loaded in self.session.docs[row].pages:
            page = self._start[row] + self.session.docs[row].pages.index(self.positions._loaded)
        others = [(i, x.area) for i, x in enumerate(self.positions.tables) if i != self.positions.cur]
        self.view.set_table(t.area if t else None, t.bounds if t else [], visible=on, page=page, others=others)
        if not on:
            self.positions.btn_area.setChecked(False)
            self.positions.btn_cols.setChecked(False)

    # ------------------------------------------------------------ Bearbeiten
    # ------------------------------------------------------------ Eingabe uebernehmen / Pfad-Vorschau
    _dirty = None                                        # (Feld, uid des Dokuments) - getippt, noch nicht uebernommen

    def _mark_dirty(self, key: str) -> None:
        """Im Feld getippt: merken (wird uebernommen, bevor ein anderes Dokument kommt) und Ziel live zeigen."""
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        pend = self._dirty
        if pend and (pend[0] != key or pend[1] != self.session.docs[row].uid):
            self._commit_pending()
        self._dirty = (key, self.session.docs[row].uid)
        if not hasattr(self, "_preview_timer"):
            from PySide6.QtCore import QTimer
            self._preview_timer = QTimer(self)
            self._preview_timer.setSingleShot(True)
            self._preview_timer.setInterval(300)
            self._preview_timer.timeout.connect(self._preview_target)
        self._preview_timer.start()

    def _field_text(self, key: str) -> str:
        w = self.inputs[key]
        return w.currentText() if isinstance(w, QComboBox) else w.text()

    def _preview_target(self) -> None:
        """Zielpfad mit dem gerade getippten Wert (noch nicht uebernommen)."""
        pend, row = self._dirty, self.current()
        if not pend or row < 0 or self.session.docs[row].uid != pend[1]:
            return
        from html import escape
        try:
            text = self.session.target_preview(row, {pend[0]: self._field_text(pend[0])})
        except Exception:
            return
        self.lbl_target.setText(f"{escape(text)} <span style='color:#777'>(Vorschau – wird beim Verlassen des "
                                f"Feldes übernommen)</span>")

    def _commit_pending(self) -> None:
        """Getippten, noch nicht uebernommenen Wert dem Dokument geben, zu dem er gehoert (vor einem Wechsel,
        Abhaken, Ablegen ...). Vorher ging er verloren, wenn man z. B. mit Strg+Enter weiterging."""
        pend, self._dirty = self._dirty, None
        if not pend:
            return
        key, uid = pend
        idx = next((i for i, d in enumerate(self.session.docs) if d.uid == uid), -1)
        if idx < 0 or self.session.docs[idx].filed:
            return
        val = self._field_text(key)
        if self.session.docs[idx].values.get(key, "") == val.strip():
            return
        if idx == self.current():
            self._edited(key)
            return
        self.session.set_value(idx, key, val)
        self._say_learned()
        self._update_undo()
        n = len(self.session.docs)                       # kein Reset: die Auswahl wechselt gerade
        if n:
            self.model._groups = None
            self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(n - 1, len(COLUMNS) - 1))
        self.say(f"{LABELS.get(key, key)} übernommen: {val.strip()} ({self.session.docs[idx].label})")

    def _edited(self, key: str) -> None:
        if self._dirty and self._dirty[0] == key:
            self._dirty = None
        row = self.current()
        if row < 0:
            return
        w = self.inputs[key]
        val = w.currentText() if isinstance(w, QComboBox) else w.text()
        d = self.session.docs[row]
        if d.values.get(key, "") == val.strip():
            return
        if key == "Betrag":
            from app.recognition.fields import is_formula
            if is_formula(val):
                try:
                    self.session.set_value(row, key, val)
                except ValueError as e:
                    self.say(f"⚠ {e}")
                    w.setText(d.values.get("Betrag", ""))
                    return
                calc, self.session.last_calc = self.session.last_calc, ""
                w.setText(d.values.get("Betrag", ""))
                self.say(f"Betrag gerechnet: {calc}")
                self._update_undo()
                self.model.refresh()
                self.table.selectRow(row)
                self._show_target(d)
                return
        if key == "Leistungsart" and val.strip() and val.strip() not in self.session.categories:
            choice = self._ask_new_category(val.strip())
            if choice == "leistung":                       # war eigentlich eine Leistung
                self.session.set_value(row, "Leistung", val)
                w.setCurrentText(d.values.get("Leistungsart", ""))
                self._set_input("Leistung", d.values.get("Leistung", ""))
                self.model.refresh()
                self._syncing = True                      # Auswahl behalten, Vorschau nicht springen lassen
                self.table.selectRow(row)
                self._syncing = False
                self._show_target(d)
                self._update_undo()
                return
            if choice != "neu":
                w.setCurrentText(d.values.get("Leistungsart", ""))
                return
        self.session.set_value(row, key, val)
        self._say_learned()                              # z. B. neuer Lieferant: sofort in der Auswahl
        self._update_undo()
        self.btn_learn.setEnabled(bool(d.changed()))
        self.model.refresh()
        self.table.selectRow(row)
        self._show_target(d)
        if key == "Lieferant":
            self.positions.set_supplier(d.values.get("Lieferant", ""))

    @_timed_method("Abhaken")
    def check_and_next(self) -> None:
        self._commit_pending()                           # Strg+Enter direkt nach dem Tippen
        row = self.current()
        if row < 0:
            return
        self.session.set_checked(row, True)
        self.say(f"Geprüft: {self.session.docs[row].label}")
        self._say_learned()
        self.model.refresh()
        self._update_title()
        nxt = next((i for i in range(row + 1, len(self.session.docs)) if not self.session.docs[i].filed), row)
        self.table.selectRow(nxt)

    def merge(self) -> None:
        row = self.current()
        try:
            self.session.merge_with_previous(row)
        except (IndexError, ValueError) as e:
            self.say(str(e))
            return
        self.model.refresh()
        self.page_index = 0
        self.rebuild_preview()
        self.table.selectRow(row - 1)
        self.show_doc(row - 1)
        self.say("Zusammengeführt.")
        self._update_undo()

    def rotate_page(self, delta: int, row: int | None = None, page: int | None = -1) -> list[str]:
        """Seite drehen (page=-1: angezeigte Seite, None: ganzes Dokument). Strg+Z nimmt es zurueck."""
        row = self._row_or_current(row)
        if row < 0 or (self.thread and self.thread.isRunning()):
            return []
        if page == -1:
            page = self.page_index if row == self.current() else 0
        try:
            msgs = self.session.rotate(row, delta, page)
        except (ValueError, IndexError, OSError) as e:
            self.say(f"⚠ {e}")
            return []
        keep = self.page_index
        self.say("\n".join(msgs))
        self._start = []
        self.rebuild_preview()
        self.show_doc(row)
        if page is not None:
            self.page_index = keep
            self.goto_page(keep)
        self._update_undo()
        self.save_state()
        return msgs

    def split_here(self) -> None:
        row = self.current()
        try:
            self.session.split(row, self.page_index)
        except ValueError as e:
            self.say(str(e))
            return
        self.model.refresh()
        self.page_index = 0
        self.rebuild_preview()
        self.table.selectRow(row + 1)
        self.show_doc(row + 1)
        self.say("Getrennt; der hintere Teil wurde neu erkannt.")
        self._update_undo()

    def split_at(self, gpage: int) -> None:
        row, k = self._gp[gpage]
        if row != self.current():
            self.table.selectRow(row)
        self.page_index = k
        self.split_here()

    def merge_doc(self, row: int) -> None:
        if row != self.current():
            self.table.selectRow(row)
        self.merge()

    # ------------------------------------------------------------ manuelle Reihenfolge
    def move_doc(self, step: int) -> None:
        row = self.current()
        if row < 0:
            return
        new = self.session.move(row, row + step)
        if new != row:
            self.say(f"Dokument {'nach oben' if step < 0 else 'nach unten'} verschoben: "
                     f"{self.session.docs[new].label}")
        self._after_move(new)

    def move_file(self, step: int) -> None:
        row = self.current()
        if row < 0:
            return
        new = self.session.move_file(row, step)
        if new != row:
            self.say(f"Datei {'nach oben' if step < 0 else 'nach unten'} verschoben")
        self._after_move(new)

    def _after_move(self, new: int) -> None:
        self._update_undo()
        self.model.refresh()
        self.page_index = 0
        self._start = []
        self.table.selectRow(new)
        self.rebuild_preview()
        self.show_doc(new)

    def _list_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        sel = self.selected_rows()
        if row in sel and len(sel) > 1:                 # Rechtsklick in eine Mehrfachauswahl
            m = self._multi_menu(sel)
            m.exec(self.table.viewport().mapToGlobal(pos))
            return
        self.table.selectRow(row)
        d = self.session.docs[row]
        m = QMenu(self)
        a = m.addAction("Mit vorherigem zusammenführen", self.merge)
        a.setEnabled(row > 0 and not d.filed and not self.session.docs[row - 1].filed)
        m.addSeparator()
        m.addAction("Dokument nach oben  (Strg+↑)", lambda: self.move_doc(-1))
        m.addAction("Dokument nach unten  (Strg+↓)", lambda: self.move_doc(+1))
        m.addAction("Datei nach oben  (Strg+Umschalt+↑)", lambda: self.move_file(-1))
        m.addAction("Datei nach unten  (Strg+Umschalt+↓)", lambda: self.move_file(+1))
        m.addSeparator()
        m.addAction("Geprüft – abhaken", self.check_and_next)
        m.addSeparator()
        files = self.session.doc_files(row)
        dd = self.session.docs[row]
        if dd.filed and dd.path and str(dd.path).lower().endswith(".pdf"):
            m.addAction("Bezahlt-Stempel…", lambda: self.stamp_filed(row))
        for a in (m.addAction("Datei öffnen  (Doppelklick)", lambda: self.open_doc_file(row)),
                  m.addAction("Im Ordner zeigen", lambda: self.show_doc_in_folder(row)),
                  m.addAction("Pfad kopieren  (Strg+Umschalt+C)", lambda: self.copy_doc_path(row))):
            a.setEnabled(bool(files))
        m.addAction("Zielordner dieses Dokuments öffnen", lambda: self.open_target_dirs())
        m.addAction("Zielordner aller Dokumente öffnen", lambda: self.open_all_target_dirs())
        m.addAction("Abgelegtes PDF stempeln…", lambda: self.stamp_any_pdf())
        m.addSeparator()
        busy = bool(self.thread and self.thread.isRunning())
        if dd.filed:
            a = m.addAction("Abgelegtes Dokument löschen…", lambda: self.delete_doc(row))
            a.setEnabled(not busy)
        else:
            pg = self.page_index + 1 if row == self.current() else 1
            sub = m.addMenu("Ausblenden (Neu einlesen holt es zurück)")
            sub.addAction(f"Seite {pg} dieses Dokuments", lambda: self.hide_item("seite", row))
            sub.addAction("Dokument  (Strg+H)", lambda: self.hide_item("dokument", row))
            sub.addAction("Ganze Datei", lambda: self.hide_item("datei", row))
            sub2 = m.addMenu("Löschen (beim Ablegen)")
            sub2.addAction(f"Seite {pg} dieses Dokuments", lambda: self.hide_item("seite", row, delete=True))
            sub2.addAction("Dokument  (Entf)", lambda: self.hide_item("dokument", row, delete=True))
            sub2.addAction("Ganze Datei", lambda: self.hide_item("datei", row, delete=True))
            for x in (sub, sub2):
                x.setEnabled(not busy)
        m.exec(self.table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ Mehrfachauswahl
    def selected_rows(self) -> list[int]:
        """Markierte Zeilen (aufsteigend); ohne Markierung die aktuelle."""
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        rows = [r for r in rows if 0 <= r < len(self.session.docs)]
        if not rows and self.current() >= 0:
            rows = [self.current()]
        return rows

    def select_rows(self, rows: list[int]) -> None:
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        sm = self.table.selectionModel()
        sel = QItemSelection()
        for r in rows:
            sel.select(self.model.index(r, 0), self.model.index(r, len(COLUMNS) - 1))
        if rows:
            self.table.setCurrentIndex(self.model.index(rows[-1], 1))
        sm.select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def amount_sum(self, rows: list[int]) -> tuple[Decimal, int]:
        """Summe der Betraege der Zeilen und Anzahl ohne lesbaren Betrag."""
        from app.recognition.fields import parse_amount
        total, missing = Decimal("0"), 0
        for r in rows:
            v = parse_amount(self.session.docs[r].values.get("Betrag", "") or "")
            if v is None:
                missing += 1
            else:
                total += v
        return total, missing

    def _multi_menu(self, rows: list[int]) -> QMenu:
        """Rechtsklick in eine Mehrfachauswahl: Aktionen fuer alle markierten Dokumente."""
        docs = [self.session.docs[r] for r in rows]
        open_rows = [r for r in rows if not self.session.docs[r].filed]
        busy = bool(self.thread and self.thread.isRunning())
        total, missing = self.amount_sum(rows)
        m = QMenu(self)
        head = m.addAction(f"{len(rows)} Dokumente markiert · Summe Beträge {total:.2f}"
                           + (f" ({missing} ohne Betrag)" if missing else ""))
        head.setEnabled(False)
        m.addAction("Summe der Beträge kopieren", lambda: self.copy_amount_sum(rows))
        m.addSeparator()
        a = m.addAction(f"Alle abhaken ({len(open_rows)})", lambda: self.check_rows(rows, True))
        a.setEnabled(bool(open_rows))
        a = m.addAction("Haken bei allen entfernen", lambda: self.check_rows(rows, False))
        a.setEnabled(any(d.checked and not d.filed for d in docs))
        contiguous = rows == list(range(rows[0], rows[-1] + 1))
        a = m.addAction(f"Zu einem Dokument zusammenführen ({len(rows)})", lambda: self.merge_rows(rows))
        a.setEnabled(contiguous and len(open_rows) == len(rows) and not busy)
        if not contiguous:
            a.setToolTip("Nur aufeinanderfolgende Dokumente")
        sub = m.addMenu("Wert für alle setzen")
        for key in ("Empfaenger", "Typ", "Lieferant", "Leistungsart", "Waehrung"):
            sub.addAction(f"{LABELS.get(key, key)}…", lambda k=key: self.set_value_rows(rows, k))
        sub.addSeparator()
        sub.addAction("Steuerunterlage: ja", lambda: self.set_value_rows(rows, "Steuer", "ja"))
        sub.addAction("Steuerunterlage: nein", lambda: self.set_value_rows(rows, "Steuer", ""))
        sub.setEnabled(bool(open_rows))
        m.addSeparator()
        a = m.addAction("Pfade kopieren", lambda: self.copy_paths_rows(rows))
        m.addSeparator()
        a = m.addAction(f"Ausblenden ({len(open_rows)})  (Strg+H)", lambda: self.hide_selected(rows=rows))
        a.setEnabled(bool(open_rows) and not busy)
        a = m.addAction(f"Löschen beim Ablegen ({len(open_rows)})  (Entf)",
                        lambda: self.hide_selected(delete=True, rows=rows))
        a.setEnabled(bool(open_rows) and not busy)
        return m

    def copy_amount_sum(self, rows: list[int]) -> str:
        total, missing = self.amount_sum(rows)
        QApplication.clipboard().setText(f"{total:.2f}")
        self.say(f"Summe der Beträge von {len(rows)} Dokumenten: {total:.2f} (kopiert)"
                 + (f" – {missing} ohne Betrag" if missing else ""))
        return f"{total:.2f}"

    def copy_paths_rows(self, rows: list[int]) -> str:
        text = "\n".join(str(p) for r in rows for p in self.session.doc_files(r))
        if text:
            QApplication.clipboard().setText(text)
            self.say(f"{len(text.splitlines())} Pfad(e) kopiert.")
        return text

    def check_rows(self, rows: list[int], on: bool) -> int:
        self._commit_pending()
        todo = [r for r in rows if not self.session.docs[r].filed and self.session.docs[r].checked != on]
        if not todo:
            return 0
        with self.session.batch("Alle abhaken" if on else "Haken entfernen"):
            for r in todo:
                self.session.set_checked(r, on)
        self.model.refresh()
        self.select_rows(rows)
        self._update_title()
        self._update_undo()
        self._say_learned()
        self.say(f"{len(todo)} Dokument(e) " + ("abgehakt." if on else "ohne Haken."))
        return len(todo)

    def set_value_rows(self, rows: list[int], key: str, value: str | None = None) -> int:
        """Einen Wert fuer alle markierten (nicht abgelegten) Dokumente setzen - ein Schritt fuer Strg+Z."""
        self._commit_pending()
        todo = [r for r in rows if not self.session.docs[r].filed]
        if not todo:
            return 0
        if value is None:
            s = self.session
            items = {"Empfaenger": s.recipients(), "Typ": s.doctype_names(), "Lieferant": s.known_folders(),
                     "Leistungsart": list(s.categories), "Waehrung": ["CHF", "EUR", "USD", "GBP"]}.get(key, [])
            first = s.docs[todo[0]].values.get(key, "")
            cur = items.index(first) if first in items else 0
            value, ok = QInputDialog.getItem(self, "Wert für alle setzen",
                                             f"{LABELS.get(key, key)} für {len(todo)} Dokumente:", items, cur, True)
            if not ok:
                return 0
        try:
            with self.session.batch(f"{LABELS.get(key, key)} für {len(todo)} Dokumente"):
                for r in todo:
                    self.session.set_value(r, key, value)
        except ValueError as e:
            self.say(f"⚠ {e}")
        self.model.refresh()
        self.select_rows(rows)
        self._update_undo()
        self._say_learned()
        if self.current() >= 0:
            self.show_doc(self.current())
        shown = value if key != "Steuer" else ("ja" if value else "nein")
        self.say(f"{LABELS.get(key, key)} = «{shown}» für {len(todo)} Dokument(e) gesetzt.")
        return len(todo)

    def merge_rows(self, rows: list[int]) -> bool:
        """Aufeinanderfolgende markierte Dokumente zu einem zusammenfuehren."""
        self._commit_pending()
        if len(rows) < 2 or rows != list(range(rows[0], rows[-1] + 1)):
            self.say("Zusammenführen geht nur mit aufeinanderfolgenden Dokumenten.")
            return False
        try:
            with self.session.batch(f"{len(rows)} Dokumente zusammenführen"):
                for r in range(rows[-1], rows[0], -1):
                    self.session.merge_with_previous(r)
        except (IndexError, ValueError) as e:
            self.say(str(e))
            self.model.refresh()
            return False
        self.model.refresh()
        self.page_index = 0
        self.rebuild_preview()
        self.table.selectRow(rows[0])
        self.show_doc(rows[0])
        self._update_undo()
        self.say(f"{len(rows)} Dokumente zusammengeführt.")
        return True

    def hide_selected(self, delete: bool = False, rows: list[int] | None = None) -> list[str]:
        """Strg+H / Entf: markierte Dokumente ausblenden bzw. zum Loeschen vormerken (eins: wie bisher)."""
        rows = self.selected_rows() if rows is None else rows
        if len(rows) <= 1:
            return self.hide_item("dokument", rows[0] if rows else None, delete=delete)
        self._commit_pending()
        if self.thread and self.thread.isRunning():
            return []
        msgs: list[str] = []
        with self.session.batch(("Löschen vormerken" if delete else "Ausblenden") + f" ({len(rows)})"):
            for r in sorted(rows, reverse=True):              # von unten: Nummern bleiben gueltig
                if self.session.docs[r].filed:
                    continue
                try:
                    msgs += self.session.hide(r, "dokument", page=0, delete=delete)
                except (ValueError, IndexError) as e:
                    msgs.append(f"⚠ {e}")
        self.say("\n".join(msgs))
        self._after_list_change(rows[0])
        return msgs

    # ------------------------------------------------------------ Datei ausserhalb der App
    def _row_or_current(self, row: int | None) -> int:
        if row is None:
            idx = self.table.currentIndex()
            row = idx.row() if idx.isValid() else -1
        return row if 0 <= row < len(self.session.docs) else -1

    @_guarded("Pfad kopieren")
    def copy_doc_path(self, row: int | None = None) -> str:
        """Pfad(e) der Datei in die Zwischenablage (mehrere Dateien: je Zeile einer)."""
        row = self._row_or_current(row)
        if row < 0:
            return ""
        text = "\n".join(str(p) for p in self.session.doc_files(row))
        if text:
            QApplication.clipboard().setText(text)
            self.say(f"Pfad kopiert: {text.splitlines()[0]}" + (" …" if "\n" in text else ""))
        return text

    @_guarded("Datei öffnen")
    def open_doc_file(self, row: int | None = None) -> None:
        """Datei mit dem Standardprogramm oeffnen (z. B. PDF-Anzeige, Outlook, Word)."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        row = self._row_or_current(row)
        if row < 0:
            return
        files = self.session.doc_files(row)
        if not files:
            self.say("Datei nicht gefunden (verschoben oder gelöscht?).")
            return
        for f in files[:5]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))

    # ------------------------------------------------------------ Zielordner oeffnen
    def _target_link(self, href: str) -> None:
        if href.startswith("aendern:"):
            m = self.place_menu(href.split(":", 1)[1])
            if m is not None:
                from PySide6.QtGui import QCursor
                m.exec(QCursor.pos())
            return
        if href.startswith("ordner:"):
            try:
                self.open_target_dirs([int(href.split(":", 1)[1])])
            except ValueError:
                pass

    @_guarded("Zielordner öffnen")
    def open_target_dirs(self, which: list[int] | None = None) -> list[Path]:
        """Zielordner des angezeigten Dokuments oeffnen (alle oder die gewaehlten). Gibt es einen Ordner noch
        nicht (entsteht beim Ablegen), wird der naechste vorhandene darueber geoeffnet. Liefert die Ordner."""
        items = [self._target_dirs[i] for i in (which if which is not None else range(len(self._target_dirs)))
                 if 0 <= i < len(self._target_dirs)]
        opened: list[Path] = []
        for label, folder, file in items:
            target = folder
            while not target.exists() and target.parent != target:
                target = target.parent
            if not target.exists():
                self.say(f"⚠ {label}: Ordner nicht erreichbar: {folder}")
                continue
            if target in opened:
                continue
            self._open_folder(target, file if file and file.exists() and target == folder else None)
            opened.append(target)
            self.say(f"{label}: {target}" + ("" if target == folder else f"  (noch nicht vorhanden: {folder})"))
        return opened

    @_guarded("Zielordner öffnen")
    def open_all_target_dirs(self) -> list[Path]:
        """Zielordner aller offenen Dokumente der Liste (je Ordner einmal)."""
        dirs: dict[Path, None] = {}
        cur = self.current()
        keep = list(self._target_dirs)
        for row, d in enumerate(self.session.docs):
            self._show_target(d)
            for _label, folder, _f in self._target_dirs:
                dirs.setdefault(folder, None)
        if 0 <= cur < len(self.session.docs):
            self._show_target(self.session.docs[cur])
        else:
            self._target_dirs = keep
        if len(dirs) > 8 and QMessageBox.question(
                self, "Zielordner öffnen", f"{len(dirs)} Ordner öffnen?") != QMessageBox.StandardButton.Yes:
            return []
        saved = self._target_dirs
        self._target_dirs = [("Zielordner", f, None) for f in dirs]
        try:
            return self.open_target_dirs()
        finally:
            self._target_dirs = saved

    def _open_folder(self, folder: Path, select: Path | None = None) -> None:
        """Explorer mit dem Ordner (Windows: abgelegte Datei markiert)."""
        import subprocess
        import sys as _sys
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if _sys.platform == "win32" and select is not None:
            subprocess.Popen(["explorer", "/select,", str(select)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    @_guarded("Im Ordner zeigen")
    def show_doc_in_folder(self, row: int | None = None) -> None:
        """Explorer mit markierter Datei (Windows), sonst den Ordner oeffnen."""
        import subprocess
        import sys as _sys
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        row = self._row_or_current(row)
        files = self.session.doc_files(row) if row >= 0 else []
        if not files:
            return
        if _sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(files[0])])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(files[0].parent)))

    def _view_menu(self, kind: str, idx: int, gpos) -> None:
        from PySide6.QtWidgets import QMenu
        if not self.session.docs:
            return
        m = QMenu(self)
        if kind == "balken":
            row = idx
            d = self.session.docs[row]
            a = m.addAction(f"Dokument {row + 1} mit Dokument {row} zusammenführen", lambda: self.merge_doc(row))
            a.setEnabled(row > 0 and not d.filed and not self.session.docs[row - 1].filed)
        else:
            row, k = self._gp[idx]
            d = self.session.docs[row]
            a = m.addAction("✂ Ab dieser Seite neues Dokument", lambda: self.split_at(idx))
            a.setEnabled(k > 0 and not d.filed)
            b = m.addAction("⤒ Dieses Dokument an das vorherige anhängen", lambda: self.merge_doc(row))
            b.setEnabled(row > 0 and not d.filed and not self.session.docs[row - 1].filed)
            m.addSeparator()
            busy = bool(self.thread and self.thread.isRunning())
            for label, deg, whole in (("⟳ Seite 90° nach rechts drehen", 90, False),
                                      ("⟲ Seite 90° nach links drehen", 270, False),
                                      ("Seite 180° drehen (kopfüber)", 180, False),
                                      ("Ganzes Dokument 90° nach rechts drehen", 90, True),
                                      ("Ganzes Dokument 180° drehen", 180, True)):
                a = m.addAction(label, lambda deg=deg, whole=whole: self.rotate_page(
                    deg, row, None if whole else k))
                a.setEnabled(not d.filed and not busy)
            m.addSeparator()
            c = m.addAction("Diese Seite ausblenden", lambda: self.hide_item("seite", row, page=k))
            e = m.addAction("Diese Seite löschen (beim Ablegen)",
                            lambda: self.hide_item("seite", row, page=k, delete=True))
            for x in (c, e):
                x.setEnabled(not d.filed and not (self.thread and self.thread.isRunning()))
        m.exec(gpos)

    # ------------------------------------------------------------ Listen und Erklaerung
    def _refresh_choices(self) -> None:
        """Auswahllisten neu fuellen, angezeigte Werte bleiben (z. B. nach neuem Lieferanten)."""
        s = self.session
        self._fill_services(self.inputs["Leistungsart"].currentText())
        for key, items in (("Empfaenger", s.recipients()), ("Lieferant", s.known_folders()),
                           ("Typ", s.doctype_names()), ("Leistungsart", [""] + s.category_names())):
            cb: QComboBox = self.inputs[key]
            cur = cb.currentText()
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(items)
            if cur and cb.findText(cur) < 0:
                cb.addItem(cur)
            cb.setCurrentText(cur)
            cb.blockSignals(False)

    def _set_input(self, key: str, val: str) -> None:
        w = self.inputs[key]
        if isinstance(w, QComboBox):
            if val and w.findText(val) < 0:
                w.addItem(val)
            if val or w.isEditable():
                w.setCurrentText(val)
            else:
                w.setCurrentIndex(-1)
        else:
            w.setText(val)

    def clear_field(self, key: str) -> None:
        """Knopf ✕: Feld leeren (Rueckgaengig moeglich)."""
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        self._set_input(key, "")
        self._edited(key)
        self.say(f"{LABELS.get(key, key)} geleert (Strg+Z = zurück)")

    def _fill_services(self, category: str) -> None:
        """Auswahl 'Leistung': die Leistungen der gewaehlten Leistungsart (freie Eingabe bleibt moeglich)."""
        cb: QComboBox = self.inputs["Leistung"]
        cur = cb.currentText()
        cb.blockSignals(True)
        cb.clear()
        date = self.inputs["Datum"].text() if hasattr(self.inputs["Datum"], "text") else ""
        year = date[:4] if date[:4].isdigit() else ""
        cb.addItems([""] + [n.replace("{Jahr}", year).strip() if year else n
                            for n in self.session.service_names(category)])
        cb.setCurrentText(cur)
        cb.blockSignals(False)

    # ------------------------------------------------------------ Listen-Dateien beobachten
    def _watch_lists(self) -> None:
        from app import lists
        files = [str(p) for p in lists.data_files() if p.exists()]
        missing = [f for f in files if f not in self.list_watcher.files()]
        if missing:
            self.list_watcher.addPaths(missing)

    def _lists_changed_on_disk(self) -> None:
        """Lieferanten/Typen/Leistungsarten-Datei wurde geaendert: Auswahllisten sofort aktualisieren."""
        try:
            self.session.reload_lists()
        except Exception:
            return
        self._refresh_choices()
        self._watch_lists()                          # Editoren ersetzen die Datei: wieder beobachten

    # ------------------------------------------------------------ KI
    def _build_ki_menu(self, m) -> None:
        m.setToolTipsVisible(True)
        from PySide6.QtGui import QActionGroup
        grp = QActionGroup(self)
        self.ki_actions = {}
        for mode, label, tip in (
                ("aus", "Aus", "Nur Regeln und Gelerntes, keine KI"),
                ("auto", "Nur wenn unsicher", "KI fragen, wenn Typ, Lieferant oder Leistung unsicher sind oder das "
                                              "Dokument kaum Text hat (Scan, Foto, nur Logo)"),
                ("immer", "Bei jedem Dokument", "KI bei jedem Dokument fragen (langsamer; zum Vergleich)")):
            a = m.addAction(label, lambda md=mode: self.set_ki_mode(md))
            a.setCheckable(True)
            a.setToolTip(tip)
            grp.addAction(a)
            self.ki_actions[mode] = a
        self.ki_actions.get(self.session.ki.mode, self.ki_actions["aus"]).setChecked(True)
        m.addSeparator()
        self.act_ki_text = m.addAction("", lambda: self.choose_ki_model("text"))
        self.act_ki_text.setToolTip("Modell für den Text der Dokumente (z. B. qwen2.5:7b)")
        self.act_ki_vision = m.addAction("", lambda: self.choose_ki_model("bild"))
        self.act_ki_vision.setToolTip("Modell, das Bilder versteht: liest Seitenbilder und Logos – auch Dokumente\n"
                                      "ohne Text. Empfehlung: qwen2.5vl:7b (gut für Deutsch und Dokumente),\n"
                                      "Alternativen gemma3:12b, llama3.2-vision. Installieren: ollama pull <name>")
        self.act_ki_timeout = m.addAction("", self.choose_ki_timeout)
        self.act_ki_timeout.setToolTip("So lange wartet die App höchstens auf eine Antwort der KI (pro Anfrage).\n"
                                       "Die erste Anfrage lädt das Modell und dauert länger; grosse Modelle oder\n"
                                       "langsame Rechner brauchen mehr Zeit.")
        self.act_ki_context = m.addAction("", self.choose_ki_context)
        self.act_ki_context.setToolTip("Kontextlänge (num_ctx): wie viel Text+Bild die KI auf einmal sieht.\n"
                                       "Grösser = vollständiger, aber mehr Arbeitsspeicher und langsamer.")
        hw = m.addMenu("Rechner für KI")
        hw.setToolTipsVisible(True)
        grp_hw = QActionGroup(self)
        self.ki_hw_actions = {}
        for mode, label, tip in (
                ("auto", "Automatisch erkennen", "Grafikkarte vorhanden? Nach der ersten Antwort zählt, was Ollama "
                                                 "meldet (wie 'ollama ps')."),
                ("cpu", "Nur Prozessor (ohne Grafikkarte)",
                 "Für PCs ohne Grafikkarte: Zeitlimit mind. 600 s, Kontext höchstens 8192, kleineres Seitenbild,\n"
                 "Seitenbild beim Erkennen nur bei Scans, Modell 30 Min. im Speicher halten."),
                ("gpu", "Grafikkarte", "Werte wie eingestellt (Zeitlimit, Kontext, volles Seitenbild).")):
            a = hw.addAction(label, lambda md=mode: self.set_ki_hardware(md))
            a.setCheckable(True)
            a.setToolTip(tip)
            grp_hw.addAction(a)
            self.ki_hw_actions[mode] = a
        self.act_ki_bg = m.addAction("KI im Hintergrund (Liste sofort zeigen)", self.toggle_ki_background)
        self.act_ki_bg.setCheckable(True)
        self.act_ki_bg.setToolTip("Beim Erkennen erst die Regeln anwenden und die Liste sofort zeigen; die KI ergänzt\n"
                                  "unsichere Dokumente danach nacheinander. Schon geänderte oder abgehakte Dokumente\n"
                                  "bleiben, wie sie sind. Aus: KI-Anfragen während des Erkennens (wie bisher).")
        m.addAction("Verbindung testen", self.test_ki)
        m.addAction("Modell hinzufügen (herunterladen)…", lambda: self.add_ki_model()).setToolTip(
            "Ein KI-Modell bei Ollama laden (wie 'ollama pull'), z. B. qwen3.5:4b – mit Fortschritt")
        m.addAction("Modell entfernen…", lambda: self.remove_ki_model()).setToolTip(
            "Ein installiertes KI-Modell aus Ollama löschen (wie 'ollama rm'); gibt Speicherplatz frei")
        m.addAction("KI-Modelle vergleichen…", self.compare_ki).setToolTip(
            "Mehrere Modelle für das aktuelle Dokument fragen und neben den Werten der Maske vergleichen")
        m.addAction("KI fragen: Standard-Modelle…", lambda: self.choose_ki_default_models()).setToolTip(
            "Welche Modelle bei «KI fragen» von Anfang an angekreuzt sind")
        m.addAction("KI einrichten (passende Modelle für diesen PC)…", lambda: self.ki_setup()).setToolTip(
            "Prüft Grafikkarte, Arbeitsspeicher und Prozessor, schlägt passende Modelle vor (mit geschätzter Dauer "
            "pro Seite)\nund installiert auf Wunsch Ollama und die gewählten Modelle")
        m.addAction("PC-Ausstattung für KI (Modelle bei Google finden)…", lambda: self.hw_info()).setToolTip(
            "Zeigt Prozessor, Arbeitsspeicher, Grafikkarte, Platz und Ollama dieses PCs und macht daraus eine Frage "
            "für Google,\ndie 8 passende Modelle vorschlägt (2 schnell, 2 schnell+gut, 2 langsamer+besser, "
            "2 Qualität)")
        m.addAction("Modell-Bewertungen…", self.ki_ratings).setToolTip(
            "Gespeicherte Bewertungen: je Modell der Durchschnitt aus den letzten X")
        m.addSeparator()
        self.act_ki_logos = m.addAction("", self.toggle_ki_logos)
        self.act_ki_logos.setCheckable(True)
        self.act_ki_logos.setToolTip("Erkennen KI (Seitenbild) und Regeln denselben Lieferanten, wird das Logo "
                                     "sofort gelernt – auch ohne Ablegen.")
        m.addAction("Logos aus der Ablage lernen…", self.learn_logos_from_archive).setToolTip(
            "Bereits abgelegte PDFs: Ordnername = Lieferant. Lernt die Logos im Briefkopf (ohne KI).")
        m.addSeparator()
        self.act_ki_examples = m.addAction("", self.toggle_ki_examples)
        self.act_ki_examples.setCheckable(True)
        self.act_ki_examples.setToolTip("Abgelegte und gelernte Dokumente werden als Beispiele an die KI gegeben.\n"
                                        "So lernt sie aus deinen Korrekturen – ohne Training, sofort.")
        self.act_learn_filing = m.addAction("Beim Abhaken (Geprüft) lernen", self.toggle_learn_on_filing)
        self.act_learn_filing.setCheckable(True)
        self.act_learn_filing.setToolTip("Geprüfte Dokumente sofort lernen: Korrekturen wie mit 'Korrekturen "
                                         "lernen', Logo und KI-Beispiel")
        m.addAction("Beispiele löschen…", self.clear_ki_examples)
        m.addAction("Trainingsdaten exportieren…", self.export_ki_training).setToolTip(
            "Alle Beispiele als JSONL (Chat-Format) – zum echten Nachtrainieren (Feinabstimmung, z. B. Unsloth)")
        m.aboutToShow.connect(self._update_ki_menu)
        self._update_ki_menu()
        if self.session.ki.mode != "aus":
            from app.llm import tuning
            tuning.detect_in_background()

    def _update_ki_menu(self) -> None:
        from app.llm import examples
        st = self.session.settings
        self.act_ki_text.setText(f"Textmodell: {st.ollama_model}…")
        self.act_ki_vision.setText(f"Bildmodell: {st.ollama_vision_model or '(keins)'}…")
        if hasattr(self, "act_ki_timeout"):
            from app.llm import tuning
            cpu = tuning.cpu_only(st, detect=False)
            self.act_ki_timeout.setText(f"Zeitlimit pro Anfrage: {st.ollama_timeout} s"
                                        + (f" (ohne Grafikkarte: {tuning.timeout(st)} s)" if cpu and
                                           tuning.timeout(st) != st.ollama_timeout else "") + "…")
            self.act_ki_context.setText(f"Kontextlänge: {st.ollama_kontext}"
                                        + (f" (ohne Grafikkarte: {tuning.context(st)})" if cpu and
                                           tuning.context(st) != st.ollama_kontext else "") + "…")
        if hasattr(self, "ki_hw_actions"):
            from app.llm import tuning
            self.ki_hw_actions[tuning.mode(st)].setChecked(True)
            self.ki_hw_actions["auto"].setText(
                "Automatisch erkennen" + (f" – jetzt: {'Prozessor' if tuning.cpu_only(st, detect=False) else 'Grafikkarte'}"
                                          if tuning.mode(st) == "auto" else ""))
            self.act_ki_bg.setChecked(bool(getattr(st, "ki_hintergrund", True)))
        self.act_ki_examples.setChecked(bool(st.ki_beispiele))
        self.act_ki_examples.setText(f"Aus Korrekturen lernen (Beispiele: {len(examples.load())})")
        if hasattr(self, "act_learn_filing"):
            self.act_learn_filing.setChecked(bool(getattr(st, "lernen_beim_pruefen", True)))
        if hasattr(self, "act_ki_logos"):
            self.act_ki_logos.setChecked(bool(getattr(st, "ki_logos_lernen", True)))
            self.act_ki_logos.setText("Logos lernen, wenn KI-Bild und Regeln einig sind")

    def add_ki_model(self, name: str | None = None, wait: bool = False):
        """KI > Modell hinzufügen: Modell bei Ollama laden (im Hintergrund, mit Fortschritt)."""
        from PySide6.QtWidgets import QInputDialog, QProgressDialog
        from app.llm import ollama
        if name is None:
            name, ok = QInputDialog.getItem(
                self, "KI-Modell hinzufügen",
                "Name des Modells (aus ollama.com/library, z. B. qwen3.5:4b):", ollama.SUGGESTED, 0, True)
            if not ok:
                return None
        name = (name or "").strip()
        if not ollama.MODEL_NAME.match(name):
            self.warn("KI-Modell hinzufügen", f"Ungültiger Modellname: {name!r}")
            return None
        st = self.session.settings
        dlg = QProgressDialog(f"{name} wird geladen …", "Abbrechen", 0, 1000, self)
        dlg.setWindowTitle("KI-Modell hinzufügen")
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)

        class Pull(QThread):
            step = Signal(str, object, object)      # Bytes: als Python-Zahl - Qt-int endet bei 2.1 GB (Issue #8)
            result = Signal(bool, str)

            def run(job):
                ok, msg = ollama.pull_model(st, name, progress=lambda s, a, b: job.step.emit(s, a, b),
                                            cancelled=dlg.wasCanceled)
                job.result.emit(ok, msg)

        def step(status: str, done: int, total: int) -> None:
            if total:
                dlg.setValue(int(done * 1000 / total))
                dlg.setLabelText(f"{name}: {status}\n{done / 1e9:.2f} von {total / 1e9:.2f} GB")
            else:
                dlg.setLabelText(f"{name}: {status}")

        def finished(ok: bool, msg: str) -> None:
            dlg.close()
            self.say(("✔ " if ok else "⚠ ") + msg)
            if ok:
                self._update_ki_menu()
                self.say("Einstellen: KI › Textmodell / Bildmodell.")
            self._pull_result = (ok, msg)

        job = Pull(self)
        job.step.connect(step)
        job.result.connect(finished)
        self._pull_job = job
        self.say(f"KI-Modell wird geladen: {name}")
        job.start()
        if wait:
            job.wait()
            QApplication.processEvents()
        return job

    def remove_ki_model(self, name: str | None = None, confirm: bool = True) -> bool:
        """KI > Modell entfernen (ollama rm)."""
        from PySide6.QtWidgets import QInputDialog
        from app.llm import ollama
        st = self.session.settings
        if name is None:
            try:
                models = ollama.list_models(st)
            except ollama.OllamaUnavailable as e:
                self.warn("KI-Modell entfernen", str(e))
                return False
            if not models:
                self.say("Keine KI-Modelle installiert.")
                return False
            name, ok = QInputDialog.getItem(self, "KI-Modell entfernen", "Welches Modell löschen?", models, 0, False)
            if not ok:
                return False
        used = [w for w, m in (("Textmodell", st.ollama_model), ("Bildmodell", st.ollama_vision_model)) if m == name]
        if confirm:
            text = f"KI-Modell «{name}» aus Ollama löschen?"
            if used:
                text += f"\n\nEs ist als {' und '.join(used)} eingestellt – danach bitte ein anderes wählen."
            text += "\n\nNeu laden: KI › Modell hinzufügen."
            if QMessageBox.question(self, "KI-Modell entfernen", text) != QMessageBox.StandardButton.Yes:
                return False
        ok, msg = ollama.delete_model(st, name)
        self.say(("✔ " if ok else "⚠ ") + msg + (f" – war als {' und '.join(used)} eingestellt" if ok and used else ""))
        return ok

    @_guarded("KI einrichten")
    def ki_setup(self, show: bool = True):
        """KI > KI einrichten: Ausstattung pruefen, passende Modelle vorschlagen und installieren."""
        from app.gui.ki_setup_dialog import KiSetupDialog
        dlg = KiSetupDialog(self, settings=self.session.settings)
        remember_geometry(dlg, "ki_einrichten")
        if show:
            dlg.exec()
            self._update_ki_menu()
        return dlg

    @_guarded("PC-Ausstattung für KI")
    def hw_info(self, show: bool = True):
        import threading
        from app import hwinfo
        from app.gui.hwinfo_dialog import HwInfoDialog
        box: dict = {}

        def collect():
            try:
                box["info"] = hwinfo.collect(self.session.settings)
            except Exception as e:                   # noqa: BLE001 - im Fenster melden
                box["error"] = e
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:                                         # PowerShell/nvidia-smi brauchen einige Sekunden: Fenster bleibt
            t = threading.Thread(target=collect, daemon=True, name="pc-ausstattung")   # bedienbar
            t.start()
            while t.is_alive():
                QApplication.processEvents()
                t.join(0.05)
            if "error" in box:
                raise box["error"]
            dlg = HwInfoDialog(self, info=box["info"], settings=self.session.settings)
        finally:
            QApplication.restoreOverrideCursor()
        debuglog.log("PC-Ausstattung", uebersicht=dlg.summary.toPlainText())
        if show:
            dlg.exec()
        return dlg

    def choose_ki_default_models(self, models: list[str] | None = None) -> list[str] | None:
        """KI > KI fragen: Standard-Modelle (angekreuzt beim Oeffnen von 'KI fragen')."""
        from app.llm import ollama
        st = self.session.settings
        if models is None:
            try:
                names = ollama.list_models(st)
            except ollama.OllamaUnavailable as e:
                self.warn("KI fragen: Standard-Modelle", str(e))
                return None
            if not names:
                self.say("Keine KI-Modelle installiert (KI › Modell hinzufügen).")
                return None
            from app.gui.profile_io_dialog import _Choose
            dlg = _Choose(self, "KI fragen: Standard-Modelle",
                          "Diese Modelle sind bei «KI fragen» von Anfang an angekreuzt. Keines angekreuzt = wie bisher "
                          "die zuletzt gewählten.", names)
            have = set(getattr(st, "ki_fragen_standard", None) or [])
            if have:
                for k in range(dlg.list.count()):
                    it = dlg.list.item(k)
                    it.setCheckState(Qt.CheckState.Checked if it.data(Qt.ItemDataRole.UserRole) in have
                                     else Qt.CheckState.Unchecked)
            dlg.finish()
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            models = dlg.selected()
        self._save_setting(ki_fragen_standard=list(models))
        self.say("KI fragen – Standard-Modelle: " + (", ".join(models) if models else "keine (zuletzt gewählte)"))
        return list(models)

    def choose_ki_timeout(self, seconds: int | None = None) -> int | None:
        """KI > Zeitlimit pro Anfrage (Sekunden, 10 bis 3600)."""
        if seconds is None:
            from PySide6.QtWidgets import QInputDialog
            seconds, ok = QInputDialog.getInt(
                self, "KI-Zeitlimit", "So viele Sekunden höchstens auf eine Antwort der KI warten\n"
                "(pro Anfrage; die erste lädt das Modell und dauert länger):",
                int(self.session.settings.ollama_timeout or 120), 10, 3600, 10)
            if not ok:
                return None
        seconds = max(10, min(3600, int(seconds)))
        self._save_setting(ollama_timeout=seconds)
        self._update_ki_menu()
        self.say(f"KI-Zeitlimit: {seconds} s pro Anfrage.")
        return seconds

    def choose_ki_context(self, size: int | None = None) -> int | None:
        """KI > Kontextlaenge (num_ctx)."""
        if size is None:
            from PySide6.QtWidgets import QInputDialog
            size, ok = QInputDialog.getInt(
                self, "KI-Kontextlänge", "Kontextlänge (num_ctx), z. B. 8192, 16384, 32768:",
                int(self.session.settings.ollama_kontext or 16384), 2048, 131072, 2048)
            if not ok:
                return None
        size = max(2048, min(131072, int(size)))
        self._save_setting(ollama_kontext=size)
        self._update_ki_menu()
        self.say(f"KI-Kontextlänge: {size}.")
        return size

    def _save_setting(self, **kw) -> None:
        st = Settings.load()
        for k, v in kw.items():
            setattr(st, k, v)
            setattr(self.session.settings, k, v)
        st.save()

    def set_ki_hardware(self, mode: str) -> None:
        """KI > Rechner für KI: automatisch | nur Prozessor | Grafikkarte."""
        from app.llm import tuning
        self._save_setting(ki_rechner=mode)
        self.say("Rechner für KI: " + tuning.describe(self.session.settings))

    def toggle_ki_background(self) -> None:
        on = self.act_ki_bg.isChecked()
        self._save_setting(ki_hintergrund=on)
        self.say("KI im Hintergrund: Liste sofort zeigen, KI ergänzt danach." if on else
                 "KI fragt während des Erkennens (Liste erscheint erst danach).")

    def set_ki_mode(self, mode: str) -> None:
        from app import cli
        self._save_setting(ki_modus=mode)
        self._stop_ki_bg()
        self.session.ki = cli.KiState(mode)
        self.say({"aus": "KI aus.", "auto": "KI hilft, wenn die Erkennung unsicher ist.",
                  "immer": "KI wird bei jedem Dokument gefragt."}[mode])

    def choose_ki_model(self, kind: str) -> None:
        from app.llm.ollama import OllamaUnavailable, list_models
        st = self.session.settings
        try:
            models = list_models(st)
        except OllamaUnavailable as e:
            models = []
            self.say(str(e))
        cur = st.ollama_model if kind == "text" else st.ollama_vision_model
        missing = "  (nicht installiert)"
        items = ([] if kind == "text" else ["(keins)"]) + models
        if cur and cur not in items:
            items.insert(0, cur + missing)            # eingestellt, aber nicht vorhanden: deutlich markiert
        start = next((i for i, x in enumerate(items) if x in (cur, cur + missing)), 0)
        name, ok = QInputDialog.getItem(self, "KI-Modell", "Textmodell:" if kind == "text" else
                                        "Bildmodell (liest Seitenbilder und Logos):", items, start, True)
        if not ok:
            return
        name = "" if name == "(keins)" else name.removesuffix(missing).strip()
        if kind == "text" and name:
            self._save_setting(ollama_model=name)
        elif kind == "bild":
            self._save_setting(ollama_vision_model=name)
        self._update_ki_menu()

    def toggle_learn_on_filing(self) -> None:
        on = not getattr(self.session.settings, "lernen_beim_pruefen", True)
        self._save_setting(lernen_beim_pruefen=on)
        self._update_ki_menu()
        self.say("Geprüfte Dokumente werden " + ("sofort gelernt." if on else "nicht mehr automatisch gelernt."))

    def toggle_ki_logos(self) -> None:
        on = not getattr(self.session.settings, "ki_logos_lernen", True)
        self._save_setting(ki_logos_lernen=on)
        self._update_ki_menu()
        self.say("Logos aus KI-Übereinstimmung werden " + ("gelernt." if on else "nicht mehr gelernt."))

    def learn_logos_from_archive(self) -> dict:
        from PySide6.QtWidgets import QProgressDialog
        n, ok = QInputDialog.getInt(self, "Logos aus der Ablage lernen",
                                    "Neueste PDFs je Lieferanten-Ordner (erste Seite):", 5, 1, 50)
        if not ok:
            return {}
        self.begin(f"Logos aus der Ablage lernen ({n} PDFs je Lieferant)")
        dlg = QProgressDialog("Logos werden gelernt …", "Abbrechen", 0, 100, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)

        def progress(i, total, name):
            dlg.setMaximum(max(total, 1))
            dlg.setValue(i)
            dlg.setLabelText(f"{name} ({i + 1} von {total})")
            QApplication.processEvents()
            return not dlg.wasCanceled()
        res = self.session.learn_logos_from_archive(n, progress)
        dlg.close()
        self._update_undo()
        self.say(f"Logos aus der Ablage: {res['neu']} neu gelernt bei {res['lieferanten']} von {res['ordner']} "
                 f"Lieferanten ({res['dateien']} PDFs angeschaut)" + (" – abgebrochen." if res["abgebrochen"]
                                                                       else ". Rückgängig mit Strg+Z."))
        return res

    def ki_ratings(self) -> None:
        from app.gui.ki_compare import RatingsDialog
        dlg = RatingsDialog(self)
        remember_geometry(dlg, "ki_bewertungen")
        dlg.exec()

    def test_ki(self) -> None:
        from app.llm.ollama import OllamaUnavailable, list_models
        st = self.session.settings
        self.begin("KI-Verbindung testen")
        try:
            models = list_models(st)
        except OllamaUnavailable as e:
            self.warn("KI", f"{e}\n\nOllama installieren: https://ollama.com – danach "
                                f"'ollama pull {st.ollama_model}'.")
            return
        from app.llm.ollama import hidden_text
        lines = [f"Ollama läuft ({len(models)} Modelle installiert)."] + ([hidden_text()] if hidden_text() else [])
        for label, m in (("Textmodell", st.ollama_model), ("Bildmodell", st.ollama_vision_model)):
            if not m:
                lines.append(f"{label}: keins eingestellt")
            elif any(x == m or x.split(":")[0] == m.split(":")[0] for x in models):
                lines.append(f"{label} {m}: installiert ✓")
            else:
                lines.append(f"{label} {m}: fehlt – installieren mit 'ollama pull {m}'")
        from app.llm import tuning
        from app.llm.ollama import processor_info
        lines.append("Rechner für KI: " + tuning.describe(st))
        info = processor_info(st)
        if info:
            lines.append("Gerade geladen: " + info)
        self.inform("KI", "\n".join(lines))

    def toggle_ki_examples(self) -> None:
        self._save_setting(ki_beispiele=self.act_ki_examples.isChecked())

    def clear_ki_examples(self) -> None:
        from app.llm import examples
        n = len(examples.load())
        if n and QMessageBox.question(self, "KI-Beispiele", f"{n} gemerkte Beispiele löschen?") \
                == QMessageBox.StandardButton.Yes:
            examples.clear()
            self.say(f"{n} KI-Beispiele gelöscht.")

    def export_ki_training(self) -> None:
        from app.llm import examples
        start = str(Path(self._last_folder("daten") or Path.home()) / "ki_trainingsdaten.jsonl")
        path, _ = QFileDialog.getSaveFileName(self, "KI-Trainingsdaten exportieren – wohin?", start, "JSONL (*.jsonl)")
        if not path:
            return
        self._remember_folder("daten", Path(path).parent)
        n = examples.export_training(Path(path), self.session.category_names(), self.session.doctype_names())
        self.say(f"{n} Trainingsbeispiele gespeichert: {path}")

    def ask_ki(self) -> None:
        """Knopf 'KI fragen': gewaehlte Modelle (mit Bild / nur Text / beides) fragen, Werte je Feld uebernehmen.

        Modelle und Variante vom letzten Mal; der Vergleich startet sofort."""
        row = self.current()
        if row < 0 or self.session.docs[row].filed:
            return
        self._open_ki_dialog(row, autostart=True)

    def compare_ki(self) -> None:
        """Menue: KI-Modelle vergleichen (wie 'KI fragen', startet erst auf Knopfdruck)."""
        row = self.current()
        if row < 0:
            self.say("Zuerst ein Dokument in der Liste wählen.")
            return
        self._open_ki_dialog(row, autostart=False)

    def _open_ki_dialog(self, row: int, autostart: bool) -> None:
        st = self.session.settings
        models = ", ".join(st.ki_fragen_modelle or [m for m in (st.ollama_vision_model, st.ollama_model) if m][:1])
        self.begin(f"KI {'fragen' if autostart else 'vergleichen'}: {self.session.docs[row].label}"
                   + (f" ({models})" if autostart and models else ""))
        t0 = time.time()
        dlg = self._make_compare_dialog(row, autostart)
        remember_geometry(dlg, "ki_vergleich")
        debuglog.log("KI fragen: Fenster aufgebaut", sekunden=round(time.time() - t0, 3))
        uid = self.session.docs[row].uid

        def use(kind: str, name: str) -> None:
            self._save_setting(**({"ollama_model": name} if kind == "text" else {"ollama_vision_model": name}))
            self._update_ki_menu()
            self.say(f"{name} ist jetzt {'Text' if kind == 'text' else 'Bild'}modell.")
        dlg.useModel.connect(use)
        dlg.applyValues.connect(lambda vals, uid=uid: self.apply_ki_values(uid, vals))
        dlg.exec()

    def _make_compare_dialog(self, row: int, autostart: bool = False):
        from app.gui.ki_compare import KiCompareDialog
        return KiCompareDialog(self.session, row, self, autostart=autostart)

    @_timed_method("KI-Werte übernehmen")
    def apply_ki_values(self, uid: int, vals: dict) -> None:
        """Von der KI gewaehlte Werte in die Maske (ein Rueckgaengig-Schritt je Feld)."""
        row = next((i for i, d in enumerate(self.session.docs) if d.uid == uid), -1)
        if row < 0 or not vals:
            return
        order = ["Empfaenger", "Lieferant", "Typ", "Leistungsart", "Leistung", "Zusatz", "Nummer", "Datum",
                 "Leistungsdatum", "Betrag", "Waehrung"]
        done = {}
        for key in order:
            if key in vals:
                if key == "Leistungsart" and vals[key] not in self.session.categories:
                    continue
                self.session.set_value(row, key, vals[key])
                done[key] = vals[key]
        self._say_learned()
        self.model.refresh()
        self.table.selectRow(row)
        self.show_doc(row)
        self._update_undo()
        self.say("KI-Vorschlag übernommen: " + ", ".join(f"{k} = {v}" for k, v in done.items()))

    def _ask_new_category(self, name: str) -> str:
        """Neue Leistungsart eingetippt: 'neu', 'leistung' (als Leistung uebernehmen) oder '' (abbrechen)."""
        box = QMessageBox(QMessageBox.Icon.Question, "Neue Leistungsart?",
                          f"«{name}» ist keine bekannte Leistungsart.\n\nLeistungsarten sind wenige, feste "
                          "Budget-Rubriken (Strom, Krankenkasse, Auto …). Was genau gemeint ist, gehört meist ins "
                          "Feld 'Leistung'.", parent=self)
        b_svc = box.addButton("Als Leistung übernehmen", QMessageBox.ButtonRole.AcceptRole)
        b_new = box.addButton("Neue Leistungsart anlegen", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_svc)
        box.exec()
        return {b_svc: "leistung", b_new: "neu"}.get(box.clickedButton(), "")

    def _say_learned(self) -> None:
        for line in self.session.learned:
            self.say(line)
        if self.session.learned:
            self._refresh_choices()
        self.session.learned.clear()
        if self.session.auto_learned:
            self.say("Gelernt: " + "; ".join(self.session.auto_learned[:4])
                     + (f" (+{len(self.session.auto_learned) - 4} weitere)" if len(self.session.auto_learned) > 4
                        else ""))
            self.session.auto_learned.clear()

    def open_lists(self, tab: str = "lieferanten", name: str = "") -> bool:
        from app.gui.lists_dialog import ListsDialog
        roots = [Path(r.ablage) for r in self.session.profile.empfaenger if r.ablage]
        dlg = ListsDialog(roots, parent=self)
        remember_geometry(dlg, "listen")
        dlg.open_at(tab, name)
        self.session.checkpoint("Listen bearbeiten")     # Stand davor: Rueckgaengig moeglich
        if dlg.exec() != QDialog.DialogCode.Accepted:
            self.session.undo_stack.pop()
            return False
        self.say("Listen gespeichert – Auswahllisten aktualisiert.")
        self.lists_saved()
        return True

    def reset_learned(self) -> None:
        dlg = self._make_reset_dialog()
        remember_geometry(dlg, "zuruecksetzen")
        self.session.checkpoint("Gelerntes zurücksetzen")     # Strg+Z stellt den Stand davor her
        res = dlg.exec()
        if res == QDialog.DialogCode.Accepted and dlg.chosen():
            if QMessageBox.question(self, "Gelerntes zurücksetzen", "Wirklich löschen?\n\n"
                                    + "\n".join(f"• {c.text()}" for k, c in dlg.checks.items() if c.isChecked())
                                    + f"\n\nLieferant: {dlg.supplier.currentText()}") != \
                    QMessageBox.StandardButton.Yes:
                self.session.undo_stack.pop()
                return
            self.begin("Gelerntes zurücksetzen")
            self.say(dlg.run())
        elif res == 2:                                     # Sicherung zurueckgespielt
            self.say(dlg.result_msg)
        else:
            self.session.undo_stack.pop()
            return
        self.lists_saved()

    def _make_reset_dialog(self):
        from app.gui.reset_dialog import ResetDialog
        return ResetDialog(self.session.known_folders(), self)

    def lists_saved(self, ask: bool = True) -> None:
        """Nach geaenderten Listen/Regeln: neu laden, Auswahl aktualisieren, Neu-Erkennen anbieten."""
        self.__dict__.pop("_explain_cache", None)
        self.session.reload_lists()
        self._refresh_choices()
        self.model.refresh()
        untouched = sum(1 for d in self.session.docs if not d.filed and not d.changed())
        if untouched and (not ask or QMessageBox.question(
                self, "Regeln geändert", f"{untouched} offene Dokumente ohne eigene Korrekturen mit den geänderten "
                "Regeln neu erkennen?") == QMessageBox.StandardButton.Yes):
            n, total, stopped = self.reanalyze_with_progress(untouched)
            self.model.refresh()
            self.say(f"{n} Dokumente mit den geänderten Regeln neu erkannt."
                     + (f" Abgebrochen – {total - n} unverändert." if stopped else ""))
        row = self.current()
        if row >= 0:
            self.show_doc(row)
        self._update_undo()
        if self._explain is not None and self._explain.isVisible():
            self.explain_current()

    def reanalyze_with_progress(self, total: int) -> tuple[int, int, bool]:
        """Neu erkennen mit Fortschritt (Balken in der Statuszeile und Fenster mit 'Abbrechen')."""
        from PySide6.QtWidgets import QProgressDialog
        self.begin(f"Neu erkennen mit geänderten Regeln: {total} Dokument(e)")
        dlg = QProgressDialog("Dokumente werden neu erkannt …", "Abbrechen", 0, max(total, 1), self)
        dlg.setWindowTitle("Neu erkennen")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(400)                      # kurze Laeufe ohne Fenster
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(0)
        self.progress.show()
        self.lbl_progress.show()
        stopped = False

        def step(k: int, n: int, label: str) -> bool:
            nonlocal stopped
            dlg.setMaximum(max(n, 1))
            dlg.setValue(k)
            dlg.setLabelText(f"{k + 1} von {n}: {label}")
            self.progress.setRange(0, max(n, 1))
            self.progress.setValue(k)
            self.lbl_progress.setText(f"Neu erkennen {k + 1}/{n}")
            QApplication.processEvents()
            stopped = dlg.wasCanceled()
            return not stopped
        try:
            n = self.session.reanalyze_untouched(checkpoint=False, progress=step)
        finally:
            dlg.close()
            self.progress.hide()
            self.lbl_progress.hide()
        return n, total, stopped

    _explain = None

    @_timed_method("Erklärung berechnen")
    def explain_items(self, row: int):
        """Erklaerung der Werte (gemerkt, solange Dokument, Werte und Listen gleich bleiben - wird bei jeder
        Auswahl fuer die Tooltips gebraucht und dauert bei langen Dokumenten ueber 0.5 s)."""
        from app.explain import explain
        d = self.session.docs[row]
        key = (id(d), id(d.row), getattr(d.row, "loaded", True), tuple(sorted(d.values.items())), tuple(sorted(d.detected.items())),
               id(self.session.doctypes), id(self.session.categories))
        cache = self.__dict__.setdefault("_explain_cache", {})
        hit = cache.get(id(d))
        if hit is not None and hit[0] == key:
            return hit[1]
        items = explain(d.row, d.values, d.detected, self.session.doctypes, self.session.categories)
        if len(cache) > 200:
            cache.clear()
        cache[id(d)] = (key, items)
        return items

    def explain_current(self) -> None:
        from app.gui.explain_dialog import ExplainDialog
        self.__dict__.pop("_explain_cache", None)      # Dialog geoeffnet: immer frisch (Regeln evtl. geaendert)
        row = self.current()
        if row < 0:
            return
        if self._explain is None:
            self._explain = ExplainDialog(self)
            remember_geometry(self._explain, "erklaerung")
            self._explain.openList.connect(lambda tab, name: self.open_lists(tab, name))
            self._explain.openProfiles.connect(self.manage_profiles)
            self._explain.aboutToChange.connect(lambda label: self.session.checkpoint(label))
            self._explain.rulesChanged.connect(lambda: self.lists_saved())
            self._explain.reanalyze.connect(self._explain_reanalyze)
        d = self.session.docs[row]
        self._explain.show_items(f"Dokument {row + 1}: {d.label}", self.explain_items(row),
                                 d.values.get("Lieferant", ""))
        self._explain.show()
        self._explain.raise_()

    def _explain_reanalyze(self) -> None:
        row = self.current()
        if row < 0:
            return
        d = self.session.docs[row]
        if d.changed() and QMessageBox.question(
                self, "Neu erkennen", "Eigene Korrekturen dieses Dokuments gehen verloren (Rückgängig möglich). "
                "Weiter?") != QMessageBox.StandardButton.Yes:
            return
        self.reanalyze()
        self.explain_current()

    def learn_corrections(self) -> None:
        row = self.current()
        if row < 0:
            return
        msgs = self.session.learn_doc(row)
        self.say("Gelernt:\n  " + "\n  ".join(msgs))
        self._fill_choices()
        self.show_doc(row)

    def reanalyze(self) -> None:
        row = self.current()
        if row >= 0:
            label = self.session.docs[row].label
            self.begin(f"Neu erkennen: {label}")
            self.session.reanalyze(row)
            self.say(f"Neu erkannt: {label} (Korrekturen verworfen, Strg+Z holt sie zurück)")
            self.model.refresh()
            self.table.selectRow(row)
            self.show_doc(row)

    # ------------------------------------------------------------ Ablegen / Rueckgaengig
    @_guarded("Ablegen")
    @_timed_method("Ablegen")
    def file_checked(self, confirm_delete: bool = True) -> None:
        self._commit_pending()
        n = sum(1 for d in self.session.docs if d.checked and not d.filed)
        c = self.session.hidden_count()
        dels = c["loeschen_dateien"] + c["loeschen_seiten"]
        if not n and not c["loeschen_dateien"]:
            self.say("Nichts abzulegen: Dokumente zuerst abhaken (✓ oder Strg+Enter)."
                     + (f" ({c['loeschen_seiten']} Seite(n) zum Löschen vorgemerkt – sie werden gelöscht, sobald "
                        "die übrigen Dokumente ihrer Datei abgelegt sind.)" if c["loeschen_seiten"] else ""))
            return
        if dels and confirm_delete:
            text = "Beim Ablegen wird auch gelöscht:\n"
            if c["loeschen_dateien"]:
                text += f"\n• {c['loeschen_dateien']} Datei(en) – in den Papierkorb (Netzlaufwerk: _Geloescht)"
            if c["loeschen_seiten"]:
                text += (f"\n• {c['loeschen_seiten']} Seite(n) – beim Archivieren aus dem Original genommen und "
                         "daneben als eigene PDF abgelegt (Name sagt, zu welchem Dokument sie gehörten)")
            text += "\n\nRückgängig (Strg+Z) holt alles zurück. Fortfahren?"
            if QMessageBox.question(self, "Ablegen und löschen", text) != QMessageBox.StandardButton.Yes:
                return
        self.begin(f"Ablegen: {n} Dokument(e)" + (f", {dels} Löschung(en)" if dels else ""))
        sel = self.current()
        sel_doc = self.session.docs[sel] if 0 <= sel < len(self.session.docs) else None
        before = {d.uid for d in self.session.docs if d.status == "Fehler"}
        self.session.release_hooks = [self._docs.close]   # Vorschau gibt Dateien frei (Archivieren)
        msgs = self.session.file()
        self.say("\n".join(msgs))
        failed = [d for d in self.session.docs if d.status == "Fehler" and (d.uid not in before or d.checked)]
        if failed:
            self._show_file_errors(failed)
        for line in self.session.learned:
            self.say("Gelernt: " + line)
        self.session.learned.clear()
        self._say_learned()
        self._fill_choices()
        self.model.refresh()
        self._update_title()
        self.save_state()
        row = self.current()
        if row >= 0:
            self.show_doc(row)
        debuglog.log("Nach dem Ablegen", abgelegte_ausblenden=getattr(self.session.settings, "abgelegte_ausblenden",
                                                                      True),
                     abgelegt_in_liste=sum(1 for d in self.session.docs if d.filed),
                     erkennen_laeuft=bool(self.thread and self.thread.isRunning()))
        if not getattr(self.session.settings, "abgelegte_ausblenden", True):
            if any(d.filed for d in self.session.docs):
                self.say("ℹ Abgelegte Dokumente bleiben in der Liste, weil der Haken «Abgelegte ausblenden» "
                         "(Werkzeugleiste) aus ist.")
        else:
            if sel_doc is not None and sel_doc.filed:           # gewaehltes abgelegt: das naechste offene
                later = [d for d in self.session.docs[sel + 1:] if not d.filed]
                sel_doc = later[0] if later else None
            self._drop_filed(sel_doc, sel)

    def _show_file_errors(self, failed: list) -> None:
        """Nicht abgelegte Dokumente: betroffener Ordner, Grund und wo man es korrigiert."""
        lines = []
        for d in failed[:12]:
            folder = d.root.joinpath(*d.target.folder) if d.root and d.target else None
            rec = d.values.get("Empfaenger") or "?"
            msg = d.message or ""
            if "keine Ablage" in msg:
                hint = (f"Für Empfänger '{rec}' ist keine Ablage eingestellt → Datei › Profile verwalten › "
                        f"Profil '{self.session.profile.name}' › Empfänger '{rec}' › Ablage.")
            elif "gibt es nicht" in msg:
                hint = (f"Ordner anlegen oder Pfad ändern → Datei › Profile verwalten › Profil "
                        f"'{self.session.profile.name}' › Empfänger '{rec}' › Ablage.")
            elif "Permission" in msg or "Zugriff" in msg or "denied" in msg.lower():
                hint = "Keine Schreibrechte im Ordner → Berechtigung prüfen oder eine andere Ablage wählen."
            else:
                hint = ("Ordner erreichbar? (Netzlaufwerk verbunden, Pfad richtig) → sonst unter Datei › Profile "
                        "verwalten die Ablage ändern.")
            lines.append(f"• {d.label}\n   Ordner: {folder or d.root or '(keiner)'}\n   Grund: {msg}\n   {hint}")
        more = f"\n… und {len(failed) - 12} weitere" if len(failed) > 12 else ""
        self.warn("Nicht abgelegt",
                            f"{len(failed)} Dokument(e) konnten nicht gespeichert werden:\n\n"
                            + "\n\n".join(lines) + more)

    def _ask(self, kind: str, path: Path) -> str:
        if kind == "gesperrt":
            r = QMessageBox.question(
                self, "Datei geöffnet",
                f"Die Datei ist in einem anderen Programm geöffnet:\n{path}\n\nBitte dort schliessen "
                "(hast du etwas geändert, fragt das Programm beim Schliessen, ob gespeichert werden soll).\n\n"
                "Nochmals versuchen?",
                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Ignore)
            return "w" if r == QMessageBox.StandardButton.Retry else "s"
        if kind == "veraendert":
            r = QMessageBox.question(self, "Datei verändert",
                                     f"Die Datei wurde seit dem Ablegen verändert:\n{path}\n\nTrotzdem löschen? "
                                     "Die Änderungen gehen verloren.")
            return "j" if r == QMessageBox.StandardButton.Yes else "n"
        return ""

    @_guarded("Rückgängig")
    def undo(self) -> None:
        """Letzte Aktion rueckgaengig (Werte, Abhaken, Zusammenfuehren, Trennen, Verschieben, Positionen,
        Lernen, Ablegen)."""
        s = self.session
        if not s.undo_stack:
            self.say("Nichts rückgängig zu machen.")
            return
        top = s.undo_stack[-1]
        if top["kind"] == "ablage" and QMessageBox.question(
                self, "Rückgängig", "Letztes Ablegen rückgängig machen? Abgelegte Dateien werden gelöscht und "
                                    "die Originale aus dem Archiv zurückgeholt.") != QMessageBox.StandardButton.Yes:
            return
        row, page = self.current(), max(self.page_index, 0)
        self.say("\n".join(s.undo(ask=self._ask)))
        self.model.refresh()
        self._start = []
        self.rebuild_preview()
        if s.docs:
            row = min(max(row, 0), len(s.docs) - 1)
            self.table.selectRow(row)
            self.show_doc(row)
            self.goto_page(min(page, len(s.docs[row].pages) - 1))
            self._load_positions(force=True)
        else:
            self.show_doc(-1)
        self._fill_choices()
        self._update_title()

    def _update_undo(self) -> None:
        label = self.session.undo_label()
        self.act_undo.setEnabled(bool(label))
        self.act_undo.setToolTip(f"Rückgängig: {label} (Strg+Z)" if label else "Nichts rückgängig zu machen")
        if hasattr(self, "act_reread"):
            self._update_reread()

    # ------------------------------------------------------------ Fenster merken
    @staticmethod
    def _layout_path():
        from app.settings import data_dir
        return data_dir() / "fenster.json"

    MIN_PANE = 60                                    # kleinste Groesse eines Bereichs (Pixel)

    def _resizable_panes(self, list_w, mid, box) -> None:
        """Alle Bereiche lassen sich mit der Maus in der Groesse anpassen: gut sichtbare Trenngriffe (auch unter
        Windows), kein Wegschnappen auf 0 und kleine Mindestgroessen - die Inhalte scrollen, wenn es eng wird."""
        for sp in (self.split, self.right, self.central):
            sp.setChildrenCollapsible(False)
            sp.setHandleWidth(7)
            sp.setOpaqueResize(True)
            sp.setStyleSheet("QSplitter::handle { background: #d6d6d6; }"
                             "QSplitter::handle:hover { background: #8ab4f8; }"
                             "QSplitter::handle:pressed { background: #5a8de0; }")
            for i in range(sp.count()):
                sp.handle(i).setToolTip("Ziehen: Grösse anpassen") if i else None
        for wd in (list_w, mid, self.right):
            wd.setMinimumWidth(150)
        self.tabs.setMinimumSize(150, self.MIN_PANE)
        box.setMinimumSize(150, self.MIN_PANE)
        self.all_grid.setMinimumHeight(20)
        split_min = 120
        self.split.setMinimumHeight(split_min)

    def reset_layout(self) -> None:
        """Hilfe > Fensteraufteilung zuruecksetzen."""
        w, h = max(self.width(), 600), max(self.height(), 400)
        self.split.setSizes([int(w * 0.30), int(w * 0.36), int(w * 0.34)])
        self.right.setSizes([int(h * 0.65), int(h * 0.35)])
        self.central.setSizes([h - 110, 80])
        self.say("Fensteraufteilung zurückgesetzt.")

    def save_layout(self) -> None:
        import json
        try:
            old = json.loads(self._layout_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        data = {"dialoge": old.get("dialoge", {}) if isinstance(old, dict) else {},
                "geometrie": bytes(self.saveGeometry().toBase64()).decode("ascii"),
                "spalten": self.split.sizes(), "rechts": self.right.sizes(), "unten": self.central.sizes(),
                "liste": [self.table.columnWidth(c) for c in range(len(COLUMNS))]}
        try:
            self._layout_path().write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    def restore_layout(self) -> None:
        """Groesse/Position wie beim letzten Mal; zu gross oder ausserhalb des Bildschirms -> anpassen."""
        import json
        from PySide6.QtCore import QByteArray
        try:
            data = json.loads(self._layout_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if data.get("geometrie"):
            self.restoreGeometry(QByteArray.fromBase64(data["geometrie"].encode("ascii")))
        else:
            self._default_layout()
        self._pending_sizes = [(w, data[key]) for key, w in
                               (("spalten", self.split), ("rechts", self.right), ("unten", self.central))
                               if isinstance(data.get(key), list) and len(data[key]) == w.count()
                               and all(isinstance(v, int) and v >= 30 for v in data[key])]
        for c, width in enumerate(data.get("liste", [])[:len(COLUMNS)]):
            if isinstance(width, int) and width > 10:
                self.table.setColumnWidth(c, width)
        self.fit_to_screen()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        # Aufteilung erst setzen, wenn das Fenster seine Groesse hat (sonst verteilt Qt neu)
        for w, sizes in getattr(self, "_pending_sizes", []):
            w.setSizes(sizes)
        self._pending_sizes = []

    def _default_layout(self) -> None:
        """Erster Start: Fenster passend zum Bildschirm (auch 1024x768), Aufteilung im Verhaeltnis."""
        from PySide6.QtGui import QGuiApplication
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        w = min(1500, int(avail.width() * 0.96))
        h = min(950, int(avail.height() * 0.92))
        self.resize(w, h)
        self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)
        self._pending_sizes = [(self.split, [int(w * 0.30), int(w * 0.36), int(w * 0.34)]),
                               (self.central, [h - 110, 80])]

    def fit_to_screen(self) -> None:
        from PySide6.QtGui import QGuiApplication
        screens = QGuiApplication.screens()
        if not screens:
            return
        geo = self.frameGeometry()
        screen = next((s for s in screens if s.availableGeometry().intersects(geo)), None) \
            or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        if self.isMaximized():
            return
        w, h = min(self.width(), avail.width() - 20), min(self.height(), avail.height() - 40)
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
        geo = self.frameGeometry()
        # linke obere Ecke (Titelleiste) immer sichtbar
        x = max(avail.x(), min(geo.x(), avail.right() - geo.width() + 1))
        y = max(avail.y(), min(geo.y(), avail.bottom() - geo.height() + 1))
        if (x, y) != (geo.x(), geo.y()):
            self.move(x, y)

    def closeEvent(self, e) -> None:
        if not getattr(self, "_closing_asked", False):
            if not self._ask_file_on_close():
                e.ignore()
                return
            self._closing_asked = True
        self.save_layout()
        self._stop_ki_bg()                           # laufende KI-Anfrage nicht abwarten (daemon)
        if self.thread and self.thread.isRunning():
            self.thread.cancel()
            self.thread.wait(5000)
        if not (self.thread and self.thread.isRunning()):
            self.save_state()                        # erkannte Liste: beim naechsten Oeffnen ohne Einlesen
        loader = getattr(self, "_row_loader", None)
        if loader is not None:
            loader.finish()
            loader.wait(3000)
        for t in self._old_threads:
            t.wait(5000)
        if self.build_proc is not None:              # laufendes Bauen beenden
            self.build_proc.kill()
            self.build_proc.waitForFinished(3000)
        self.preloader.stop()
        self.preloader.wait(5000)
        self._docs.close()
        super().closeEvent(e)


ICON = Path(__file__).resolve().parent / "assets" / "icon.png"
APP_ID = "Rechnungs-Sortierer.App"


def app_icon():
    """Symbol der App (Fenster, Taskleiste, Alt+Tab)."""
    from PySide6.QtGui import QIcon
    return QIcon(str(ICON)) if ICON.exists() else QIcon()


def set_taskbar_identity() -> bool:
    """Windows: eigene App-Kennung, damit die Taskleiste das App-Symbol zeigt und die Fenster gruppiert -
    sonst erscheint beim Start mit python.exe das Python-Symbol. Andere Systeme: nichts zu tun."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        return True
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Rechnungs-Sortierer (Oberfläche)")
    ap.add_argument("--profil")
    ap.add_argument("--ablage", help="andere Ablage nur für diese Sitzung")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--ohne-start", action="store_true", help="beim Start nicht automatisch erkennen")
    ap.add_argument("--ki-einrichten", action="store_true",
                    help="nur das Fenster 'KI einrichten' zeigen (Setup): Ausstattung pruefen, Modelle vorschlagen")
    ap.add_argument("--modelle-liste", metavar="DATEI", help="mit --ki-einrichten: diese Modelle vorschlagen")
    args = ap.parse_args(argv)
    set_taskbar_identity()                 # vor dem ersten Fenster: eigenes Symbol in der Taskleiste
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Rechnungs-Sortierer")
    app.setApplicationDisplayName("Rechnungs-Sortierer")
    app.setWindowIcon(app_icon())
    apply_theme(app)
    _install_error_handler()
    if args.ki_einrichten:
        debuglog.init_from_settings()
        from app.gui.ki_setup_dialog import run_standalone
        return run_standalone(args.modelle_liste)
    from app.gui.hangwatch import HangWatch
    debuglog.init_from_settings()
    watch = HangWatch().start()              # haengt der Start oder spaeter die Oberflaeche: haenger.log
    from app import datadir, defaults, shared
    first = [m for m in (datadir.adopt_previous(), defaults.apply_first_start(), shared.first_start_import())
             if m]                                                         # neue Installation / neuer Speicherort
    try:
        w = MainWindow(profile=args.profil, use_ocr=not args.no_ocr, ablage=args.ablage)
    except KeyError:
        QMessageBox.critical(None, "Profil", f"Profil '{args.profil or Settings.load().aktives_profil}' gibt es nicht.")
        return 2
    w.attach_hangwatch(watch)
    for m in first:
        w.say(m)
    w.act_debug.setChecked(debuglog.enabled())
    w.show()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(1500, w._first_start_check)      # neuer Rechner: fehlt Tesseract/Ollama? -> Hinweis
    QTimer.singleShot(4000, w.auto_update_check)       # einmal am Tag: neue Version auf GitHub?
    QTimer.singleShot(6000, w.auto_cleanup_logs)       # einmal am Tag: alte Protokolle aufraeumen
    w.check_packages()                     # nach einem Update: neue Pakete nachinstallieren
    if not args.ohne_start:
        w.autostart()
    return app.exec()


def _install_error_handler() -> None:
    """Unerwartete Fehler in fehler.log schreiben und anzeigen (pythonw hat kein Konsolenfenster)."""
    import traceback
    from datetime import datetime
    from app.settings import data_dir

    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log = data_dir() / "fehler.log"
        try:
            from app import logs
            logs.append(log, f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}")
        except Exception:
            pass
        QMessageBox.critical(None, "Fehler", f"{exc_type.__name__}: {exc}\n\nDetails stehen in:\n{log}")
    sys.excepthook = hook
