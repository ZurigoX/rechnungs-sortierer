"""Hilfe > Handbuch (F1): app/docs/Handbuch.md im Programm anzeigen (mit Inhaltsverzeichnis-Links und Suche).

Das Handbuch liegt im Paket app (app/docs) und geht so bei jedem Export mit: Python-Paket (Ganze App
exportieren), PyInstaller/Nuitka (Datei-Liste in rechnungs_sortierer.spec bzw. bauen.py) und Setup.
"""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextBrowser, QVBoxLayout)


def handbook_path() -> Path:
    import app
    return Path(app.__file__).resolve().parent / "docs" / "Handbuch.md"


def slug(heading: str) -> str:
    """Anker wie bei GitHub: klein, Satzzeichen weg, Leerzeichen -> '-'."""
    s = heading.strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def headings(md: str) -> dict[str, str]:
    """{anker: Ueberschrift}"""
    out = {}
    fence = False
    for line in md.splitlines():
        if line.startswith("```"):
            fence = not fence
            continue
        m = None if fence else re.match(r"#{1,6}\s+(.*)", line)
        if m:
            out.setdefault(slug(m.group(1)), m.group(1).strip())
    return out


def markdown_safe(md: str) -> str:
    """'<Wort>' ausserhalb von `Code` als Text zeigen: Qt liest es sonst als HTML-Element und verschluckt den
    ganzen Rest des Dokuments."""
    out = []
    for block in re.split(r"(^```.*?^```[ \t]*$)", md, flags=re.S | re.M):   # Code-Bloecke unveraendert
        if block.startswith("```"):
            out.append(block)
            continue
        parts = re.split(r"(`[^`\n]*`)", block)
        out.append("".join(p if p.startswith("`") else re.sub(r"<(?=[^\s>])", "&lt;", p) for p in parts))
    return "".join(out)


class HandbookDialog(QDialog):
    def __init__(self, parent=None, path: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Handbuch – Rechnungs-Sortierer")
        self.resize(900, 760)
        self.path = path or handbook_path()
        try:
            self.md = self.path.read_text(encoding="utf-8")
        except OSError as e:
            self.md = f"# Handbuch nicht gefunden\n\n`{self.path}`\n\n{e}"
        self.anchors = headings(self.md)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self.follow)
        self.view.setMarkdown(markdown_safe(self.md))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Suchen … (Enter = weiter)")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.find_next)
        b_next = QPushButton("Weiter")
        b_next.clicked.connect(self.find_next)
        b_top = QPushButton("Inhalt")
        b_top.setToolTip("Zum Inhaltsverzeichnis")
        b_top.clicked.connect(lambda: self.view.verticalScrollBar().setValue(0))
        self.hint = QLabel("")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(b_next)
        top.addWidget(b_top)
        top.addWidget(self.hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.view, 1)
        lay.addWidget(bb)

    def goto_heading(self, text: str) -> bool:
        """Zur Ueberschrift springen und sie oben ins Fenster stellen."""
        doc = self.view.document()
        cur = doc.find(text, 0, QTextDocument.FindFlag.FindCaseSensitively)
        while not cur.isNull() and cur.block().blockFormat().headingLevel() == 0:
            cur = doc.find(text, cur, QTextDocument.FindFlag.FindCaseSensitively)
        if cur.isNull():
            return False
        self.view.setTextCursor(cur)
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.value() + self.view.cursorRect(cur).top() - 8)
        return True

    def follow(self, url: QUrl) -> None:
        s = url.toString()
        if s.startswith("#"):
            target = self.anchors.get(s[1:])
            if target:
                self.goto_heading(target)
            return
        QDesktopServices.openUrl(url)

    def find_next(self) -> bool:
        text = self.search.text().strip()
        if not text:
            return False
        if self.view.find(text):
            self.hint.setText("")
            return True
        cur = self.view.textCursor()                     # am Ende: von vorn
        cur.movePosition(cur.MoveOperation.Start)
        self.view.setTextCursor(cur)
        ok = self.view.find(text)
        self.hint.setText("" if ok else "nicht gefunden")
        return ok
