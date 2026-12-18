"""Erkennung erklaeren: je Feld Wert, Sicherheit und die Regel dahinter - mit Weg zum Aendern."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from app.explain import Explanation, _pct, as_text

LABELS = {"Empfaenger": "Empfänger", "Waehrung": "Währung"}
TARGET_TEXT = {"lieferant": "Lieferant bearbeiten (weitere Namen) …", "typ": "Stichwörter des Typs bearbeiten …",
               "leistungsart": "Stichwörter der Leistungsart bearbeiten …",
               "leistung": "Leistungen der Leistungsart bearbeiten …", "gelernt": "Gelernte Regel ansehen/ändern …",
               "beschriftung": "Beschriftung für diesen Lieferanten festlegen …", "profil": "Empfänger bearbeiten …",
               "steuer": "Marker für Steuerunterlagen bearbeiten …"}


class ExplainDialog(QDialog):
    """Nicht modal: bleibt offen, waehrend man in der Liste weiterklickt (zeigt das aktuelle Dokument)."""

    openList = Signal(str, str)          # Reiter, Eintrag -> Hauptfenster oeffnet 'Listen bearbeiten'
    openProfiles = Signal()
    aboutToChange = Signal(str)          # vor einer Regel-Aenderung (Rueckgaengig)
    rulesChanged = Signal()              # Regel direkt hier geaendert (Beschriftung) -> neu erkennen anbieten
    reanalyze = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Erkennung erklären")
        self.resize(820, 560)
        self.items: list[Explanation] = []
        self.supplier = ""
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Feld", "Wert", "Sicherheit", "Warum?"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for c, w in enumerate((110, 200, 75)):
            self.table.setColumnWidth(c, w)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(150)
        self.btn_rule = QPushButton("Regel ändern …")
        self.btn_label = QPushButton("Beschriftung festlegen …")
        self.btn_label.setToolTip("Bei diesem Lieferanten steht der Wert immer hinter diesem Text "
                                  "(z. B. 'Rechnungsnummer'). Gilt ab der nächsten Erkennung.")
        self.btn_forget = QPushButton("Gelernte Regel löschen")
        self.btn_again = QPushButton("Dokument neu erkennen")
        self.btn_again.setToolTip("Mit den aktuellen Regeln neu erkennen (eigene Korrekturen gehen verloren)")
        self.btn_copy = QPushButton("Kopieren")
        self.btn_close = QPushButton("Schliessen")
        row = QHBoxLayout()
        for b in (self.btn_rule, self.btn_label, self.btn_forget, self.btn_again):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_close)
        hint = QLabel("Gelb = unsicher, blau = aus gelernter Regel, kursiv = von Hand geändert. "
                      "Zeile wählen, dann 'Regel ändern' öffnet die passende Liste.")
        hint.setStyleSheet("color:#555")
        hint.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(self.title)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.details)
        lay.addWidget(hint)
        lay.addLayout(row)
        self.table.currentCellChanged.connect(lambda *_: self._row_changed())
        self.table.cellDoubleClicked.connect(lambda *_: self.change_rule())
        self.btn_rule.clicked.connect(self.change_rule)
        self.btn_label.clicked.connect(lambda: self.set_label())
        self.btn_forget.clicked.connect(self.forget)
        self.btn_again.clicked.connect(self.reanalyze.emit)
        self.btn_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(as_text(self.items)))
        self.btn_close.clicked.connect(self.close)

    def show_items(self, title: str, items: list[Explanation], supplier: str) -> None:
        self.items, self.supplier = items, supplier
        self.title.setText(f"<b>{title}</b>")
        cur = self.table.currentRow()
        self.table.setRowCount(0)
        for k, e in enumerate(items):
            self.table.insertRow(k)
            cells = [LABELS.get(e.key, e.key), e.value or "(leer)", _pct(e.confidence), e.reason]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip("\n".join([e.reason, *e.details]))
                if e.learned:
                    it.setBackground(QBrush(QColor("#e3eefc")))
                elif e.confidence is not None and e.confidence < 0.7 and e.value:
                    it.setBackground(QBrush(QColor("#fff4c2")))
                if e.changed:
                    f = it.font()
                    f.setItalic(True)
                    it.setFont(f)
                self.table.setItem(k, c, it)
        self.table.setCurrentCell(min(max(cur, 0), len(items) - 1), 0)
        self._row_changed()

    def current(self) -> Explanation | None:
        k = self.table.currentRow()
        return self.items[k] if 0 <= k < len(self.items) else None

    def _row_changed(self) -> None:
        e = self.current()
        if not e:
            self.details.setPlainText("")
            for b in (self.btn_rule, self.btn_label, self.btn_forget):
                b.setEnabled(False)
            return
        lines = [f"{LABELS.get(e.key, e.key)}: {e.value or '(leer)'}", f"Warum: {e.reason}"]
        if e.changed:
            lines.append("Von Hand geändert – 'Korrekturen lernen' merkt sich das für diesen Lieferanten.")
        if e.details:
            lines += ["", *e.details]
        self.details.setPlainText("\n".join(lines))
        kind = e.target[0] if e.target else ""
        self.btn_rule.setEnabled(bool(e.target) and kind != "beschriftung")
        self.btn_rule.setText(TARGET_TEXT.get(kind, "Regel ändern …") if kind != "beschriftung" else "Regel ändern …")
        self.btn_label.setEnabled(kind == "beschriftung" and bool(self.supplier))
        self.btn_forget.setEnabled(e.learned and bool(self.supplier))

    def change_rule(self) -> None:
        e = self.current()
        if not e or not e.target:
            return
        kind, name = e.target
        if kind == "beschriftung":
            self.set_label()
        elif kind == "profil":
            self.openProfiles.emit()
        else:
            tab = {"lieferant": "lieferanten", "typ": "typen", "leistungsart": "leistungsarten",
                   "leistung": "leistungsarten", "gelernt": "regeln", "steuer": "steuerunterlagen"}[kind]
            self.openList.emit(tab, name)

    def set_label(self, label: str | None = None) -> bool:
        from app.lists import set_label_rule
        e = self.current()
        if not e or not self.supplier:
            return False
        if label is None:
            suggestion = e.reason.split("«", 1)[1].rsplit("»", 1)[0] if "«" in e.reason else ""
            label, ok = QInputDialog.getText(
                self, "Beschriftung festlegen",
                f"Bei '{self.supplier}' steht {LABELS.get(e.key, e.key)} hinter diesem Text\n"
                "(leer = Regel entfernen):", text=suggestion)
            if not ok:
                return False
        self.aboutToChange.emit("Beschriftung festlegen")
        set_label_rule(self.supplier, e.key, label)
        self.rulesChanged.emit()
        return True

    def forget(self, confirm: bool = True) -> None:
        from app.lists import remove_learned
        e = self.current()
        if not e or not e.learned or not self.supplier:
            return
        if confirm and QMessageBox.question(self, "Gelernte Regel löschen",
                                            f"Gelernte Regel '{e.key}' für {self.supplier} löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.aboutToChange.emit("Gelernte Regel löschen")
        if e.key == "Lieferant":
            from app.lists import learned_rules, save_learned_rules
            save_learned_rules([r for r in learned_rules() if not (r["art"] == "IBAN" and r["dann"] == self.supplier)])
        else:
            remove_learned(self.supplier, e.key)
        self.rulesChanged.emit()
