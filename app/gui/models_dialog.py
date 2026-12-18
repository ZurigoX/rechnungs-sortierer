"""Dialog 'KI-Modelle mitnehmen': installierte Ollama-Modelle mit Groesse und Durchschnittswerten aus den
KI-Vergleichen (ueber die letzten X Messungen) - auswaehlen, welche ins Paket kommen."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QSpinBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from app.llm import modelpack
from app.settings import Settings

COLS = ["Modell", "Grösse", "Variante", "Messungen", "Treffer % Ø", "Note Ø", "Sekunden Ø", "Zeitraum"]


class ModelsDialog(QDialog):
    def __init__(self, parent=None, models: list[dict] | None = None, preselect: list[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("KI-Modelle mitnehmen")
        self.resize(900, 460)
        st = Settings.load()
        self.models = models if models is not None else modelpack.list_models()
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
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Ollama-Modelle in {modelpack.models_dir()} – angehakte kommen ins Paket und werden "
                             "auf dem neuen Rechner ohne Internet eingespielt."))
        lay.addLayout(top)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.total)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Mitnehmen")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._checked = {m["name"] for m in self.models if m["name"] in pre}
        self.refresh()

    def refresh(self) -> None:
        from app.llm.ratings import summary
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
            if not m["vollstaendig"]:
                it.setText(1, it.text(1) + " (unvollständig)")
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
            if it.checkState(0) == Qt.CheckState.Checked:
                out.append(it.data(0, Qt.ItemDataRole.UserRole))
        return out

    def size_of(self, names: list[str]) -> int:
        blobs = {b for m in self.models if m["name"] in names for b in m["blobs"]}
        return sum(b.stat().st_size for b in blobs if b.exists())

    def _update_total(self) -> None:
        names = self.selected()
        self.total.setText(f"{len(names)} Modell(e), zusammen {modelpack.size_text(self.size_of(names))} "
                           "(gemeinsame Bausteine nur einmal)." if names else "Kein Modell gewählt.")

    def _accept(self) -> None:
        st = Settings.load()
        st.ki_export_messungen = self.last.value()
        st.save()
        self.accept()
