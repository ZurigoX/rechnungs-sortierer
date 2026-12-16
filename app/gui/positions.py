"""Reiter 'Positionen': Tabelle der aktuellen Seite erkennen, anpassen, kopieren, als Vorlage merken."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QMenu, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.pdf.tables import (ROLES, Table, auto_table, delete_template, extract_table, load_templates,
                            page_words, save_template, table_for)


class PositionsPanel(QWidget):
    """Arbeitet mit der PageView zusammen: Bereich/Linien dort, Ergebnis hier im Raster."""

    tableChanged = Signal()           # Bereich/Grenzen fuer die Vorschau neu zeichnen
    modeChanged = Signal(str)         # 'none' | 'area' | 'columns'
    message = Signal(str)

    def __init__(self, settings, use_ocr: bool = True, parent=None, words_provider=None):
        super().__init__(parent)
        self.settings, self.use_ocr = settings, use_ocr
        self.words_provider = words_provider          # Session.words_for (gemeinsamer Zwischenspeicher)
        self.words: list = []
        self.table: Table | None = None
        self.supplier = ""
        self._cache: dict[tuple[Path, int], list] = {}
        self._loaded: tuple[Path, int] | None = None

        self.source = QLabel("")
        self.btn_auto = QPushButton("Automatisch erkennen")
        self.btn_area = QPushButton("Bereich aufziehen")
        self.btn_area.setCheckable(True)
        self.btn_cols = QPushButton("Spalten setzen")
        self.btn_cols.setCheckable(True)
        self.btn_cols.setToolTip("Klick in den Bereich: neue Grenze · Linie ziehen: verschieben · "
                                 "Rechtsklick auf Linie: entfernen")
        self.chk_head = QCheckBox("Erste Zeile ist Kopfzeile")
        self.chk_head.setChecked(True)
        self.chk_out_head = QCheckBox("Kopfzeile mitkopieren")
        self.chk_out_head.setChecked(True)
        self.btn_copy = QPushButton("Kopieren")
        self.btn_copy.setToolTip("Tabulator-getrennt in die Zwischenablage (in Excel einfuegen)")
        self.btn_save = QPushButton("Für Lieferant merken")
        self.btn_del = QPushButton("Vorlage löschen")
        self.grid = QTableWidget()
        self.grid.setAlternatingRowColors(True)
        self.grid.itemChanged.connect(self._cell_edited)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._row_menu)
        hh = self.grid.horizontalHeader()
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._col_menu)
        self.cb_anchor = QComboBox()
        self.cb_anchor.setToolTip("Woran erkennt man, dass eine neue Position beginnt? (mehrzeilige Positionen)")
        self.cb_anchor.activated.connect(self._anchor_chosen)
        self._filling = False

        top = QHBoxLayout()
        for w in (self.btn_auto, self.btn_area, self.btn_cols):
            top.addWidget(w)
        top.addStretch(1)
        mid = QHBoxLayout()
        mid.addWidget(self.chk_head)
        mid.addWidget(self.chk_out_head)
        mid.addStretch(1)
        anc = QHBoxLayout()
        anc.addWidget(QLabel("Neue Position beginnt bei:"))
        anc.addWidget(self.cb_anchor, 1)
        bottom = QHBoxLayout()
        for w in (self.btn_copy, self.btn_save, self.btn_del):
            bottom.addWidget(w)
        bottom.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(mid)
        lay.addLayout(anc)
        lay.addWidget(self.source)
        lay.addWidget(self.grid, 1)
        lay.addLayout(bottom)
        hint = QLabel("Rolle je Spalte in der ersten Rasterzeile wählen ('ignorieren' wird nicht kopiert). "
                      "Rechtsklick auf eine Zeile: löschen, zusammenführen, einfügen, teilen. Rechtsklick auf "
                      "einen Spaltenkopf: mit Nachbarspalte zusammenführen. Zellen per Doppelklick ändern.")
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
        self.btn_save.setText(f"Für {self.supplier} merken" if self.supplier else "Für Lieferant merken")
        self.btn_save.setEnabled(bool(self.supplier))
        self.btn_del.setEnabled(bool(self.supplier) and self.supplier in load_templates())

    def load(self, pdf: Path | None, page_no: int, supplier: str, force: bool = False) -> None:
        self.set_supplier(supplier)
        if not force and pdf is not None and self._loaded == (pdf, page_no):
            return                         # gleiche Seite: eigene Einstellungen behalten
        self._loaded = (pdf, page_no) if pdf is not None else None
        if pdf is None:
            self.words, self.table = [], None
        else:
            self.words = self.words_for(pdf, page_no)
            self.table = table_for(self.words, self.supplier)
        self._show()

    def auto(self) -> None:
        self.table = auto_table(self.words)
        self._show()

    # ------------------------------------------------------------ Aenderungen aus der Vorschau
    def set_area(self, area: tuple) -> None:
        self._warn_rows()
        bounds = self.table.bounds if self.table else None
        if bounds is not None:
            bounds = [b for b in bounds if area[0] < b < area[2]]
        roles = self.table.roles if self.table else []
        anchor = self.table.anchor if self.table else None
        self.table = extract_table(self.words, area, bounds, header=self.chk_head.isChecked(), anchor=anchor)
        self.table.roles, self.table.source = roles[:len(self.table.header)], "von Hand"
        self.btn_area.setChecked(False)
        self._show()

    def _warn_rows(self) -> None:
        if getattr(self, "_rows_edited", False):
            self._rows_edited = False
            self.message.emit("Hinweis: Zeilen wurden aus dem PDF neu gelesen - Zeilenkorrekturen bitte erst "
                              "nach den Spalten machen.")

    def set_bounds(self, bounds: list[float]) -> None:
        if not self.table:
            return
        self._warn_rows()
        roles, anchor = self.table.roles, self.table.anchor
        if anchor is not None and anchor > len(bounds):
            anchor = None
        self.table = extract_table(self.words, self.table.area, bounds, header=self.chk_head.isChecked(),
                                   anchor=anchor)
        self.table.roles, self.table.source = roles[:len(self.table.header)], "von Hand"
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
    def _show(self) -> None:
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
        self.grid.setColumnCount(n)
        self.grid.setRowCount(len(t.rows) + 1)
        self.grid.setHorizontalHeaderLabels([h or f"Spalte {k + 1}" for k, h in enumerate(t.header)])
        self.grid.setVerticalHeaderLabels(["Rolle"] + [str(i) for i in range(1, len(t.rows) + 1)])
        for k in range(n):
            cb = QComboBox()
            cb.addItems([r or "(Kopf behalten)" for r in ROLES])
            cb.setCurrentIndex(ROLES.index(t.roles[k]) if t.roles[k] in ROLES else 0)
            cb.currentIndexChanged.connect(lambda idx, k=k: self._set_role(k, idx))
            self.grid.setCellWidget(0, k, cb)
        for i, r in enumerate(t.rows, 1):
            for k in range(n):
                it = QTableWidgetItem(r[k] if k < len(r) else "")
                if t.roles[k] == "ignorieren":
                    f = QFont()
                    f.setStrikeOut(True)
                    it.setFont(f)
                self.grid.setItem(i, k, it)
        self.grid.resizeColumnsToContents()
        for k in range(n):
            self.grid.setColumnWidth(k, min(max(self.grid.columnWidth(k), 90), 260))

    def _cell_edited(self, it) -> None:
        """Korrektur im Raster sofort in die Tabelle uebernehmen (gilt fuer Kopieren und XML)."""
        if self._filling or not self.table or it.row() < 1:
            return
        r = self.table.rows[it.row() - 1]
        while len(r) <= it.column():
            r.append("")
        r[it.column()] = it.text()
        self.table.source = "von Hand"
        self.tableChanged.emit()

    # ------------------------------------------------------------ Zeilen und Spalten korrigieren
    def _anchor_chosen(self, idx: int) -> None:
        if not self.table:
            return
        self.table.anchor = None if idx == 0 else -1 if idx == 1 else idx - 2
        self.set_bounds(self.table.bounds)

    def _edited_rows(self) -> None:
        self._rows_edited = True
        self.table.source = "von Hand"
        self._show()

    def delete_row(self, i: int) -> None:
        del self.table.rows[i]
        self._edited_rows()

    def merge_row_up(self, i: int) -> None:
        """Zeile i an die Zeile darueber anhaengen (umgebrochene Position)."""
        if i <= 0:
            return
        from app.pdf.tables import _join_cells
        self.table.rows[i - 1] = _join_cells(self.table.rows[i - 1], self.table.rows[i])
        del self.table.rows[i]
        self._edited_rows()

    def insert_row(self, i: int) -> None:
        self.table.rows.insert(i, [""] * len(self.table.header))
        self._edited_rows()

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

    def merge_columns(self, k: int) -> None:
        """Spalte k mit der rechten Nachbarspalte zusammenfuehren (Grenze dazwischen entfernen)."""
        if not self.table or k >= len(self.table.bounds):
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
        k = self.grid.horizontalHeader().logicalIndexAt(pos)
        if k < 0:
            return
        m = QMenu(self)
        a = m.addAction("Mit rechter Spalte zusammenführen", lambda: self.merge_columns(k))
        a.setEnabled(k < len(self.table.bounds))
        b = m.addAction("Mit linker Spalte zusammenführen", lambda: self.merge_columns(k - 1))
        b.setEnabled(k > 0)
        m.addAction("Spalte ignorieren", lambda: self._set_role(k, ROLES.index("ignorieren")))
        m.addAction("Spalte teilen… (Linie im PDF setzen)", lambda: self.btn_cols.setChecked(True))
        m.addAction("Neue Position beginnt bei dieser Spalte", lambda: self._anchor_chosen(k + 2))
        m.exec(self.grid.horizontalHeader().mapToGlobal(pos))

    def _set_role(self, k: int, idx: int) -> None:
        if self.table:
            self.table.roles[k] = ROLES[idx]
            self.table.source = "von Hand"
            self._show()

    # ------------------------------------------------------------ Kopieren / Vorlage
    def tsv(self) -> str:
        if not self.table:
            return ""
        # Korrekturen im Raster uebernehmen
        for i, r in enumerate(self.table.rows, 1):
            for k in range(len(r)):
                it = self.grid.item(i, k)
                if it is not None:
                    r[k] = it.text()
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
