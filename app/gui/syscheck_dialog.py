"""Dialog 'Systempruefung': was fehlt auf diesem Rechner, mit Knoepfen zum Installieren."""
from __future__ import annotations

from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QGridLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout)


class SysCheckDialog(QDialog):
    def __init__(self, parent, items, title: str = "Systemprüfung",
                 intro: str = "Was die App auf diesem Rechner braucht (z. B. nach der Installation auf einem neuen "
                              "Rechner):"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 420)
        self.changed = False
        lay = QVBoxLayout(self)
        head = QLabel(intro)
        head.setWordWrap(True)
        lay.addWidget(head)
        grid = QGridLayout()
        self.buttons = {}
        for row, it in enumerate(items):
            icon = "✔" if it.ok else ("⚠" if it.warn_only else "✘")
            color = "#2e7d32" if it.ok else ("#b36b00" if it.warn_only else "#c62828")
            grid.addWidget(QLabel(f"<span style='color:{color};font-weight:bold'>{icon}</span> <b>{it.name}</b>"),
                           row, 0)
            lbl = QLabel(it.detail)
            lbl.setWordWrap(True)
            grid.addWidget(lbl, row, 1)
            if not it.ok and it.install:
                b = QPushButton("Installieren")
                b.setToolTip("Mit winget installieren (Windows fragt evtl. nach Erlaubnis); Ollama notfalls direkt "
                             "von ollama.com")
                b.clicked.connect(lambda _=False, what=it.install, btn=b: self.install(what, btn))
                self.buttons[it.install] = b
                grid.addWidget(b, row, 2)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumHeight(140)
        self.out.hide()
        lay.addWidget(self.out)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def install(self, what: str, btn=None) -> bool:
        from app.system_check import install
        self.out.show()
        if btn is not None:
            btn.setEnabled(False)

        def log(msg: str) -> None:
            self.out.appendPlainText(msg)
            QApplication.processEvents()
        try:
            ok = install(what, log=log)
        except Exception as e:                              # nie die App stoppen
            log(f"Fehler: {type(e).__name__}: {e}")
            ok = False
        self.changed = self.changed or ok
        if btn is not None:
            btn.setText("Installiert ✔" if ok else "Nochmals versuchen")
            btn.setEnabled(not ok)
        if ok and what == "ollama":
            log("Ollama startet nach der Installation selbst; die KI-Modelle sind dann in der App sichtbar.")
        return ok
