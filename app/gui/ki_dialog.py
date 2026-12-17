"""KI fragen: Vorschlag der KI fuer ein Dokument anzeigen und einzelne Werte uebernehmen."""
from __future__ import annotations

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QVBoxLayout)

FIELDS = [("Empfaenger", "recipient"), ("Typ", "doctype"), ("Lieferant", "supplier"), ("Leistungsart", "category"),
          ("Leistung", "name"), ("Zusatz", "extra"), ("Nummer", "number"), ("Datum", "date"),
          ("Leistungsdatum", "service_date"), ("Betrag", "amount"), ("Waehrung", "currency")]
LABELS = {"Waehrung": "Währung"}


class KiWorker(QThread):
    """Fuehrt eine KI-Anfrage im Hintergrund aus (dauert je nach Modell Sekunden bis Minuten)."""

    done = Signal(object, str)          # Ergebnis, Fehlertext

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn(), "")
        except Exception as e:          # OllamaUnavailable und alles andere: als Meldung
            self.done.emit(None, str(e))


def proposal(g) -> dict[str, str]:
    """ServiceGuess der KI -> {Feld: Wert}."""
    out = {}
    for key, attr in FIELDS:
        v = getattr(g, attr, "") or ""
        if v:
            out[key] = str(v)
    return out


class KiDialog(QDialog):
    """Vorschlag neben dem aktuellen Wert; abweichende Werte zum Uebernehmen ankreuzen."""

    def __init__(self, values: dict, prop: dict, via_image: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Vorschlag der KI")
        self.checks: dict[str, QCheckBox] = {}
        self.prop = prop
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Die KI hat " + ("das Seitenbild und den Text" if via_image else "den Text")
                             + " gelesen. Angekreuzte Werte werden übernommen (Rückgängig möglich)."))
        grid = QGridLayout()
        for c, h in enumerate(("Feld", "Aktuell", "KI-Vorschlag", "Übernehmen")):
            lbl = QLabel(f"<b>{h}</b>")
            grid.addWidget(lbl, 0, c)
        r = 1
        for key, _ in FIELDS:
            if key not in prop:
                continue
            cur, new = values.get(key, ""), prop[key]
            grid.addWidget(QLabel(LABELS.get(key, key)), r, 0)
            grid.addWidget(QLabel(cur or "(leer)"), r, 1)
            nl = QLabel(new)
            if new != cur:
                nl.setStyleSheet("color:#1f5fbf; font-weight:bold")
            grid.addWidget(nl, r, 2)
            chk = QCheckBox()
            chk.setChecked(new != cur and not cur)     # leere Felder: gleich vorschlagen
            chk.setEnabled(new != cur)
            grid.addWidget(chk, r, 3, alignment=Qt.AlignmentFlag.AlignCenter)
            self.checks[key] = chk
            r += 1
        lay.addLayout(grid)
        if r == 1:
            lay.addWidget(QLabel("Die KI hat keine verwertbaren Angaben geliefert."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Übernehmen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Schliessen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def chosen(self) -> dict[str, str]:
        return {k: self.prop[k] for k, c in self.checks.items() if c.isChecked()}
