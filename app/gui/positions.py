"""Reiter 'Positionen': Tabelle der aktuellen Seite erkennen, anpassen, kopieren, als Vorlage merken."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QMenu, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.pdf.tables import (ROLES, Table, auto_table, auto_tables, carry_layout, delete_template, extract_table,
                            load_templates, page_words, save_template, table_for)


def _edit(label: str):
    """Bearbeitung durch den Benutzer: vorher 'beforeEdit' melden (fuer Rueckgaengig), nur einmal je Aktion."""
    def deco(fn):
        def wrapper(self, *a, **k):
            if self._edit_depth == 0:
                self.beforeEdit.emit(label)
            self._edit_depth += 1
            try:
                return fn(self, *a, **k)
            finally:
                self._edit_depth -= 1
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


class PositionsPanel(QWidget):
    """Arbeitet mit der PageView zusammen: Bereich/Linien dort, Ergebnis hier im Raster."""

    tableChanged = Signal()           # Bereich/Grenzen fuer die Vorschau neu zeichnen
    modeChanged = Signal(str)         # 'none' | 'area' | 'columns'
    message = Signal(str)
    beforeEdit = Signal(str)          # vor jeder Aenderung durch den Benutzer (Rueckgaengig)

    def __init__(self, settings, use_ocr: bool = True, parent=None, words_provider=None):
        super().__init__(parent)
        self.settings, self.use_ocr = settings, use_ocr
        self.words_provider = words_provider          # Session.words_for (gemeinsamer Zwischenspeicher)
        self.words: list = []
        self.tables: list[Table] = []                  # alle Tabellen der Seite (z. B. Uebersicht + Buchungen)
        self.cur = -1                                  # gerade bearbeitete Tabelle
        self.manual = False                            # Tabellen von Hand hinzugefuegt/entfernt
        self._adding = False
        self.supplier = ""
        self._cache: dict[tuple[Path, int], list] = {}
        self._loaded: tuple[Path, int] | None = None
        self._edit_depth = 0

        self.source = QLabel("")
        self.btn_auto = QPushButton("Automatisch")
        self.btn_auto.setToolTip("Tabelle automatisch erkennen (verwirft Anpassungen dieser Seite)")
        self.btn_area = QPushButton("Bereich")
        self.btn_area.setToolTip("Tabellenbereich in der Vorschau aufziehen")
        self.btn_area.setCheckable(True)
        self.cb_table = QComboBox()
        self.cb_table.setToolTip("Mehrere Tabellen auf der Seite (z. B. Übersicht und Buchungen): hier wählen "
                                 "oder in der Vorschau in die Tabelle klicken")
        self.cb_table.activated.connect(self.select)
        self.btn_add_table = QPushButton("+ Tabelle")
        self.btn_add_table.setToolTip("Weitere Tabelle auf dieser Seite: Bereich in der Vorschau aufziehen")
        self.btn_add_table.clicked.connect(self.add_table)
        self.btn_del_table = QPushButton("Tabelle entfernen")
        self.btn_del_table.setToolTip("Gewählte Tabelle verwerfen (z. B. Fusszeile oder Übersicht, die keine "
                                      "Positionen enthält)")
        self.btn_del_table.clicked.connect(lambda: self.delete_table())
        self.btn_cols = QPushButton("Spalten")
        self.btn_cols.setCheckable(True)
        self.btn_cols.setToolTip("Spaltenlinien setzen: einfacher Klick in den Bereich = neue Linie.\n"
                                 "Auch ohne diesen Knopf: rote Linie ziehen = verschieben, Doppelklick = neue Linie,\n"
                                 "Linie aus dem Bereich ziehen oder Rechtsklick = löschen.\n"
                                 "Linien rasten zwischen Wörtern ein (Umschalt gedrückt = frei).")
        self.chk_head = QCheckBox("Kopfzeile")
        self.chk_head.setToolTip("Die obersten Zeilen ohne Werte sind Spaltenköpfe")
        self.chk_head.setChecked(True)
        self.chk_out_head = QCheckBox("Kopf mitkopieren")
        self.chk_out_head.setChecked(True)
        self.btn_copy = QPushButton("Kopieren")
        self.btn_copy.setToolTip("Tabulator-getrennt in die Zwischenablage (in Excel einfuegen)")
        self.btn_save = QPushButton("Vorlage merken")
        self.btn_save.setMinimumWidth(60)
        self.btn_del = QPushButton("Vorlage löschen")
        self.btn_del.setMinimumWidth(60)
        self.grid = QTableWidget()
        self.grid.setAlternatingRowColors(True)
        self.grid.itemChanged.connect(self._cell_edited)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._row_menu)
        hh = self.grid.horizontalHeader()
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._col_menu)
        hh.setSectionsMovable(True)                    # Spalten per Drag & Drop umstellen
        hh.setToolTip("Spaltenkopf ziehen = Reihenfolge ändern · Rechtsklick = Spalte einfügen, umbenennen, "
                      "zusammenführen, ignorieren")
        hh.sectionMoved.connect(self._column_moved)
        self.btn_add_col = QPushButton("+ Spalte")
        self.btn_add_col.setToolTip("Leere Spalte am Ende einfügen (Rechtsklick auf einen Spaltenkopf: an "
                                    "bestimmter Stelle)")
        self.btn_add_col.clicked.connect(lambda: self.insert_column(len(self.table.header) if self.table else 0))
        self.cb_anchor = QComboBox()
        self.cb_anchor.setToolTip("Woran erkennt man, dass eine neue Position beginnt? (mehrzeilige Positionen)")
        self.cb_anchor.activated.connect(self._anchor_chosen)
        self._filling = False

        top = QHBoxLayout()
        for w in (self.btn_auto, self.btn_area, self.btn_cols):
            top.addWidget(w)
        top.addStretch(1)
        tabs_row = QHBoxLayout()
        tabs_row.addWidget(self.cb_table, 1)
        tabs_row.addWidget(self.btn_add_table)
        tabs_row.addWidget(self.btn_del_table)
        mid = QHBoxLayout()
        mid.addWidget(self.chk_head)
        mid.addWidget(self.chk_out_head)
        mid.addStretch(1)
        mid.addWidget(self.btn_add_col)
        anc = QHBoxLayout()
        anc.addWidget(QLabel("Neue Position beginnt bei:"))
        anc.addWidget(self.cb_anchor, 1)
        bottom = QHBoxLayout()
        for w in (self.btn_copy, self.btn_save, self.btn_del):
            bottom.addWidget(w)
        bottom.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(tabs_row)
        lay.addLayout(mid)
        lay.addLayout(anc)
        lay.addWidget(self.source)
        lay.addWidget(self.grid, 1)
        lay.addLayout(bottom)
        hint = QLabel("Rote Linien in der Vorschau ziehen = Spalten anpassen (Doppelklick: neu, Rechtsklick: "
                      "löschen) · Rechtsklick im Raster: Zeile/Spalte bearbeiten")
        hint.setToolTip("Rolle je Spalte in der ersten Rasterzeile wählen ('ignorieren' wird nicht kopiert).\n"
                        "Rechtsklick auf eine Zeile: löschen, zusammenführen, einfügen, teilen.\n"
                        "Rechtsklick auf einen Spaltenkopf: Spalte einfügen, umbenennen, zusammenführen.\n"
                        "Spaltenkopf ziehen: Reihenfolge ändern. Zellen per Doppelklick ändern.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666")
        lay.addWidget(hint)

        self.btn_auto.clicked.connect(self.auto)
        self.btn_area.toggled.connect(lambda on: self._mode("area" if on else "none"))
        self.btn_cols.toggled.connect(lambda on: self._mode("columns" if on else "none"))
        self.chk_head.toggled.connect(lambda _: self._reextract())
        self.btn_copy.clicked.connect(self.copy)
        self.btn_save.clicked.connect(self.save)
        self.btn_del.clicked.connect(self.delete)

    # ------------------------------------------------------------ Laden
    # ------------------------------------------------------------ mehrere Tabellen
    @property
    def table(self) -> Table | None:
        return self.tables[self.cur] if 0 <= self.cur < len(self.tables) else None

    @table.setter
    def table(self, t: Table | None) -> None:
        if t is None:                                  # gewaehlte Tabelle entfernen
            if 0 <= self.cur < len(self.tables):
                del self.tables[self.cur]
            self.cur = min(self.cur, len(self.tables) - 1)
        elif 0 <= self.cur < len(self.tables):
            self.tables[self.cur] = t
        else:
            self.tables.append(t)
            self.cur = len(self.tables) - 1

    def _set_tables(self, tables) -> None:
        if tables is None:
            tables = []
        elif isinstance(tables, Table):
            tables = [tables]
        self.tables = list(tables)
        # Standard: die Tabelle mit den meisten echten Positionen (Zeilen mit Datum oder Pos.-Nr. und Betrag),
        # bei Kontoauszuegen also die Buchungen statt der Uebersicht
        import re as _re

        def score(t: Table) -> tuple:
            pos = sum(1 for r in t.rows if any(_re.search(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b|^\d{1,3}$", c) for c in r)
                      and any(_re.search(r"\d[.,]\d{2}\b", c) for c in r))
            return pos, len(t.rows)
        self.cur = max(range(len(self.tables)), key=lambda i: score(self.tables[i])) if self.tables else -1

    def select(self, idx: int) -> None:
        if 0 <= idx < len(self.tables) and idx != self.cur:
            self.cur = idx
            self._show()

    def add_table(self) -> None:
        """Weitere Tabelle: Bereich in der Vorschau aufziehen."""
        self._adding = True
        self.btn_area.setChecked(True)
        self.message.emit("Weitere Tabelle: Bereich in der Vorschau aufziehen.")

    @_edit("Tabelle entfernen")
    def delete_table(self) -> None:
        if self.table is None:
            return
        self.table = None
        self.manual = True
        self._show()

    def show_table(self, pdf: Path, page_no: int, supplier: str, table) -> None:
        """Gespeicherte (von Hand bearbeitete) Tabelle(n) eines Dokuments anzeigen (Liste, Tabelle oder None)."""
        self.set_supplier(supplier)
        self._loaded = (pdf, page_no)
        self.words = self.words_for(pdf, page_no)
        cur = self.cur
        self._set_tables(table)
        if isinstance(table, list) and 0 <= cur < len(self.tables):
            self.cur = cur
        self.manual = isinstance(table, list)
        self._show()

    def words_for(self, pdf: Path, page_no: int) -> list:
        if self.words_provider:
            return self.words_provider(pdf, page_no)
        key = (pdf, page_no)
        if key not in self._cache:
            self._cache[key] = page_words(pdf, page_no, self.settings, self.use_ocr)
        return self._cache[key]

    def set_supplier(self, supplier: str) -> None:
        """Lieferant geaendert: nur Vorlagen-Knoepfe anpassen, die Tabelle bleibt wie eingestellt."""
        self.supplier = supplier or ""
        self.btn_save.setText("Vorlage merken")
        self.btn_save.setToolTip(f"Spalten, Rollen und Reihenfolge für {self.supplier or 'den Lieferanten'} merken "
                                 "- gilt dann für dessen nächste Rechnungen")
        self.btn_save.setEnabled(bool(self.supplier))
        self.btn_del.setEnabled(bool(self.supplier) and self.supplier in load_templates())

    def load(self, pdf: Path | None, page_no: int, supplier: str, force: bool = False) -> None:
        self.set_supplier(supplier)
        if not force and pdf is not None and self._loaded == (pdf, page_no):
            return                         # gleiche Seite: eigene Einstellungen behalten
        self._loaded = (pdf, page_no) if pdf is not None else None
        self.manual = False
        if pdf is None:
            self.words = []
            self._set_tables([])
        else:
            from app.pdf.tables import tables_for
            self.words = self.words_for(pdf, page_no)
            self._set_tables(tables_for(self.words, self.supplier))
        self._show()

    @_edit("Positionen automatisch")
    def auto(self) -> None:
        self._set_tables(auto_tables(self.words))
        self.manual = False
        self._show()

    # ------------------------------------------------------------ Aenderungen aus der Vorschau
    @_edit("Tabellenbereich")
    def set_area(self, area: tuple) -> None:
        self._warn_rows()
        if self._adding or self.table is None:          # neue (weitere) Tabelle
            self._adding = False
            t = extract_table(self.words, area, header=self.chk_head.isChecked())
            t.source = "von Hand"
            self.tables.append(t)
            self.tables.sort(key=lambda x: x.area[1])
            self.cur = self.tables.index(t)
            self.manual = True
            self.btn_area.setChecked(False)
            self._show()
            return
        bounds = self.table.bounds if self.table else None
        if bounds is not None:
            bounds = [b for b in bounds if area[0] < b < area[2]]
        anchor = self.table.anchor if self.table else None
        old = self.table
        self.table = carry_layout(old, extract_table(self.words, area, bounds, header=self.chk_head.isChecked(),
                                                     anchor=anchor))
        self.table.source = "von Hand"
        self.btn_area.setChecked(False)
        self._show()

    def _warn_rows(self) -> None:
        if getattr(self, "_rows_edited", False):
            self._rows_edited = False
            self.message.emit("Hinweis: Zeilen wurden aus dem PDF neu gelesen - Zeilenkorrekturen bitte erst "
                              "nach den Spalten machen.")

    @_edit("Spaltengrenzen")
    def set_bounds(self, bounds: list[float]) -> None:
        if not self.table:
            return
        self._warn_rows()
        anchor = self.table.anchor
        if anchor is not None and anchor > len(bounds):
            anchor = None
        old = self.table
        self.table = carry_layout(old, extract_table(self.words, old.area, bounds, header=self.chk_head.isChecked(),
                                                     anchor=anchor))
        self.table.source = "von Hand"
        self._show()

    def _reextract(self) -> None:
        if self.table:
            self.set_bounds(self.table.bounds)

    def _mode(self, mode: str) -> None:
        if mode == "area":
            self.btn_cols.setChecked(False)
        elif mode == "columns":
            self.btn_area.setChecked(False)
        self.modeChanged.emit(mode if (self.btn_area.isChecked() or self.btn_cols.isChecked()) else "none")

    # ------------------------------------------------------------ Anzeige
    def _fill_tables_combo(self) -> None:
        self.cb_table.blockSignals(True)
        self.cb_table.clear()
        for i, t in enumerate(self.tables, 1):
            head = " · ".join(h for h in t.header if h)[:40]
            self.cb_table.addItem(f"Tabelle {i}: {len(t.rows)} Zeilen" + (f" – {head}" if head else ""))
        if not self.tables:
            self.cb_table.addItem("keine Tabelle")
        self.cb_table.setCurrentIndex(max(self.cur, 0))
        self.cb_table.setEnabled(len(self.tables) > 1)
        self.cb_table.blockSignals(False)
        self.btn_del_table.setEnabled(self.table is not None)

    def _show(self) -> None:
        self._fill_tables_combo()
        self._filling = True
        try:
            self._fill()
        finally:
            self._filling = False
        self.tableChanged.emit()

    def _fill(self) -> None:
        t = self.table
        self.grid.clear()
        if not t:
            self.grid.setRowCount(0)
            self.grid.setColumnCount(0)
            self.source.setText("Keine Tabelle erkannt - 'Bereich aufziehen' und Spalten setzen.")
            return
        n = len(t.header)
        t.roles = (t.roles + [""] * n)[:n]
        self.cb_anchor.clear()
        self.cb_anchor.addItems(["automatisch", "jede Zeile ist eine Position"]
                                + [f"Spalte {k + 1}: {h or ''}" for k, h in enumerate(t.header)])
        self.cb_anchor.setCurrentIndex(0 if t.anchor is None else 1 if t.anchor < 0 else t.anchor + 2)
        self.source.setText(f"{len(t.rows)} Zeilen, {n} Spalten · Quelle: {t.source}")
        order = t.display_order()                    # Rasterspalte j zeigt Tabellenspalte order[j]
        self._order = order
        manual = set(t.manual_columns())
        hh = self.grid.horizontalHeader()
        hh.blockSignals(True)
        self.grid.setColumnCount(n)
        for j in range(n):                            # Ziehen vom letzten Mal zuruecksetzen
            if hh.visualIndex(j) != j:
                hh.moveSection(hh.visualIndex(j), j)
        hh.blockSignals(False)
        self.grid.setRowCount(len(t.rows) + 1)
        self.grid.setHorizontalHeaderLabels([(t.header[k] or f"Spalte {k + 1}") + (" ✎" if k in manual else "")
                                             for k in order])
        self.grid.setVerticalHeaderLabels(["Rolle"] + [str(i) for i in range(1, len(t.rows) + 1)])
        for j, k in enumerate(order):
            cb = QComboBox()
            cb.addItems([r or "(Kopf behalten)" for r in ROLES])
            cb.setCurrentIndex(ROLES.index(t.roles[k]) if t.roles[k] in ROLES else 0)
            cb.currentIndexChanged.connect(lambda idx, k=k: self._set_role(k, idx))
            self.grid.setCellWidget(0, j, cb)
        for i, r in enumerate(t.rows, 1):
            for j, k in enumerate(order):
                it = QTableWidgetItem(r[k] if k < len(r) else "")
                if t.roles[k] == "ignorieren":
                    f = QFont()
                    f.setStrikeOut(True)
                    it.setFont(f)
                self.grid.setItem(i, j, it)
        self.grid.resizeColumnsToContents()
        for j in range(n):
            self.grid.setColumnWidth(j, min(max(self.grid.columnWidth(j), 90), 260))

    def _cell_edited(self, it) -> None:
        """Korrektur im Raster sofort in die Tabelle uebernehmen (gilt fuer Kopieren und XML)."""
        if self._filling or not self.table or it.row() < 1:
            return
        self.beforeEdit.emit("Zelle ändern")
        k = self._col(it.column())
        r = self.table.rows[it.row() - 1]
        while len(r) <= k:
            r.append("")
        r[k] = it.text()
        self.table.source = "von Hand"
        self.tableChanged.emit()

    # ------------------------------------------------------------ Zeilen und Spalten korrigieren
    def _col(self, j: int) -> int:
        """Rasterspalte -> Spalte der Tabelle."""
        order = getattr(self, "_order", None) or list(range(len(self.table.header)))
        return order[j] if 0 <= j < len(order) else j

    @_edit("Spalte einfügen")
    def insert_column(self, at: int, name: str = "") -> None:
        """Leere Spalte an Anzeige-Position at einfuegen (z. B. fuer Kostenstelle, Notiz)."""
        if not self.table:
            return
        if not name:
            from PySide6.QtWidgets import QInputDialog
            name, ok = QInputDialog.getText(self, "Spalte einfügen", "Name der neuen Spalte:", text="Neu")
            if not ok:
                return
        self.table.insert_column(at, name.strip() or "Neu")
        self.table.source = "von Hand"
        self._show()

    @_edit("Spalte umbenennen")
    def rename_column(self, k: int, name: str = "") -> None:
        if not name:
            from PySide6.QtWidgets import QInputDialog
            name, ok = QInputDialog.getText(self, "Spalte umbenennen", "Spaltenkopf:", text=self.table.header[k])
            if not ok:
                return
        self.table.header[k] = name.strip()
        self.table.source = "von Hand"
        self._show()

    @_edit("Spalte löschen")
    def delete_column(self, k: int) -> None:
        """Von Hand eingefuegte Spalte entfernen (PDF-Spalten: 'ignorieren')."""
        t = self.table
        if k not in t.manual_columns():
            return
        order = [i if i < k else i - 1 for i in t.display_order() if i != k]
        del t.header[k]
        del t.roles[k]
        for r in t.rows:
            if k < len(r):
                del r[k]
        t.order = order
        if t.n_pdf >= len(t.header):
            t.n_pdf = -1
        t.source = "von Hand"
        self._show()

    @_edit("Spalte verschieben")
    def _column_moved(self, logical: int, old_visual: int, new_visual: int) -> None:
        """Spalte im Raster per Ziehen verschoben -> Reihenfolge der Tabelle (gilt fuer Kopieren/XML)."""
        if not self.table:
            return
        self.table.move_column(old_visual, new_visual)
        self.table.source = "von Hand"
        self._show()

    @_edit("Positionsbeginn")
    def _anchor_chosen(self, idx: int) -> None:
        if not self.table:
            return
        self.table.anchor = None if idx == 0 else -1 if idx == 1 else idx - 2
        self.set_bounds(self.table.bounds)

    def _edited_rows(self) -> None:
        self._rows_edited = True
        self.table.source = "von Hand"
        self._show()

    @_edit("Zeile löschen")
    def delete_row(self, i: int) -> None:
        del self.table.rows[i]
        self._edited_rows()

    @_edit("Zeilen zusammenführen")
    def merge_row_up(self, i: int) -> None:
        """Zeile i an die Zeile darueber anhaengen (umgebrochene Position)."""
        if i <= 0:
            return
        from app.pdf.tables import _join_cells
        self.table.rows[i - 1] = _join_cells(self.table.rows[i - 1], self.table.rows[i])
        del self.table.rows[i]
        self._edited_rows()

    @_edit("Zeile einfügen")
    def insert_row(self, i: int) -> None:
        self.table.rows.insert(i, [""] * len(self.table.header))
        self._edited_rows()

    @_edit("Zeile teilen")
    def split_row(self, i: int) -> None:
        """Zeile in zwei teilen: in jeder Zelle wandert die zweite Haelfte der Woerter nach unten."""
        row = self.table.rows[i]
        top, bottom = [], []
        for c in row:
            w = c.split()
            cut = (len(w) + 1) // 2 if len(w) > 1 else len(w)
            top.append(" ".join(w[:cut]))
            bottom.append(" ".join(w[cut:]))
        self.table.rows[i:i + 1] = [top, bottom]
        self._edited_rows()

    @_edit("Spalten zusammenführen")
    def merge_columns(self, k: int) -> None:
        """Spalte k mit der rechten Nachbarspalte im PDF zusammenfuehren (Grenze dazwischen entfernen)."""
        if not self.table or k < 0 or k >= len(self.table.bounds) or k + 1 >= self.table.pdf_cols():
            return
        roles = self.table.roles
        bounds = [b for j, b in enumerate(self.table.bounds) if j != k]
        self.set_bounds(bounds)
        self.table.roles = roles[:k + 1] + roles[k + 2:]
        self._show()

    def _row_menu(self, pos) -> None:
        if not self.table:
            return
        r = self.grid.rowAt(pos.y()) - 1          # Rasterzeile 0 = Rollen
        if r < 0:
            return
        m = QMenu(self)
        m.addAction("Zeile löschen", lambda: self.delete_row(r))
        a = m.addAction("Mit Zeile darüber zusammenführen", lambda: self.merge_row_up(r))
        a.setEnabled(r > 0)
        m.addAction("Zeile teilen", lambda: self.split_row(r))
        m.addAction("Leere Zeile darüber einfügen", lambda: self.insert_row(r))
        m.addAction("Leere Zeile darunter einfügen", lambda: self.insert_row(r + 1))
        m.exec(self.grid.viewport().mapToGlobal(pos))

    def _col_menu(self, pos) -> None:
        if not self.table:
            return
        j = self.grid.horizontalHeader().logicalIndexAt(pos)
        if j < 0:
            return
        k = self._col(j)
        pdf = k < self.table.pdf_cols()
        m = QMenu(self)
        m.addAction("Leere Spalte links einfügen…", lambda: self.insert_column(j))
        m.addAction("Leere Spalte rechts einfügen…", lambda: self.insert_column(j + 1))
        m.addAction("Spalte umbenennen…", lambda: self.rename_column(k))
        d = m.addAction("Eingefügte Spalte löschen", lambda: self.delete_column(k))
        d.setEnabled(not pdf)
        m.addSeparator()
        a = m.addAction("Mit rechter Spalte im PDF zusammenführen", lambda: self.merge_columns(k))
        a.setEnabled(pdf and k < len(self.table.bounds))
        b = m.addAction("Mit linker Spalte im PDF zusammenführen", lambda: self.merge_columns(k - 1))
        b.setEnabled(pdf and k > 0)
        m.addAction("Spalte ignorieren", lambda: self._set_role(k, ROLES.index("ignorieren")))
        m.addAction("Spalte teilen… (Linie im PDF setzen)", lambda: self.btn_cols.setChecked(True))
        c = m.addAction("Neue Position beginnt bei dieser Spalte", lambda: self._anchor_chosen(k + 2))
        c.setEnabled(pdf)
        m.exec(self.grid.horizontalHeader().mapToGlobal(pos))

    @_edit("Spaltenrolle")
    def _set_role(self, k: int, idx: int) -> None:
        if self.table:
            self.table.roles[k] = ROLES[idx]
            self.table.source = "von Hand"
            self._show()

    # ------------------------------------------------------------ Kopieren / Vorlage
    def tsv(self) -> str:
        if not self.table:
            return ""
        return self.table.to_tsv(self.chk_out_head.isChecked())

    def copy(self) -> None:
        text = self.tsv()
        if text:
            QGuiApplication.clipboard().setText(text)
            self.message.emit(f"{len(self.table.rows)} Positionen kopiert - in Excel mit Strg+V einfügen.")

    def save(self) -> None:
        if self.table and self.supplier:
            save_template(self.supplier, self.table, self.words, header=self.chk_head.isChecked())
            self.btn_del.setEnabled(True)
            self.message.emit(f"Spaltenaufteilung für {self.supplier} gemerkt - gilt ab jetzt für dessen Rechnungen.")

    def delete(self) -> None:
        if self.supplier:
            delete_template(self.supplier)
            self.btn_del.setEnabled(False)
            self.message.emit(f"Vorlage für {self.supplier} gelöscht.")
