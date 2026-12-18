"""Dialog 'Bezahlt-Stempel' fuer schon abgelegte PDFs: Datum mit Kalender, Ort, Stempel entfernen."""
from __future__ import annotations

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QVBoxLayout)

from app.pdf.stamp import POSITIONS, normalize_date


class StampDialog(QDialog):
    def __init__(self, parent, date: str, position: str, user: str):
        super().__init__(parent)
        self.setWindowTitle("Bezahlt-Stempel")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_date = QDateEdit()
        self.ed_date.setCalendarPopup(True)              # Kalender zum Auswaehlen
        self.ed_date.setDisplayFormat("yyyy.MM.dd")
        cur = normalize_date(date)
        if cur:
            y, m, d = (int(x) for x in cur.split("."))
            self.ed_date.setDate(QDate(y, m, d))
        else:
            self.ed_date.setDate(QDate.currentDate())
        form.addRow("Bezahlt am", self.ed_date)
        self.cb_pos = QComboBox()
        for p in POSITIONS:
            self.cb_pos.addItem(p, p)
        if position and self.cb_pos.findData(position) < 0:
            self.cb_pos.addItem(f"markiert ({position})", position)
        self.cb_pos.setCurrentIndex(max(0, self.cb_pos.findData(position or "automatisch")))
        form.addRow("Ort", self.cb_pos)
        form.addRow("Name", QLabel(user or "(kein Name – Einstellung stempel_name)"))
        self.chk_remove = QCheckBox("Stempel entfernen")
        self.chk_remove.toggled.connect(lambda on: (self.ed_date.setEnabled(not on), self.cb_pos.setEnabled(not on)))
        form.addRow("", self.chk_remove)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_values(self) -> tuple[str, str]:
        """(Datum jjjj.mm.tt oder '' = entfernen, Ort)."""
        if self.chk_remove.isChecked():
            return "", self.cb_pos.currentData() or "automatisch"
        q = self.ed_date.date()
        return f"{q.year():04d}.{q.month():02d}.{q.day():02d}", self.cb_pos.currentData() or "automatisch"
