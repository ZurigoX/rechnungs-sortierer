"""KI-Modelle vergleichen (Menue KI > KI-Modelle vergleichen...).

Links die installierten Ollama-Modelle zum Ankreuzen (alle oder einzelne), dazu die Variante:
mit Seitenbild, nur Text oder beides. Jedes gewaehlte Modell wird fuer das aktuelle Dokument gefragt; rechts
steht je Modell eine Spalte neben den aktuellen Werten der Maske:

    gruen   = gleich wie aktuell          hellgruen = aehnlich (z. B. 'UBS' / 'UBS Switzerland AG')
    rot     = anders                      grau      = keine Angabe

Im Spaltenkopf steht die Trefferzahl (gleiche/aehnliche Werte von den Feldern, die in der Maske gefuellt
sind). Sind die Werte in der Maske richtig, zeigt das, welches Modell dieses Dokument am besten versteht.
Ein Modell laesst sich direkt als Text- oder Bildmodell uebernehmen.

Modelle, die laut Ollama keine Bilder verstehen, werden bei 'mit Bild' nur mit Text gefragt.
"""
from __future__ import annotations

import re
import time

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from app.gui.ki_dialog import proposal

ROWS = ["Typ", "Lieferant", "Leistungsart", "Leistung", "Nummer", "Datum", "Betrag", "Sicherheit", "Sekunden",
        "Hinweis"]
COMPARED = ROWS[:7]
VARIANTS = [("bild", "mit Seitenbild (wenn das Modell Bilder versteht)"), ("text", "nur Text"),
            ("beides", "beides (mit und ohne Bild)")]
GREEN, LIGHT, RED, GREY = QColor("#c8f0c8"), QColor("#e6f7d9"), QColor("#f6cccc"), QColor("#eeeeee")


def _norm(v: str) -> str:
    v = (v or "").casefold()
    v = re.sub(r"\b(ag|gmbh|sa|ltd|inc|switzerland|schweiz)\b", "", v)
    return re.sub(r"[^0-9a-zäöü]", "", v)


def similarity(current: str, proposed: str, field: str) -> str:
    """'gleich', 'aehnlich', 'anders' oder 'leer' (Vorschlag fehlt)."""
    if not proposed:
        return "leer"
    if field == "Betrag":
        try:
            same = abs(float(current.replace("'", "")) - float(proposed.replace("'", ""))) < 0.005
            return "gleich" if same else "anders"
        except ValueError:
            pass
    a, b = _norm(current), _norm(proposed)
    if a == b or current.strip().casefold() == proposed.strip().casefold():
        return "gleich"
    if a and b and (a in b or b in a):
        return "aehnlich"
    return "anders"


def score(current: dict, values: dict) -> tuple[int, int]:
    """(Treffer, verglichene Felder): nur Felder, die in der Maske gefuellt sind."""
    keys = [k for k in COMPARED if current.get(k)]
    hits = sum(similarity(current[k], values.get(k, ""), k) in ("gleich", "aehnlich") for k in keys)
    return hits, len(keys)


def plan_jobs(models: list[str], variant: str, vision: dict[str, bool | None]) -> list[tuple[str, str, str]]:
    """[(Spaltenname, Textmodell, Bildmodell)]; Bildmodell '' = nur Text."""
    jobs = []
    for m in models:
        can_see = vision.get(m) is not False                  # unbekannt -> versuchen
        if variant in ("bild", "beides") and can_see:
            jobs.append((f"{m} (Bild)", m, m))
        if variant in ("text", "beides") or not can_see:
            if not any(j[0] == f"{m} (Text)" for j in jobs):
                jobs.append((f"{m} (Text)", m, ""))
    return jobs


_RUNNING: list = []     # laufende Vergleiche bleiben am Leben, auch wenn das Fenster schon zu ist


class CompareWorker(QThread):
    """Fragt nacheinander alle Modelle; meldet jedes Ergebnis sofort."""

    result = Signal(int, str, object)       # Spalte, Name, {Feld: Wert}
    finishedAll = Signal(str)               # Fehler (leer = ok)

    def __init__(self, session, row: int, jobs: list[tuple[str, str, str]], parent=None):
        super().__init__(parent)
        self.session, self.row, self.jobs, self.stop = session, row, jobs, False

    def run(self) -> None:
        from app.llm import ollama
        for k, (name, text_model, image_model) in enumerate(self.jobs):
            if self.stop:
                break
            t0 = time.time()
            try:
                g = self.session.ask_ki(self.row, with_image=bool(image_model), text_model=text_model,
                                        image_model=image_model)
            except ollama.OllamaUnavailable as e:
                self.result.emit(k, name, {"Hinweis": str(e), "Sekunden": f"{time.time() - t0:.0f}"})
                continue
            except Exception as e:                            # nichts darf den Vergleich abbrechen
                self.result.emit(k, name, {"Hinweis": f"{type(e).__name__}: {e}"})
                continue
            vals = proposal(g) if g else {}
            vals["Sekunden"] = f"{time.time() - t0:.1f}"
            if g:
                vals["Sicherheit"] = f"{g.confidence:.2f}"
                if image_model and not g.via_image:
                    vals["Hinweis"] = "ohne Bild"
            else:
                vals["Hinweis"] = ollama.last_problem or "keine Antwort"
            self.result.emit(k, name, vals)
        self.finishedAll.emit("")


class KiCompareDialog(QDialog):
    useModel = Signal(str, str)             # 'text' | 'bild', Modellname

    def __init__(self, session, row: int, parent=None):
        super().__init__(parent)
        self.session, self.row = session, row
        self.worker: CompareWorker | None = None
        self.jobs: list[tuple[str, str, str]] = []
        self.vision: dict[str, bool | None] = {}
        d = session.docs[row]
        self.current = {k: d.values.get(k, "") for k in COMPARED}
        self.setWindowTitle(f"KI-Modelle vergleichen – {d.label}")
        self.resize(1100, 560)

        self.models = QListWidget()
        self.models.setToolTip("Modelle zum Vergleich ankreuzen. (Bild) = versteht laut Ollama auch Bilder.")
        b_all, b_none = QPushButton("Alle"), QPushButton("Keine")
        b_all.clicked.connect(lambda: self._check_all(True))
        b_none.clicked.connect(lambda: self._check_all(False))
        self.variant = QComboBox()
        for key, label in VARIANTS:
            self.variant.addItem(label, key)
        self.variant.setToolTip("Mit Seitenbild sieht das Modell Logo und Aufbau; nur Text zeigt, was es allein "
                                "aus dem Text (mit Seitenaufbau) schliesst.")
        self.btn_start = QPushButton("Vergleich starten")
        self.btn_start.clicked.connect(self.start)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        left = QVBoxLayout()
        left.addWidget(QLabel("Modelle"))
        left.addWidget(self.models, 1)
        hb = QHBoxLayout()
        hb.addWidget(b_all)
        hb.addWidget(b_none)
        left.addLayout(hb)
        left.addWidget(QLabel("Variante"))
        left.addWidget(self.variant)
        left.addWidget(self.btn_start)
        left.addWidget(self.status)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(300)

        self.table = QTableWidget(len(ROWS), 1)
        self.table.setVerticalHeaderLabels(ROWS)
        self.table.setHorizontalHeaderLabels(["Aktuell (Maske)"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectColumns)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setDefaultSectionSize(190)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        for r, k in enumerate(ROWS):
            self.table.setItem(r, 0, QTableWidgetItem(self.current.get(k, "")))
        self.btn_text = QPushButton("Als Textmodell verwenden")
        self.btn_image = QPushButton("Als Bildmodell verwenden")
        self.btn_text.clicked.connect(lambda: self._use("text"))
        self.btn_image.clicked.connect(lambda: self._use("bild"))
        close = QPushButton("Schliessen")
        close.clicked.connect(self.reject)
        bb = QHBoxLayout()
        bb.addWidget(QLabel("Grün = gleich wie aktuell, hellgrün = ähnlich, rot = anders. "
                            "Spalte anklicken, um das Modell zu übernehmen."))
        bb.addStretch(1)
        for b in (self.btn_text, self.btn_image, close):
            bb.addWidget(b)
        right = QVBoxLayout()
        right.addWidget(self.table, 1)
        right.addLayout(bb)
        main = QHBoxLayout(self)
        main.addWidget(lw)
        main.addLayout(right, 1)
        self._update_buttons()
        self.load_models()

    # ---------------------------------------------------------------- Modelle
    def load_models(self) -> None:
        from app.llm.ollama import OllamaUnavailable, list_models, model_capabilities
        self.models.clear()
        st = self.session.settings
        try:
            names = list_models(st)
        except OllamaUnavailable as e:
            self.status.setText(str(e))
            self.btn_start.setEnabled(False)
            return
        for n in names:
            caps = model_capabilities(st, n)
            if caps is not None and "completion" not in caps:      # z. B. Embedding-Modelle
                continue
            self.vision[n] = None if caps is None else ("vision" in caps)
            it = QListWidgetItem(n + ("  (Bild)" if self.vision[n] else ""))
            it.setData(Qt.ItemDataRole.UserRole, n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            used = n in (st.ollama_model, st.ollama_vision_model)
            it.setCheckState(Qt.CheckState.Checked if used else Qt.CheckState.Unchecked)
            self.models.addItem(it)
        self.status.setText(f"{self.models.count()} Modelle installiert." if self.models.count()
                            else "Keine Modelle installiert (ollama pull …).")

    def _check_all(self, on: bool) -> None:
        for k in range(self.models.count()):
            self.models.item(k).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def chosen(self) -> list[str]:
        return [self.models.item(k).data(Qt.ItemDataRole.UserRole) for k in range(self.models.count())
                if self.models.item(k).checkState() == Qt.CheckState.Checked]

    # ---------------------------------------------------------------- Vergleich
    def start(self) -> None:
        if self.worker and self.worker.isRunning():          # zweiter Klick: anhalten
            self.worker.stop = True
            self.status.setText("Wird nach dem laufenden Modell angehalten …")
            return
        models = self.chosen()
        if not models:
            self.status.setText("Bitte mindestens ein Modell ankreuzen.")
            return
        self.jobs = plan_jobs(models, self.variant.currentData(), self.vision)
        self.table.setColumnCount(1 + len(self.jobs))
        self.table.setHorizontalHeaderLabels(["Aktuell (Maske)"] + [j[0] for j in self.jobs])
        for c in range(1, 1 + len(self.jobs)):
            for r in range(len(ROWS)):
                self.table.setItem(r, c, QTableWidgetItem("…" if r == 0 else ""))
        self.btn_start.setText("Anhalten")
        self.status.setText(f"Frage {self.jobs[0][0]} … (das erste Laden eines Modells dauert)")
        self.worker = CompareWorker(self.session, self.row, self.jobs)
        _RUNNING.append(self.worker)
        self.worker.finished.connect(lambda w=self.worker: _RUNNING.remove(w) if w in _RUNNING else None)
        self.worker.result.connect(self._result)
        self.worker.finishedAll.connect(self._finished)
        self.worker.start()

    def _result(self, k: int, name: str, vals: dict) -> None:
        col = k + 1
        for r, key in enumerate(ROWS):
            v = vals.get(key, "")
            it = QTableWidgetItem(v)
            it.setToolTip(v)
            if key in COMPARED and self.current.get(key):
                it.setBackground(QBrush({"gleich": GREEN, "aehnlich": LIGHT, "anders": RED,
                                         "leer": GREY}[similarity(self.current[key], v, key)]))
            self.table.setItem(r, col, it)
        hits, n = score(self.current, vals)
        self.table.horizontalHeaderItem(col).setText(f"{name}\n{hits}/{n}" if n else name)
        if k + 1 < len(self.jobs):
            self.status.setText(f"Frage {self.jobs[k + 1][0]} …")

    def _finished(self, _err: str) -> None:
        self.btn_start.setText("Vergleich starten")
        done = sum(1 for c in range(1, self.table.columnCount()) if self.table.item(len(ROWS) - 2, c)
                   and self.table.item(len(ROWS) - 2, c).text())
        self.status.setText(f"Fertig: {done} von {len(self.jobs)} Abfragen." if not self.worker.stop
                            else f"Angehalten nach {done} von {len(self.jobs)} Abfragen.")
        self._update_buttons()

    # ---------------------------------------------------------------- uebernehmen
    def selected_job(self):
        cols = {i.column() for i in self.table.selectedItems()} or {self.table.currentColumn()}
        col = min(cols) if cols else -1
        return self.jobs[col - 1] if 1 <= col <= len(self.jobs) else None

    def _update_buttons(self) -> None:
        job = self.selected_job()
        self.btn_text.setEnabled(bool(job))
        self.btn_image.setEnabled(bool(job) and self.vision.get(job[1]) is not False if job else False)

    def _use(self, kind: str) -> None:
        job = self.selected_job()
        if job:
            self.useModel.emit(kind, job[1])
            self.status.setText(f"{job[1]} wird als {'Text' if kind == 'text' else 'Bild'}modell verwendet.")

    def reject(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop = True
            self.worker.wait(500)
        super().reject()
