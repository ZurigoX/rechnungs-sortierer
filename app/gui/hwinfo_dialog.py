"""KI > PC-Ausstattung fuer KI: Uebersicht der Hardware und eine Frage fuer Google (KI-Modus), die 8 passende
Ollama-Modelle vorschlagen laesst."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout)

from app import hwinfo


class HwInfoDialog(QDialog):
    def __init__(self, parent=None, info: hwinfo.HwInfo | None = None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("PC-Ausstattung für KI")
        self.resize(760, 560)
        self.info = info or hwinfo.collect(settings)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Dieser PC</b> (was für ein KI-Modell zählt):"))
        self.summary = QPlainTextEdit(hwinfo.summary(self.info))
        self.summary.setReadOnly(True)
        lay.addWidget(self.summary, 2)
        lay.addWidget(QLabel("<b>Frage für Google</b> (KI-Modus) – schlägt 8 Modelle vor: 2 schnelle, 2 schnelle und "
                             "gute, 2 langsamere und bessere, 2 nur auf Qualität. Darf angepasst werden:"))
        self.prompt = QPlainTextEdit(hwinfo.google_prompt(self.info))
        lay.addWidget(self.prompt, 3)
        hint = QLabel("Die normale Google-Suche liest nur die ersten 32 Wörter – darum öffnet der Knopf den "
                      "KI-Modus. Ohne KI-Modus: Text kopieren und z. B. in Gemini oder ChatGPT einfügen. "
                      "Vorgeschlagene Modelle dann über KI › Modell hinzufügen laden.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555")
        lay.addWidget(hint)
        row = QHBoxLayout()
        self.btn_google = QPushButton("🔎 In Google fragen")
        self.btn_google.clicked.connect(self.open_google)
        self.btn_copy = QPushButton("Frage kopieren")
        self.btn_copy.clicked.connect(lambda: self.copy(self.prompt.toPlainText()))
        self.btn_copy_info = QPushButton("Übersicht kopieren")
        self.btn_copy_info.clicked.connect(lambda: self.copy(self.summary.toPlainText()))
        close = QPushButton("Schliessen")
        close.clicked.connect(self.accept)
        for b in (self.btn_google, self.btn_copy, self.btn_copy_info):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)

    def url(self) -> str:
        return hwinfo.google_url(self.prompt.toPlainText().strip())

    def open_google(self) -> str:
        url = self.url()
        QDesktopServices.openUrl(QUrl(url))
        return url

    @staticmethod
    def copy(text: str) -> None:
        QGuiApplication.clipboard().setText(text)
