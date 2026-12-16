"""Hauptfenster: Dokumentliste (Reihenfolge der Verarbeitung) | Seitenvorschau | Angaben / Positionen.

Start:  python -m app.gui
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QStyledItemDelegate,
                               QTableView, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from app.gui.pageview import PageView
from app.gui.positions import PositionsPanel
from app.pdf.reader import PdfProblem
from app.profiles import load_profiles
from app.session import FIELDS, Doc, Session, normalize_value
from app.settings import Settings

COLUMNS = ["✓", "Datei / Seiten", "Empfänger", "Typ", "Lieferant", "Datum", "Leistung", "Betrag", "Ziel", "Status"]
VALUE_COL = {2: "Empfaenger", 3: "Typ", 4: "Lieferant", 5: "Datum", 6: "Leistung", 7: "Betrag"}
LABELS = {"Empfaenger": "Empfänger", "Waehrung": "Währung"}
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

    def __init__(self, session: Session):
        super().__init__()
        self.s = session

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.s.docs)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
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
        g, prev = 0, None
        for d in self.s.docs[:row + 1]:
            pdf = d.parts[0].pdf
            if prev is not None and pdf != prev:
                g += 1
            prev = pdf
        return g % 2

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
            self.s.set_value(index.row(), EDIT_COLS[index.column()], str(value))
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.s.docs) - 1, len(COLUMNS) - 1))
            self.valueEdited.emit(index.row())
            return True
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0:
            d = self.s.docs[index.row()]
            if d.filed:
                return False
            d.checked = Qt.CheckState(value) == Qt.CheckState.Checked
            self.dataChanged.emit(index, index)
            self.checkedChanged.emit()
            return True
        return False

    def refresh(self) -> None:
        self.beginResetModel()
        self.endResetModel()

    def append(self, docs: list) -> None:
        """Neue Dokumente anhaengen, ohne die Auswahl zu verlieren (waehrend des Erkennens)."""
        old = len(self.s.docs)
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
        items = {"Empfaenger": s.recipients(), "Typ": list(s.doctypes), "Lieferant": s.known_folders()}.get(key)
        if items is None:
            return super().createEditor(parent, option, index)
        cb = QComboBox(parent)
        cb.addItems(items)
        cb.setEditable(key == "Lieferant")              # neuer Lieferant = neuer Ordner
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
class AnalyzeThread(QThread):
    fileDone = Signal(list, int, int, str)
    fileFailed = Signal(str, str)

    def __init__(self, session: Session, pdfs: list[Path]):
        super().__init__()
        self.session, self.pdfs, self.stop = session, pdfs, False

    def run(self) -> None:
        for k, pdf in enumerate(self.pdfs, 1):
            if self.stop:
                break
            try:
                docs = self.session.analyze_pdf(pdf)
                self.fileDone.emit(docs, k, len(self.pdfs), pdf.name)
            except PdfProblem as e:
                self.fileFailed.emit(pdf.name, str(e))
            except Exception as e:  # eine kaputte Datei darf den Lauf nicht beenden
                self.fileFailed.emit(pdf.name, f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------- Hauptfenster
class MainWindow(QMainWindow):
    def __init__(self, profile: str | None = None, use_ocr: bool = True, ablage: str | None = None):
        super().__init__()
        self.setWindowTitle("Rechnungs-Sortierer")
        self.resize(1500, 900)
        self.use_ocr, self.ablage = use_ocr, ablage
        self.thread: AnalyzeThread | None = None
        self.page_index = 0                     # Seite innerhalb des aktuellen Dokuments
        self.session = Session(profile=profile, use_ocr=use_ocr, ablage=ablage)
        self.model = DocModel(self.session)
        self._build()
        self._load_profile_combo()
        self._update_title()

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
        self.chk_xml = QCheckBox("XML neben PDF speichern")
        self.chk_xml.setToolTip("Beim Ablegen die erkannten/geänderten Angaben als .xml neben das PDF schreiben")
        self.chk_xml.setChecked(bool(self.session.settings.metadaten_xml))
        tb.addWidget(self.chk_xml)
        self.lbl_input = QLabel()
        tb.addWidget(self.lbl_input)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)

        # Liste
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(False)                   # Reihenfolge = Verarbeitung (nach Namen)
        self.table.setItemDelegate(ListDelegate(self))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for c, w in enumerate((28, 170, 110, 90, 140, 80, 140, 70, 260, 90)):
            self.table.setColumnWidth(c, w)

        # Vorschau
        self.view = PageView()
        self.lbl_page = QLabel()
        self.btn_prev = QPushButton("◀")
        self.btn_next = QPushButton("▶")
        self.btn_zin = QPushButton("+")
        self.btn_zout = QPushButton("−")
        self.btn_fit = QPushButton("Breite")
        nav = QHBoxLayout()
        for w in (self.btn_prev, self.lbl_page, self.btn_next):
            nav.addWidget(w)
        nav.addStretch(1)
        for w in (self.btn_zout, self.btn_zin, self.btn_fit):
            w.setMaximumWidth(60)
            nav.addWidget(w)
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addLayout(nav)
        ml.addWidget(self.view, 1)

        # Angaben
        form_w = QWidget()
        form = QFormLayout(form_w)
        self.inputs: dict[str, QWidget] = {}
        self.pick_buttons: dict[str, QToolButton] = {}
        self.pick_key: str | None = None
        for key in FIELDS:
            if key in ("Empfaenger", "Lieferant", "Typ", "Leistungsart"):
                w = QComboBox()
                w.setEditable(key in ("Lieferant", "Leistungsart"))
                w.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                if w.isEditable():
                    w.lineEdit().editingFinished.connect(lambda k=key: self._edited(k))
                w.activated.connect(lambda _=0, k=key: self._edited(k))
            else:
                w = QLineEdit()
                w.editingFinished.connect(lambda k=key: self._edited(k))
            self.inputs[key] = w
            pick = QToolButton()
            pick.setText("aus PDF")
            pick.setToolTip("Wert im PDF markieren: Knopf drücken, dann Bereich in der Vorschau aufziehen "
                            "(Esc = abbrechen)")
            pick.setCheckable(True)
            pick.clicked.connect(lambda on, k=key: self.start_pick(k) if on else self.stop_pick())
            self.pick_buttons[key] = pick
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(w, 1)
            rl.addWidget(pick)
            form.addRow(LABELS.get(key, key), row_w)
        self.lbl_target = QLabel()
        self.lbl_target.setWordWrap(True)
        self.lbl_target.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setStyleSheet("color: #555")
        form.addRow("Ablage", self.lbl_target)
        form.addRow("", self.lbl_info)
        self.btn_ok = QPushButton("✓ Geprüft – nächstes  (Strg+Enter)")
        self.btn_merge = QPushButton("Mit vorherigem zusammenführen")
        self.btn_split = QPushButton("Ab angezeigter Seite trennen")
        self.btn_again = QPushButton("Neu erkennen")
        for b in (self.btn_ok, self.btn_merge, self.btn_split, self.btn_again):
            form.addRow(b)

        self.positions = PositionsPanel(self.session.settings, self.use_ocr)
        self.tabs = QTabWidget()
        self.tabs.addTab(form_w, "Angaben")
        self.tabs.addTab(self.positions, "Positionen")

        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(mid)
        split.addWidget(self.tabs)
        split.setSizes([620, 520, 380])
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        central = QSplitter(Qt.Orientation.Vertical)
        central.addWidget(split)
        central.addWidget(self.log)
        central.setSizes([780, 110])
        self.setCentralWidget(central)

        # Verbindungen
        self.act_open.triggered.connect(self.choose_folder)
        self.act_run.triggered.connect(self.run)
        self.act_file.triggered.connect(self.file_checked)
        self.act_undo.triggered.connect(self.undo)
        self.cb_profile.activated.connect(self._profile_changed)
        self.table.selectionModel().currentRowChanged.connect(lambda cur, _prev: self.show_doc(cur.row()))
        self.btn_prev.clicked.connect(lambda: self.goto_page(self.page_index - 1))
        self.btn_next.clicked.connect(lambda: self.goto_page(self.page_index + 1))
        self.btn_zin.clicked.connect(lambda: self.view.zoom(1.2))
        self.btn_zout.clicked.connect(lambda: self.view.zoom(1 / 1.2))
        self.btn_fit.clicked.connect(self.view.fit_width)
        self.btn_ok.clicked.connect(self.check_and_next)
        self.btn_merge.clicked.connect(self.merge)
        self.btn_split.clicked.connect(self.split_here)
        self.btn_again.clicked.connect(self.reanalyze)
        self.model.checkedChanged.connect(self._update_title)
        self.tabs.currentChanged.connect(lambda _: self._sync_table_overlay())
        self.positions.tableChanged.connect(self._sync_table_overlay)
        self.positions.modeChanged.connect(self.view.set_mode)
        self.positions.message.connect(self.say)
        self.view.areaChanged.connect(self.positions.set_area)
        self.view.picked.connect(self._picked)
        self.positions.tableChanged.connect(self._remember_table)
        self.model.valueEdited.connect(self._list_edited)
        self.chk_xml.toggled.connect(self._xml_toggled)
        QShortcut(QKeySequence("Escape"), self, activated=self.stop_pick)
        self.view.boundsChanged.connect(self.positions.set_bounds)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.check_and_next)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self.check_and_next)
        QShortcut(QKeySequence("PgDown"), self, activated=lambda: self.goto_page(self.page_index + 1))
        QShortcut(QKeySequence("PgUp"), self, activated=lambda: self.goto_page(self.page_index - 1))

    # ------------------------------------------------------------ Wert aus dem PDF markieren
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

    def stop_pick(self) -> None:
        self.pick_key = None
        for b in self.pick_buttons.values():
            b.setChecked(False)
        if self.view.mode == "pick":
            self.view.set_mode("none")
        self.statusBar().clearMessage()

    def _picked(self, rect: tuple) -> None:
        key, row = self.pick_key, self.current()
        if not key or row < 0:
            return
        from app.pdf.tables import group_lines
        pdf, no = self.session.docs[row].pages[self.page_index]
        x0, y0, x1, y1 = rect
        words = [w for w in self.positions.words_for(pdf, no)
                 if (w.x0 + w.x1) / 2 >= x0 and (w.x0 + w.x1) / 2 <= x1 and w.yc >= y0 and w.yc <= y1]
        text = " ".join(" ".join(w.text for w in ln) for ln in group_lines(words))
        if not text:
            self.say("Im markierten Bereich wurde kein Text gefunden (bei Scans: Texterkennung nötig).")
            return
        value = normalize_value(key, text)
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

    def _remember_table(self) -> None:
        row, t = self.current(), self.positions.table
        if row >= 0 and t is not None and self.positions._loaded:
            self.session.docs[row].tables[self.positions._loaded] = t

    def _list_edited(self, row: int) -> None:
        self._update_title()
        if row == self.current():
            self.show_doc(row)

    def _xml_toggled(self, on: bool) -> None:
        st = Settings.load()
        st.metadaten_xml = on
        st.save()
        self.session.settings.metadaten_xml = on
        self.say("XML-Dateien werden beim Ablegen " + ("mitgespeichert." if on else "nicht mehr gespeichert."))

    def _load_profile_combo(self) -> None:
        self.cb_profile.clear()
        names = list(load_profiles(self.session.settings))
        self.cb_profile.addItems(names or ["(ohne Profil)"])
        if self.session.profile.name in names:
            self.cb_profile.setCurrentText(self.session.profile.name)
        self.cb_profile.setEnabled(len(names) > 1)
        self._fill_choices()
        self.lbl_input.setText(f"  Eingang: {self.session.input_dir or '(nicht gesetzt)'}")

    def _fill_choices(self) -> None:
        s = self.session
        for key, items in (("Empfaenger", s.recipients()), ("Lieferant", s.known_folders()),
                           ("Typ", list(s.doctypes)), ("Leistungsart", [""] + list(s.categories))):
            cb: QComboBox = self.inputs[key]
            cb.clear()
            cb.addItems(items)

    def _profile_changed(self) -> None:
        name = self.cb_profile.currentText()
        if self.session.docs and QMessageBox.question(
                self, "Profil wechseln", "Die aktuelle Liste wird geleert. Weiter?") != QMessageBox.StandardButton.Yes:
            self.cb_profile.setCurrentText(self.session.profile.name)
            return
        self.session = Session(profile=name, use_ocr=self.use_ocr, ablage=self.ablage)
        self.model.s = self.session
        self.model.refresh()
        self._load_profile_combo()
        self.show_doc(-1)

    # ------------------------------------------------------------ Meldungen
    def say(self, text: str) -> None:
        self.log.appendPlainText(text)
        self.statusBar().showMessage(text.splitlines()[0] if text else "", 8000)

    def _update_title(self) -> None:
        docs = self.session.docs
        n_chk = sum(1 for d in docs if d.checked and not d.filed)
        n_filed = sum(1 for d in docs if d.filed)
        prof = self.session.profile.name or "ohne Profil"
        self.setWindowTitle(f"Rechnungs-Sortierer – {prof} – {len(docs)} Dokumente, "
                            f"{n_chk} abgehakt, {n_filed} abgelegt")
        self.act_file.setText(f"Abgehakte ablegen ({n_chk})")

    # ------------------------------------------------------------ Erkennen
    def choose_folder(self) -> None:
        start = str(self.session.input_dir or "")
        d = QFileDialog.getExistingDirectory(self, "Eingangsordner wählen", start)
        if d:
            self.session.input_dir = Path(d)
            self.lbl_input.setText(f"  Eingang: {d}")

    def run(self, wait: bool = False) -> None:
        if self.thread and self.thread.isRunning():
            self.thread.stop = True
            return
        if not self.session.input_dir:
            self.choose_folder()
            if not self.session.input_dir:
                return
        unfiled = [d for d in self.session.docs if not d.filed]
        if unfiled and not wait and QMessageBox.question(
                self, "Neu erkennen", f"{len(unfiled)} nicht abgelegte Dokumente und Korrekturen gehen verloren. "
                                      "Weiter?") != QMessageBox.StandardButton.Yes:
            return
        s = self.session
        s.docs.clear()
        s.pages.clear()
        s.errors.clear()
        self.model.refresh()
        pdfs = s.collect(s.input_dir)
        if not pdfs:
            self.say(f"Keine PDFs in {s.input_dir}")
            return
        self.lbl_input.setText(f"  Eingang: {s.input_dir}")
        self.say(f"Erkenne {len(pdfs)} Datei(en) aus {s.input_dir} (Reihenfolge nach Dateinamen)…")
        self.progress.setRange(0, len(pdfs))
        self.progress.setValue(0)
        self.progress.show()
        self.act_run.setText("Abbrechen")
        self.thread = AnalyzeThread(s, pdfs)
        self.thread.fileDone.connect(self._file_done)
        self.thread.fileFailed.connect(lambda name, err: self.say(f"FEHLER {name}: {err}"))
        self.thread.finished.connect(self._run_finished)
        self.thread.start()
        if wait:                       # fuer Tests: synchron
            self.thread.wait()
            QApplication.processEvents()

    def autostart(self) -> None:
        """Beim Start: Eingang des Profils gleich erkennen, falls dort PDFs liegen."""
        from PySide6.QtCore import QTimer
        d = self.session.input_dir
        if d and d.is_dir() and self.session.collect(d):
            QTimer.singleShot(200, self.run)
        elif d and d.is_dir():
            self.say(f"Keine PDFs im Eingang {d}.")
        else:
            self.say("Kein Eingangsordner eingestellt - 'Ordner wählen…' und dann 'Erkennen', oder dauerhaft: "
                     "python -m app.cli --profil NAME --einstellen eingang=\"C:\\...\"")

    def _file_done(self, docs: list, k: int, n: int, name: str) -> None:
        first = len(self.session.docs) == 0
        self.model.append(docs)
        self.progress.setValue(k)
        self.statusBar().showMessage(f"{k}/{n}: {name}")
        if first and self.session.docs:
            self.table.selectRow(0)
        self._update_title()

    def _run_finished(self) -> None:
        self.progress.hide()
        self.act_run.setText("Erkennen")
        n = len(self.session.docs)
        unsure = sum(1 for d in self.session.docs if d.unsure())
        self.say(f"Fertig: {n} Dokumente, davon {unsure} mit gelb markierten Feldern zum Prüfen.")
        if self.session.ki.calls:
            self.say(f"KI-Anfragen: {self.session.ki.calls}")

    # ------------------------------------------------------------ Dokument anzeigen
    def current(self) -> int:
        idx = self.table.currentIndex()
        return idx.row() if idx.isValid() else -1

    def show_doc(self, row: int) -> None:
        self.page_index = 0
        if row < 0 or row >= len(self.session.docs):
            self.view.set_page(None)
            for w in self.inputs.values():
                w.setEnabled(False)
            self.lbl_target.setText("")
            self.lbl_info.setText("")
            self.positions.load(None, 1, "")
            return
        d = self.session.docs[row]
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
            unsure = key in d.unsure()
            w.setStyleSheet("background: #fff4c2; color: #000" if unsure else "")
            w.setToolTip(self._alternatives(d, key))
        self._show_target(d)
        for b in (self.btn_merge, self.btn_split, self.btn_again, self.btn_ok):
            b.setEnabled(not d.filed)
        self.btn_merge.setEnabled(not d.filed and row > 0 and not self.session.docs[row - 1].filed)
        self.goto_page(0)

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
        t = d.target
        if d.filed:
            self.lbl_target.setText(f"{d.status}: {d.path or ''}")
        elif t:
            new = (" <span style='color:#b36b00'>(neuer Ordner: " + "\\".join(t.new_folders) + ")</span>"
                   if t.new_folders else "")
            self.lbl_target.setText(f"{self.session.target_text(d)}{new}")
        info = []
        if d.unsure():
            info.append("Gelb = bitte prüfen.")
        if d.changed():
            info.append("Geändert: " + ", ".join(LABELS.get(k, k) for k in d.changed()))
        if d.message:
            info.append(d.message)
        self.lbl_info.setText(" ".join(info))

    def goto_page(self, k: int) -> None:
        row = self.current()
        if row < 0:
            return
        d = self.session.docs[row]
        pages = d.pages
        k = max(0, min(k, len(pages) - 1))
        self.page_index = k
        pdf, no = pages[k]
        self.view.set_page(pdf, no)
        self.lbl_page.setText(f"Seite {k + 1}/{len(pages)}  ·  {pdf.name} S.{no}")
        self.btn_prev.setEnabled(k > 0)
        self.btn_next.setEnabled(k < len(pages) - 1)
        self.btn_split.setEnabled(not d.filed and k > 0)
        self.positions.load(pdf, no, d.values.get("Lieferant", ""))

    def _sync_table_overlay(self) -> None:
        t = self.positions.table
        on = self.tabs.currentWidget() is self.positions
        self.view.set_table(t.area if t else None, t.bounds if t else [], visible=on)
        if not on:
            self.positions.btn_area.setChecked(False)
            self.positions.btn_cols.setChecked(False)

    # ------------------------------------------------------------ Bearbeiten
    def _edited(self, key: str) -> None:
        row = self.current()
        if row < 0:
            return
        w = self.inputs[key]
        val = w.currentText() if isinstance(w, QComboBox) else w.text()
        d = self.session.docs[row]
        if d.values.get(key, "") == val.strip():
            return
        self.session.set_value(row, key, val)
        self.model.refresh()
        self.table.selectRow(row)
        self._show_target(d)
        if key == "Lieferant":
            self.positions.set_supplier(d.values.get("Lieferant", ""))

    def check_and_next(self) -> None:
        row = self.current()
        if row < 0:
            return
        d = self.session.docs[row]
        if not d.filed:
            d.checked = True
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
        self.table.selectRow(row - 1)
        self.show_doc(row - 1)
        self.say("Zusammengeführt.")

    def split_here(self) -> None:
        row = self.current()
        try:
            self.session.split(row, self.page_index)
        except ValueError as e:
            self.say(str(e))
            return
        self.model.refresh()
        self.table.selectRow(row + 1)
        self.show_doc(row + 1)
        self.say("Getrennt; der hintere Teil wurde neu erkannt.")

    def reanalyze(self) -> None:
        row = self.current()
        if row >= 0:
            self.session.reanalyze(row)
            self.model.refresh()
            self.table.selectRow(row)
            self.show_doc(row)

    # ------------------------------------------------------------ Ablegen / Rueckgaengig
    def file_checked(self) -> None:
        n = sum(1 for d in self.session.docs if d.checked and not d.filed)
        if not n:
            self.say("Nichts abzulegen: Dokumente zuerst abhaken (✓ oder Strg+Enter).")
            return
        msgs = self.session.file()
        self.say("\n".join(msgs))
        for line in self.session.learned:
            self.say("Gelernt: " + line)
        self.session.learned.clear()
        self._fill_choices()
        self.model.refresh()
        self._update_title()
        row = self.current()
        if row >= 0:
            self.show_doc(row)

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

    def undo(self) -> None:
        if not self.session.last_protocol:
            self.say("In dieser Sitzung wurde noch nichts abgelegt.")
            return
        if QMessageBox.question(self, "Rückgängig", "Letztes Ablegen rückgängig machen?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.say("\n".join(self.session.undo_last(ask=self._ask)))
        self.model.refresh()
        self._update_title()

    def closeEvent(self, e) -> None:
        if self.thread and self.thread.isRunning():
            self.thread.stop = True
            self.thread.wait(5000)
        super().closeEvent(e)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Rechnungs-Sortierer (Oberfläche)")
    ap.add_argument("--profil")
    ap.add_argument("--ablage", help="andere Ablage nur für diese Sitzung")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--ohne-start", action="store_true", help="beim Start nicht automatisch erkennen")
    args = ap.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app)
    _install_error_handler()
    try:
        w = MainWindow(profile=args.profil, use_ocr=not args.no_ocr, ablage=args.ablage)
    except KeyError:
        QMessageBox.critical(None, "Profil", f"Profil '{args.profil or Settings.load().aktives_profil}' gibt es nicht.")
        return 2
    w.show()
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
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}")
        except OSError:
            pass
        QMessageBox.critical(None, "Fehler", f"{exc_type.__name__}: {exc}\n\nDetails stehen in:\n{log}")
    sys.excepthook = hook
