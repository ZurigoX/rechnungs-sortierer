"""Dialog 'Gelerntes zuruecksetzen…' (Menue Listen). Kern: app.reset."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from app import reset


class ResetDialog(QDialog):
    def __init__(self, suppliers: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gelerntes zurücksetzen")
        self.result_msg = ""
        self.supplier = QComboBox()
        self.supplier.addItem("(alle Lieferanten)", "")
        for s in sorted(set(suppliers), key=str.casefold):
            self.supplier.addItem(s, s)
        self.supplier.currentIndexChanged.connect(lambda _: self._update_counts())
        self.checks: dict[str, QCheckBox] = {}
        form = QFormLayout()
        form.addRow("Lieferant", self.supplier)
        for key, label in reset.PARTS.items():
            cb = QCheckBox(label)
            cb.setChecked(key in ("regeln", "iban", "logos", "tabellen"))
            self.checks[key] = cb
            form.addRow("", cb)
        info = QLabel("Vorher wird alles in den Ordner «sicherung» im Datenordner kopiert; über "
                      "«Sicherung zurückspielen» lässt es sich wiederherstellen (ausserdem Strg+Z).\n"
                      "Die Listen (Lieferanten, Dokumenttypen, Leistungsarten) bleiben unverändert.")
        info.setWordWrap(True)
        self.btn_restore = QPushButton("Sicherung zurückspielen…")
        self.btn_restore.clicked.connect(self.restore)
        self.btn_restore.setEnabled(bool(reset.backups()))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Zurücksetzen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.addButton(self.btn_restore, QDialogButtonBox.ButtonRole.ResetRole)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(info)
        lay.addWidget(bb)
        self._update_counts()

    def _update_counts(self) -> None:
        n = reset.counts(self.supplier.currentData() or "")
        for key, cb in self.checks.items():
            cb.setText(f"{reset.PARTS[key]}  ({n.get(key, 0)})")

    def chosen(self) -> set[str]:
        return {k for k, cb in self.checks.items() if cb.isChecked()}

    def run(self) -> str:
        """Zuruecksetzen ausfuehren; Meldung fuer die Statuszeile."""
        parts = self.chosen()
        if not parts:
            return ""
        folder, removed = reset.reset(parts, self.supplier.currentData() or "")
        who = self.supplier.currentData() or "alle Lieferanten"
        self.result_msg = (f"Gelerntes zurückgesetzt ({who}): "
                           + ", ".join(f"{reset.PARTS[k].split(' (')[0]} {v}" for k, v in removed.items())
                           + f". Sicherung: {folder}")
        return self.result_msg

    def restore(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        items = [b.name for b in reset.backups()]
        if not items:
            return
        name, ok = QInputDialog.getItem(self, "Sicherung zurückspielen", "Stand vom:", items, 0, False)
        if not ok:
            return
        reset.restore(next(b for b in reset.backups() if b.name == name))
        self.result_msg = f"Sicherung {name} zurückgespielt."
        QMessageBox.information(self, "Gelerntes", self.result_msg)
        self.done(2)
