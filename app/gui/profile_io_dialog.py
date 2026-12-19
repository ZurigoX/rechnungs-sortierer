"""Dialoge: Profile exportieren (Auswahl) und importieren (Auswahl, Konflikte, Pfade anpassen)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)


class _Choose(QDialog):
    def __init__(self, parent, title: str, intro: str, names: list[str], existing: set[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        head = QLabel(intro)
        head.setWordWrap(True)
        lay.addWidget(head)
        self.list = QListWidget()
        for n in names:
            it = QListWidgetItem(n + ("   (gibt es schon)" if existing and n in existing else ""))
            it.setData(Qt.ItemDataRole.UserRole, n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for label, on in (("Alle", True), ("Keine", False)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, on=on: self.check_all(on))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.body = lay
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)

    def finish(self) -> None:
        self.body.addWidget(self.bb)

    def check_all(self, on: bool) -> None:
        for k in range(self.list.count()):
            self.list.item(k).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def selected(self) -> list[str]:
        return [self.list.item(k).data(Qt.ItemDataRole.UserRole) for k in range(self.list.count())
                if self.list.item(k).checkState() == Qt.CheckState.Checked]


class ProfileExportDialog(_Choose):
    def __init__(self, parent, names: list[str]):
        super().__init__(parent, "Profile exportieren",
                         "Welche Profile exportieren? Die Datei enthält Ordner, Empfänger, weitere Namen und Adressen "
                         "– wie persönliche Daten behandeln.", names)
        self.finish()


class ProfileImportDialog(_Choose):
    MODES = (("umbenennen", "gleichnamige als «Name (2)» dazunehmen"),
             ("ersetzen", "gleichnamige ersetzen"),
             ("ueberspringen", "gleichnamige überspringen"))

    def __init__(self, parent, names: list[str], existing: set[str], roots: list[str]):
        super().__init__(parent, "Profile importieren", "Welche Profile übernehmen?", names, existing)
        self.resize(640, 560)
        row = QHBoxLayout()
        row.addWidget(QLabel("Wenn es das Profil schon gibt:"))
        self.mode = QComboBox()
        for key, label in self.MODES:
            self.mode.addItem(label, key)
        row.addWidget(self.mode, 1)
        self.body.addLayout(row)
        lab = QLabel("Pfade anpassen (z. B. anderes Laufwerk auf diesem Rechner) – rechts den neuen Anfang eintragen:")
        lab.setWordWrap(True)
        self.body.addWidget(lab)
        self.paths = QTableWidget(len(roots), 2)
        self.paths.setHorizontalHeaderLabels(["Bisher", "Auf diesem Rechner"])
        self.paths.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for k, r in enumerate(roots):
            old = QTableWidgetItem(r)
            old.setFlags(old.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.paths.setItem(k, 0, old)
            self.paths.setItem(k, 1, QTableWidgetItem(r))
        self.paths.setMaximumHeight(160)
        self.body.addWidget(self.paths)
        self.finish()

    def mapping(self) -> list[tuple[str, str]]:
        out = []
        for k in range(self.paths.rowCount()):
            old = self.paths.item(k, 0).text()
            new = (self.paths.item(k, 1).text() if self.paths.item(k, 1) else "").strip()
            if new and new != old:
                out.append((old, new))
        return out

    def chosen_mode(self) -> str:
        return self.mode.currentData()
