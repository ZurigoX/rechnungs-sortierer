"""KI fragen und KI-Modelle vergleichen (Knopf 'KI fragen' bzw. Menue KI > KI-Modelle vergleichen...).

Uebernehmen: In der Tabelle je Feld auf den gewuenschten Wert klicken (✔ = wird uebernommen, Klick auf
'Aktuell' = behalten). Leere Felder der Maske werden mit dem ersten vorhandenen Vorschlag vorbelegt.
'Übernehmen' setzt die angekreuzten Werte (Rueckgaengig mit Strg+Z). Modellauswahl und Variante werden
fuer das naechste 'KI fragen' gemerkt.

Links die installierten Ollama-Modelle zum Ankreuzen (alle oder einzelne), dazu die Variante:
mit Seitenbild, nur Text oder beides. Jedes gewaehlte Modell wird fuer das aktuelle Dokument gefragt; rechts
steht je Modell eine Spalte neben den aktuellen Werten der Maske:

    gruen   = gleich wie aktuell          hellgruen = aehnlich (z. B. 'UBS' / 'UBS Switzerland AG')
    rot     = anders                      grau      = keine Angabe

Im Spaltenkopf steht die Trefferzahl (gleiche/aehnliche Werte von den Feldern, die in der Maske gefuellt
sind). Sind die Werte in der Maske richtig, zeigt das, welches Modell dieses Dokument am besten versteht.
Ein Modell laesst sich direkt als Text- oder Bildmodell uebernehmen.

Bewerten: in der letzten Zeile je Modell eine Note 1-5 waehlen (optional) und 'Bewertung speichern'. Gespeichert
werden Trefferzahl, Felder, Dauer und Note (app.llm.ratings); 'Auswertung…' zeigt je Modell den Durchschnitt
aus den letzten X Bewertungen.

Modelle, die laut Ollama keine Bilder verstehen, werden bei 'mit Bild' nur mit Text gefragt.
"""
from __future__ import annotations

import re
import time

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.gui.ki_dialog import proposal

APPLY = ["Empfaenger", "Typ", "Lieferant", "Leistungsart", "Leistung", "Zusatz", "Nummer", "Datum",
         "Leistungsdatum", "Betrag", "Waehrung"]
LABELS = {"Empfaenger": "Empfänger", "Waehrung": "Währung"}
ROWS = APPLY + ["Sicherheit", "Sekunden", "Hinweis", "Note (1–5)"]
NOTE_ROW = len(ROWS) - 1
MARK = "✔ "
NOTES = ["–", "1 schlecht", "2", "3", "4", "5 sehr gut"]
COMPARED = [f for f in APPLY if f != "Zusatz"]      # Zusatz ist Geschmackssache: nicht bewertet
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


class ModelLoader(QThread):
    """Modell-Liste und Faehigkeiten von Ollama holen - ausserhalb der Oberflaeche (die bleibt bedienbar)."""

    done = Signal(object)                   # (Namen, {Name: Faehigkeiten}, Hinweis) oder Fehlertext

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings

    def run(self) -> None:
        from app.llm import ollama
        try:
            names = ollama.list_models(self.settings)
            caps = ollama.cached_capabilities(self.settings, names)
            self.done.emit((names, caps, ollama.hidden_text()))
        except ollama.OllamaUnavailable as e:
            self.done.emit(str(e))
        except Exception as e:                                  # nie das Fenster blockieren
            self.done.emit(f"Modelle konnten nicht geladen werden: {type(e).__name__}: {e}")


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
            if g and g.supplier:
                from app.recognition.supplier import match_known
                vals["Lieferant"] = match_known(g.supplier, self.session.known_folders()) or g.supplier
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
    applyValues = Signal(object)            # {Feld: Wert} zum Uebernehmen

    def __init__(self, session, row: int, parent=None, autostart: bool = False):
        super().__init__(parent)
        self.picks: dict[str, int] = {}     # Feld -> Spalte, deren Wert uebernommen wird
        self.touched: set[str] = set()      # von Hand gewaehlt: nicht mehr automatisch vorbelegen
        self.session, self.row = session, row
        self.worker: CompareWorker | None = None
        self.jobs: list[tuple[str, str, str]] = []
        self.vision: dict[str, bool | None] = {}
        d = session.docs[row]
        self.current = {k: d.values.get(k, "") for k in APPLY}
        self.setWindowTitle(f"KI fragen – {d.label}")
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
        self.btn_default = QPushButton("Als Standard merken")
        self.btn_default.setToolTip("Die angekreuzten Modelle sind künftig bei «KI fragen» angekreuzt "
                                    "(auch: KI › KI fragen: Standard-Modelle…)")
        self.btn_default.clicked.connect(self.remember_default)
        left.addWidget(self.btn_default)
        left.addWidget(QLabel("Variante"))
        left.addWidget(self.variant)
        left.addWidget(self.btn_start)
        left.addWidget(self.status)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(300)

        self.table = QTableWidget(len(ROWS), 1)
        self.table.setVerticalHeaderLabels([LABELS.get(r, r) for r in ROWS])
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.setHorizontalHeaderLabels(["Aktuell (Maske)"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectColumns)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setDefaultSectionSize(190)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        for r, k in enumerate(ROWS):
            self.table.setItem(r, 0, QTableWidgetItem(self.current.get(k, "")))
        self.results: dict[int, dict] = {}
        self.run_id = ""
        self.btn_save = QPushButton("Bewertung speichern")
        self.btn_save.setToolTip("Treffer, Felder, Dauer und Note je Modell speichern (zuerst die Maske korrigieren).\n"
                                 "Nochmals speichern ersetzt die Bewertung dieses Laufs.")
        self.btn_save.clicked.connect(self.save_ratings)
        self.btn_save.setEnabled(False)
        self.btn_stats = QPushButton("Auswertung…")
        self.btn_stats.clicked.connect(self.show_stats)
        self.btn_text = QPushButton("Als Textmodell verwenden")
        self.btn_image = QPushButton("Als Bildmodell verwenden")
        self.btn_text.clicked.connect(lambda: self._use("text"))
        self.btn_image.clicked.connect(lambda: self._use("bild"))
        close = QPushButton("Schliessen")
        close.clicked.connect(self.reject)
        self.btn_apply = QPushButton("Übernehmen")
        self.btn_apply.setDefault(True)
        self.btn_apply.setToolTip("Die mit ✔ markierten Werte in die Maske übernehmen (Rückgängig mit Strg+Z)")
        self.btn_apply.clicked.connect(self.apply)
        hint = QLabel("Wert anklicken = übernehmen (✔), «Aktuell» anklicken = behalten. Grün = gleich wie aktuell, "
                      "hellgrün = ähnlich, rot = anders.")
        hint.setWordWrap(True)
        bb = QHBoxLayout()
        bb.addWidget(self.btn_save)
        bb.addWidget(self.btn_stats)
        bb.addWidget(self.btn_text)
        bb.addWidget(self.btn_image)
        bb.addStretch(1)
        bb.addWidget(self.btn_apply)
        bb.addWidget(close)
        right = QVBoxLayout()
        right.addWidget(self.table, 1)
        right.addWidget(hint)
        right.addLayout(bb)
        main = QHBoxLayout(self)
        main.addWidget(lw)
        main.addLayout(right, 1)
        self._update_buttons()
        self._update_apply()
        self._autostart = autostart
        self.load_models()

    # ---------------------------------------------------------------- Modelle
    def load_models(self) -> None:
        """Modelle im Hintergrund laden (Ollama fragen) - das Fenster ist sofort da und bedienbar."""
        self.models.clear()
        self.models_loaded = False
        self.btn_start.setEnabled(False)
        self.status.setText("Modelle werden geladen …")
        self._load_t0 = time.time()
        self.loader = ModelLoader(self.session.settings)
        _RUNNING.append(self.loader)
        self.loader.finished.connect(lambda l=self.loader: _RUNNING.remove(l) if l in _RUNNING else None)
        self.loader.done.connect(self._models_loaded)
        self.loader.start()

    def wait_models(self, timeout: float = 15) -> bool:
        """Warten, bis die Modelle geladen sind (fuer Tests und Kommandozeile)."""
        from PySide6.QtWidgets import QApplication
        end = time.time() + timeout
        while not self.models_loaded and time.time() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()
        return self.models_loaded

    def _models_loaded(self, data) -> None:
        from app import debuglog
        self.models_loaded = True
        st = self.session.settings
        if isinstance(data, str):                                 # Ollama nicht erreichbar
            self.status.setText(data)
            self.btn_start.setEnabled(False)
            debuglog.log("KI fragen: Modelle laden fehlgeschlagen", fehler=data)
            return
        names, caps, hidden = data
        for n in names:
            c = caps.get(n)
            if c is not None and "completion" not in c:            # z. B. Embedding-Modelle
                continue
            self.vision[n] = None if c is None else ("vision" in c)
            it = QListWidgetItem(n + ("  (Bild)" if self.vision[n] else ""))
            it.setData(Qt.ItemDataRole.UserRole, n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            self.models.addItem(it)
        standard = [m for m in (getattr(st, "ki_fragen_standard", None) or []) if m in self.vision]
        remembered = [m for m in (getattr(st, "ki_fragen_modelle", None) or []) if m in self.vision]
        wanted = (standard or remembered
                  or [m for m in (st.ollama_vision_model, st.ollama_model) if m in self.vision][:1])
        for k in range(self.models.count()):
            if self.models.item(k).data(Qt.ItemDataRole.UserRole) in wanted:
                self.models.item(k).setCheckState(Qt.CheckState.Checked)
        idx = self.variant.findData(getattr(st, "ki_fragen_variante", "bild") or "bild")
        self.variant.setCurrentIndex(max(idx, 0))
        self.btn_start.setEnabled(True)
        self.status.setText((f"{self.models.count()} Modelle installiert." if self.models.count()
                             else "Keine Modelle installiert (ollama pull …).") + (f"\n{hidden}" if hidden else ""))
        debuglog.log("KI fragen: Modelle geladen", sekunden=round(time.time() - self._load_t0, 3),
                     modelle=self.models.count())
        if self._autostart and self.chosen():           # 'KI fragen': gleich starten
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.start)
            self._autostart = False

    def remember_default(self) -> list[str]:
        """Angekreuzte Modelle als Standard fuer 'KI fragen' speichern."""
        from app.settings import Settings
        models = self.chosen()
        st = Settings.load()
        st.ki_fragen_standard = list(models)
        st.save()
        self.session.settings.ki_fragen_standard = list(models)
        self.status.setText("Standard für «KI fragen»: " + (", ".join(models) if models else "(keiner – zuletzt "
                                                              "gewählte)"))
        return models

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
        import uuid
        self.jobs = plan_jobs(models, self.variant.currentData(), self.vision)
        self.results, self.run_id = {}, uuid.uuid4().hex[:12]
        self.picks = {f: c for f, c in self.picks.items() if c == 0}
        self.touched.clear()
        self._remember_choice(models, self.variant.currentData())
        self.btn_save.setEnabled(False)
        self.table.setColumnCount(1 + len(self.jobs))
        self.table.setHorizontalHeaderLabels(["Aktuell (Maske)"] + [j[0] for j in self.jobs])
        for c in range(1, 1 + len(self.jobs)):
            for r in range(len(ROWS)):
                self.table.setItem(r, c, QTableWidgetItem("…" if r == 0 else ""))
            box = QComboBox()
            box.addItems(NOTES)
            box.setToolTip("Eigene Note für dieses Modell bei diesem Dokument (optional)")
            self.table.setCellWidget(NOTE_ROW, c, box)
        self.btn_start.setText("Anhalten")
        self.status.setText(f"Frage {self.jobs[0][0]} … (das erste Laden eines Modells dauert)")
        from app import debuglog
        debuglog.log("KI fragen: Vergleich gestartet", modelle=[j[0] for j in self.jobs])
        self.worker = CompareWorker(self.session, self.row, self.jobs)
        _RUNNING.append(self.worker)
        self.worker.finished.connect(lambda w=self.worker: _RUNNING.remove(w) if w in _RUNNING else None)
        self.worker.result.connect(self._result)
        self.worker.finishedAll.connect(self._finished)
        self.worker.start()

    def _result(self, k: int, name: str, vals: dict) -> None:
        col = k + 1
        self.results[k] = vals
        self.btn_save.setEnabled(True)
        for r, key in enumerate(ROWS[:NOTE_ROW]):
            v = vals.get(key, "")
            it = QTableWidgetItem(v)
            it.setData(Qt.ItemDataRole.UserRole, v)
            it.setToolTip(v)
            if key in COMPARED and self.current.get(key):
                it.setBackground(QBrush({"gleich": GREEN, "aehnlich": LIGHT, "anders": RED,
                                         "leer": GREY}[similarity(self.current[key], v, key)]))
            self.table.setItem(r, col, it)
        hits, n = score(self.current, vals)
        self.table.horizontalHeaderItem(col).setText(f"{name}\n{hits}/{n}" if n else name)
        for f in APPLY:                     # leere Felder: ersten Vorschlag vorbelegen
            if not self.current.get(f) and f not in self.picks and f not in self.touched and self._usable(f, vals.get(f)):
                self.picks[f] = col
                self._render_pick(f)
        self._update_apply()
        if k + 1 < len(self.jobs):
            self.status.setText(f"Frage {self.jobs[k + 1][0]} …")

    def _finished(self, _err: str) -> None:
        self.btn_start.setText("Vergleich starten")
        done = len(self.results)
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

    # ---------------------------------------------------------------- uebernehmen (Werte)
    def _usable(self, field: str, value: str | None) -> bool:
        if not value:
            return False
        if field == "Leistungsart":
            return value in self.session.categories
        if field == "Empfaenger":
            return value in self.session.recipient_names()
        return True

    def _value(self, field: str, col: int) -> str:
        it = self.table.item(ROWS.index(field), col)
        if it is None:
            return ""
        v = it.data(Qt.ItemDataRole.UserRole)
        return v if isinstance(v, str) else it.text()

    def _render_pick(self, field: str) -> None:
        r = ROWS.index(field)
        for c in range(self.table.columnCount()):
            it = self.table.item(r, c)
            if it is None:
                continue
            raw = self._value(field, c) if c else self.current.get(field, "")
            chosen = self.picks.get(field) == c
            it.setText((MARK + raw) if chosen and raw else raw)
            f = it.font()
            f.setBold(chosen)
            it.setFont(f)

    def pick(self, field: str, col: int) -> None:
        """Wert dieser Spalte fuer das Feld waehlen (Spalte 0 = aktuellen Wert behalten)."""
        if field not in APPLY:
            return
        self.touched.add(field)
        if col == 0 or self.picks.get(field) == col or not self._usable(field, self._value(field, col)):
            self.picks.pop(field, None)
        else:
            self.picks[field] = col
        self._render_pick(field)
        self._update_apply()

    def _cell_clicked(self, r: int, c: int) -> None:
        if r < len(APPLY):
            self.pick(APPLY[r], c)

    def chosen_values(self) -> dict[str, str]:
        out = {}
        for f, c in self.picks.items():
            v = self._value(f, c) if c else ""
            if v and v != self.current.get(f, ""):
                out[f] = v
        return out

    def _update_apply(self) -> None:
        n = len(self.chosen_values())
        self.btn_apply.setText(f"Übernehmen ({n})" if n else "Übernehmen")
        self.btn_apply.setEnabled(bool(n))

    def apply(self) -> None:
        vals = self.chosen_values()
        if vals:
            self.applyValues.emit(vals)
            self.current.update(vals)                  # bewertet wird gegen die uebernommenen (richtigen) Werte
        self._auto_save()
        self.accept()

    def _auto_save(self) -> int:
        """Beim Uebernehmen und Schliessen die Bewertungen dieses Laufs selbst speichern (ersetzt eine schon
        gespeicherte Bewertung desselben Laufs)."""
        if not self.results or not self.run_id:
            return 0
        try:
            return self.save_ratings()
        except Exception:                              # nie das Schliessen verhindern
            return 0

    def _remember_choice(self, models: list[str], variant: str) -> None:
        from app.settings import Settings
        st = Settings.load()
        st.ki_fragen_modelle, st.ki_fragen_variante = list(models), variant
        st.save()
        self.session.settings.ki_fragen_modelle, self.session.settings.ki_fragen_variante = list(models), variant

    # ---------------------------------------------------------------- bewerten
    def note_of(self, col: int) -> int | None:
        box = self.table.cellWidget(NOTE_ROW, col)
        return box.currentIndex() if box is not None and box.currentIndex() > 0 else None

    def set_note(self, col: int, note: int) -> None:
        self.table.cellWidget(NOTE_ROW, col).setCurrentIndex(note)

    def save_ratings(self) -> int:
        """Ergebnisse dieses Laufs als Bewertungen speichern. Modelle ohne Antwort zaehlen mit 0 Treffern."""
        from app.llm import ratings
        entries = []
        for k, vals in sorted(self.results.items()):
            name, text_model, image_model = self.jobs[k]
            fields = {f: similarity(self.current[f], vals.get(f, ""), f) for f in COMPARED if self.current.get(f)}
            try:
                secs = float(str(vals.get("Sekunden", "")).split()[0])
            except (ValueError, IndexError):
                secs = None
            entries.append(ratings.make(self.run_id, self.session.docs[self.row].label, text_model,
                                        "Bild" if image_model else "Text", fields, secs, self.note_of(k + 1)))
        n = ratings.add(entries) if entries else 0
        self.status.setText(f"{n} Bewertungen gespeichert." if n else "Nichts zu speichern.")
        return n

    def show_stats(self) -> None:
        dlg = RatingsDialog(self)
        dlg.exec()

    def _stop_worker(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop = True
            self.worker.wait(500)

    def reject(self) -> None:
        self._stop_worker()
        self._auto_save()
        super().reject()

    def accept(self) -> None:
        self._stop_worker()
        super().accept()


class RatingsDialog(QDialog):
    """Auswertung der gespeicherten Bewertungen: je Modell Durchschnitt aus den letzten X."""

    COLS = ["Modell", "Variante", "Bewertungen", "Treffer %", "Note Ø", "Sekunden Ø"]

    def __init__(self, parent=None):
        from app.llm.ratings import FIELDS
        super().__init__(parent)
        self.setWindowTitle("KI-Modelle – Auswertung der Bewertungen")
        self.resize(1050, 420)
        self.fields = FIELDS
        self.last = QSpinBox()
        self.last.setRange(0, 1000)
        self.last.setValue(20)
        self.last.setSpecialValueText("alle")
        self.last.setSuffix(" Bewertungen je Modell")
        self.last.setToolTip("Durchschnitt aus den letzten X Bewertungen jedes Modells (0 = alle)")
        self.last.valueChanged.connect(lambda _: self.refresh())
        from PySide6.QtWidgets import QCheckBox
        self.only_installed = QCheckBox("nur installierte Modelle")
        self.only_installed.setChecked(True)
        self.only_installed.setToolTip("Bewertungen von Modellen, die auf diesem Rechner nicht (mehr) installiert "
                                       "sind, ausblenden")
        self.only_installed.toggled.connect(lambda _: self.refresh())
        self.installed = self._installed()
        self.table = QTableWidget(0, len(self.COLS) + len(FIELDS))
        self.table.setHorizontalHeaderLabels(self.COLS + [f"{f} %" for f in FIELDS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setSortingEnabled(True)
        self.info = QLabel("")
        b_clear = QPushButton("Bewertungen löschen…")
        b_clear.clicked.connect(self.clear)
        close = QPushButton("Schliessen")
        close.clicked.connect(self.accept)
        top = QHBoxLayout()
        top.addWidget(QLabel("Durchschnitt aus den letzten"))
        top.addWidget(self.last)
        top.addSpacing(20)
        top.addWidget(self.only_installed)
        top.addStretch(1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.info, 1)
        bottom.addWidget(b_clear)
        bottom.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(bottom)
        self.refresh()

    @staticmethod
    def _installed() -> set[str] | None:
        """Installierte Modelle; None, wenn Ollama nicht erreichbar ist (dann alles zeigen)."""
        from app.llm.ollama import OllamaUnavailable, list_models
        from app.settings import Settings
        try:
            return set(list_models(Settings.load(), timeout=3))
        except (OllamaUnavailable, Exception):
            return None

    def is_installed(self, model: str) -> bool:
        have = self.installed
        return have is None or model in have or model + ":latest" in have or model.removesuffix(":latest") in have

    def refresh(self) -> list[dict]:
        from app.llm.ratings import load, summary
        rows = summary(self.last.value())
        hidden = 0
        if self.only_installed.isChecked():
            keep = [r for r in rows if self.is_installed(r["modell"])]
            hidden, rows = len(rows) - len(keep), keep
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            vals = [row["modell"], row["variante"], row["anzahl"], row["prozent"], row["note"], row["sekunden"]] + \
                   [row["felder"].get(f) for f in self.fields]
            for c, v in enumerate(vals):
                it = QTableWidgetItem()
                if isinstance(v, (int, float)):
                    it.setData(Qt.ItemDataRole.DisplayRole, v)        # zahlenrichtig sortieren
                else:
                    it.setText("" if v is None else str(v))
                if c == 0:
                    it.setToolTip(f"{row['von']} bis {row['bis']}")
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()
        self.info.setText(f"{len(load())} Bewertungen gespeichert. Sortieren: Spaltenkopf anklicken."
                          + (f" {hidden} Modell(e) nicht installiert – ausgeblendet." if hidden else "")
                          + (" (Ollama nicht erreichbar: alle Modelle gezeigt.)" if self.installed is None else ""))
        return rows

    def clear(self) -> None:
        if QMessageBox.question(self, "Bewertungen", "Alle gespeicherten Bewertungen löschen?") == \
                QMessageBox.StandardButton.Yes:
            from app.llm.ratings import clear
            clear()
            self.refresh()
