"""Dialog 'KI-Modelle mitnehmen': installierte Ollama-Modelle mit Groesse und Durchschnittswerten aus den
KI-Vergleichen (ueber die letzten X Messungen) - auswaehlen, welche ins Paket kommen."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from app.llm import modelpack
from app.settings import Settings

COLS = ["Modell", "Grösse", "Variante", "Messungen", "Treffer % Ø", "Note Ø", "Sekunden Ø", "Zeitraum"]


class ModelsDialog(QDialog):
    def __init__(self, parent=None, models: list[dict] | None = None, preselect: list[str] | None = None,
                 known: list[str] | None = None, with_mode: bool = False):
        """known: weitere Modellnamen (laut Ollama oder aus Bewertungen), auch wenn ihre Dateien fehlen."""
        super().__init__(parent)
        self.setWindowTitle("KI-Modelle mitnehmen")
        self.resize(900, 480)
        st = Settings.load()
        self._fixed = models
        self.known = list(known or [])
        self.models = self._load()
        pre = set(preselect if preselect is not None else
                  [st.ollama_model, st.ollama_vision_model, *(st.ki_fragen_modelle or [])])
        self.last = QSpinBox()
        self.last.setRange(0, 1000)
        self.last.setSpecialValueText("alle")
        self.last.setValue(int(getattr(st, "ki_export_messungen", 20) or 0))
        self.last.setSuffix(" Messungen")
        self.last.setToolTip("Durchschnitt je Modell und Variante aus den letzten X Messungen der KI-Vergleiche "
                             "(0 = alle)")
        self.last.valueChanged.connect(lambda _: self.refresh())
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLS))
        self.tree.setHeaderLabels(COLS)
        self.tree.setRootIsDecorated(True)
        self.tree.itemChanged.connect(lambda *_: self._update_total())
        self.total = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("Durchschnitt über die letzten"))
        top.addWidget(self.last)
        top.addStretch(1)
        self.where = QLabel()
        self.where.setWordWrap(True)
        b_dir = QPushButton("Ordner der Modelle…")
        b_dir.setToolTip("Falls Ollama die Modelle woanders speichert (OLLAMA_MODELS): den Ordner 'models' wählen "
                         "(enthält 'manifests' und 'blobs')")
        b_dir.clicked.connect(self.choose_dir)
        where = QHBoxLayout()
        where.addWidget(self.where, 1)
        where.addWidget(b_dir)
        lay = QVBoxLayout(self)
        lay.addLayout(where)
        lay.addLayout(top)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.total)
        self.cb_mode = QComboBox()                       # nur beim Programm bauen
        self.cb_mode.addItem("als Datei mitnehmen (neben der Setup.exe bzw. im Paket – ohne Internet)", "datei")
        self.cb_mode.addItem("auf dem neuen Rechner aus dem Internet laden (ollama pull – kleines Paket)", "internet")
        self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(getattr(st, "ki_export_art", "datei"))))
        self.cb_mode.currentIndexChanged.connect(lambda _: self._update_total())
        mode = QHBoxLayout()
        mode.addWidget(QLabel("Gewählte Modelle:"))
        mode.addWidget(self.cb_mode, 1)
        self._mode_row = QLabel()
        if with_mode:
            lay.addLayout(mode)
        else:
            self.cb_mode.hide()
            self.cb_mode.setCurrentIndex(0)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Mitnehmen")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._checked = {m["name"] for m in self.models if m["name"] in pre}
        self.refresh()

    def _load(self) -> list[dict]:
        found = self._fixed if self._fixed is not None else modelpack.list_models()
        have = {m["name"] for m in found}
        extra = [{"name": n, "groesse": 0, "blobs": [], "vollstaendig": False, "fehlt": True}
                 for n in dict.fromkeys(self.known) if n and n not in have and n + ":latest" not in have]
        return sorted(found + extra, key=lambda m: m["name"].casefold())

    def choose_dir(self, folder: str | None = None) -> None:
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Ordner der Ollama-Modelle", str(modelpack.models_dir()))
            if not folder:
                return
        st = Settings.load()
        st.ollama_modelle_ordner = str(folder)
        st.save()
        self._fixed = None
        self.models = self._load()
        self.refresh()

    def refresh(self) -> None:
        from app.llm.ratings import summary
        d = modelpack.models_dir()
        files = [m for m in self.models if not m.get("fehlt")]
        self.where.setText(
            f"Modell-Ordner: {d} – angehakte Modelle kommen ins Paket und werden auf dem neuen Rechner ohne "
            "Internet eingespielt." if files else
            f"<span style='color:#b36b00'>Keine Modell-Dateien gefunden (gesucht: "
            f"{'; '.join(str(p) for p in modelpack.candidate_dirs())}). Ollama kennt sie aber – bitte «Ordner der "
            "Modelle…» wählen (der Ordner mit 'manifests' und 'blobs').</span>")
        if self.tree.topLevelItemCount():
            self._checked = set(self.selected())
        rows = summary(self.last.value())
        by_model: dict[str, list[dict]] = {}
        for r in rows:
            by_model.setdefault(r["modell"], []).append(r)
        self.tree.blockSignals(True)
        self.tree.clear()
        for m in self.models:
            vs = sorted(by_model.get(m["name"], []), key=lambda r: -(r["prozent"] or 0))
            best = vs[0] if vs else None
            it = QTreeWidgetItem(self._cells(m["name"], modelpack.size_text(m["groesse"]), best))
            it.setData(0, Qt.ItemDataRole.UserRole, m["name"])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, Qt.CheckState.Checked if m["name"] in self._checked else Qt.CheckState.Unchecked)
            if m.get("fehlt"):
                it.setText(1, "Dateien nicht gefunden")
                it.setCheckState(0, Qt.CheckState.Unchecked)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            elif not m["vollstaendig"]:
                it.setText(1, it.text(1) + " (unvollständig)")
                it.setCheckState(0, Qt.CheckState.Unchecked)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            if not vs:
                it.setText(2, "noch nicht verglichen")
            for r in vs if len(vs) > 1 else []:
                it.addChild(QTreeWidgetItem(self._cells("", "", r)))
            self.tree.addTopLevelItem(it)
        self.tree.expandAll()
        for c in range(len(COLS)):
            self.tree.resizeColumnToContents(c)
        self.tree.blockSignals(False)
        self._update_total()

    @staticmethod
    def _cells(name: str, size: str, r: dict | None) -> list[str]:
        if r is None:
            return [name, size, "", "", "", "", "", ""]
        f = lambda v, suf="": "" if v is None else f"{v}{suf}"    # noqa: E731
        return [name, size, r["variante"], str(r["anzahl"]), f(r["prozent"]), f(r["note"]), f(r["sekunden"]),
                f"{r['von']} – {r['bis']}"]

    def selected(self) -> list[str]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.checkState(0) == Qt.CheckState.Checked and it.flags() & Qt.ItemFlag.ItemIsEnabled:
                out.append(it.data(0, Qt.ItemDataRole.UserRole))
        return out

    def size_of(self, names: list[str]) -> int:
        blobs = {b for m in self.models if m["name"] in names for b in m["blobs"]}
        return sum(b.stat().st_size for b in blobs if b.exists())

    @property
    def mode(self) -> str:
        """'datei' (Modell-Dateien mitnehmen) oder 'internet' (nur die Liste; auf dem neuen Rechner laden)."""
        return self.cb_mode.currentData() or "datei"

    def _update_total(self) -> None:
        names = self.selected()
        if not hasattr(self, "cb_mode"):
            return
        how = (" – werden auf dem neuen Rechner aus dem Internet geladen" if self.mode == "internet"
               else " (gemeinsame Bausteine nur einmal)")
        self.total.setText(f"{len(names)} Modell(e), zusammen {modelpack.size_text(self.size_of(names))}{how}."
                           if names else "Kein Modell gewählt.")

    def _accept(self) -> None:
        st = Settings.load()
        st.ki_export_messungen = self.last.value()
        if self.cb_mode.isVisible() or not self.cb_mode.isHidden():
            st.ki_export_art = self.mode
        st.save()
        self.accept()
