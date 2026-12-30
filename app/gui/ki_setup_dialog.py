"""KI einrichten: Ausstattung dieses PCs pruefen, passende Modelle vorschlagen und auf Wunsch installieren.

Aufruf: KI > KI einrichten… und am Schluss des Setups (Rechnungs-Sortierer.exe --ki-einrichten). Die Empfehlung
kommt aus app.llm.recommend; installiert wird Ollama (app.system_check.install) und die angekreuzten Modelle
(app.llm.ollama.pull_model, mit Fortschritt und Abbrechen). Danach wird das gewaehlte Modell als Text- und
Bildmodell eingestellt und - auf Wunsch - die KI eingeschaltet ('nur wenn unsicher').

Alles Langsame (Ausstattung lesen, Groessen von ollama.com holen, Installieren) laeuft in eigenen Threads; das
Fenster bleibt bedienbar.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from app import debuglog

COLS = ["Modell", "Vorschlag", "Qualität", "läuft auf", "pro Seite", "Download", "Hinweis"]
ROLE_TEXT = {"empfohlen": "★ empfohlen", "schneller": "schneller", "genauer": "genauer (langsamer)"}


class _Bridge(QObject):
    """Meldungen aus den Threads in den Fenster-Thread."""
    ready = Signal(object)                  # (HwInfo, Plan) oder Fehlertext
    log = Signal(str)
    progress = Signal(str, object, object)  # Modell, fertig, gesamt (Bytes; object: Qt-int endet bei 2.1 GB)
    done = Signal(bool, object)             # ok, Liste der geladenen Modelle


class KiSetupDialog(QDialog):
    def __init__(self, parent=None, settings=None, preselect: list[str] | None = None):
        super().__init__(parent)
        from app.settings import Settings
        self.settings = settings or Settings.load()
        self.preselect = [n for n in (preselect or []) if n]
        self.info = self.plan = None
        self.stop = False
        self.loaded: list[str] = []
        self._collect_thread: threading.Thread | None = None
        self._install_thread: threading.Thread | None = None
        self.setWindowTitle("KI einrichten – passende Modelle für diesen PC")
        self.resize(980, 640)
        self.bridge = _Bridge()
        self.bridge.ready.connect(self._ready)
        self.bridge.log.connect(self._log)
        self.bridge.progress.connect(self._progress)
        self.bridge.done.connect(self._done)

        lay = QVBoxLayout(self)
        intro = QLabel("Die KI hilft bei unsicheren Dokumenten (Lieferant, Leistung, Scans ohne Text). Sie läuft "
                       "lokal auf diesem PC – nichts verlässt den Rechner. Welche Modelle passen, hängt von "
                       "Grafikkarte und Arbeitsspeicher ab. Die App funktioniert auch ohne KI.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.lbl_hw = QLabel("Ausstattung dieses PCs wird geprüft …")
        self.lbl_hw.setWordWrap(True)
        self.lbl_hw.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.lbl_hw)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("font-weight: bold")
        lay.addWidget(self.lbl_summary)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(COLS)
        self.tree.setRootIsDecorated(False)
        self.tree.itemChanged.connect(lambda *a: self._update_use())
        lay.addWidget(self.tree, 1)
        note = QLabel("Zeiten: geschätzt je Seite mit geladenem Modell; die erste Anfrage dauert länger. Die KI "
                      "arbeitet im Hintergrund, die Liste ist sofort da. Mehrere Modelle lassen sich später unter "
                      "KI › KI-Modelle vergleichen… an eigenen Dokumenten prüfen.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #555")
        lay.addWidget(note)
        self.chk_ollama = QCheckBox("Ollama (KI-Laufzeit) installieren – aus dem Internet, ca. 1 GB")
        self.chk_ollama.setChecked(True)
        self.chk_ollama.hide()
        lay.addWidget(self.chk_ollama)
        row = QHBoxLayout()
        row.addWidget(QLabel("Danach einstellen als Text- und Bildmodell:"))
        self.cb_use = QComboBox()
        self.cb_use.setMinimumWidth(240)
        row.addWidget(self.cb_use)
        self.chk_on = QCheckBox("KI einschalten (nur wenn unsicher)")
        self.chk_on.setChecked(True)
        row.addWidget(self.chk_on)
        row.addStretch(1)
        lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumHeight(120)
        self.out.hide()
        lay.addWidget(self.out)
        btns = QHBoxLayout()
        self.btn_google = QPushButton("Weitere Vorschläge (Google)…")
        self.btn_google.setToolTip("Öffnet Google im KI-Modus mit der Ausstattung dieses PCs (wie KI › PC-Ausstattung)")
        self.btn_google.clicked.connect(self.open_google)
        self.btn_google.setEnabled(False)
        btns.addWidget(self.btn_google)
        btns.addStretch(1)
        self.btn_install = QPushButton("Installieren und einstellen")
        self.btn_install.setDefault(True)
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self.install)
        btns.addWidget(self.btn_install)
        self.btn_close = QPushButton("Später")
        self.btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_close)
        lay.addLayout(btns)
        self._collect_thread = threading.Thread(target=self._collect, daemon=True, name="ki-einrichten")
        self._collect_thread.start()

    # ------------------------------------------------------------ Ausstattung und Vorschlag
    def _collect(self) -> None:
        from app import hwinfo
        from app.llm import recommend
        try:
            info = hwinfo.collect(self.settings)
            names = [m.name for m in recommend.CATALOG] + [n for n in self.preselect
                                                           if n not in {m.name for m in recommend.CATALOG}]
            sizes = recommend.fetch_sizes(names, timeout=4)
            catalog = recommend.with_sizes(sizes)
            for n in self.preselect:                          # vom Administrator vorgegeben (Programm bauen)
                if n not in {m.name for m in catalog}:
                    catalog.append(recommend.Model(n, sizes.get(n, 4.0), 3.0, "vorgegeben"))
            self.bridge.ready.emit((info, recommend.plan(info, catalog=catalog)))
        except Exception as e:                                # noqa: BLE001 - im Fenster zeigen
            self.bridge.ready.emit(f"Ausstattung konnte nicht gelesen werden: {type(e).__name__}: {e}")

    def wait_ready(self, timeout: float = 30) -> None:
        """Tests: warten, bis Ausstattung und Vorschlag da sind."""
        if self._collect_thread:
            self._collect_thread.join(timeout)
        QApplication.processEvents()

    def _ready(self, res) -> None:
        if isinstance(res, str):
            self.lbl_hw.setText(res)
            return
        from app import hwinfo
        self.info, self.plan = res
        debuglog.log("KI einrichten", uebersicht=hwinfo.summary(self.info), vorschlag=self.plan.summary)
        gpu = "; ".join(f"{g.name} ({'Onboard' if g.shared else f'{g.vram_gb:g} GB' if g.vram_gb else '?'})"
                        for g in self.info.gpus) or "keine"
        ram = f"{self.info.ram_gb:g} GB" if self.info.ram_gb else "unbekannt"
        self.lbl_hw.setText(f"<b>Dieser PC:</b> {self.info.cpu} ({self.info.threads or '?'} Threads) · "
                            f"Arbeitsspeicher {ram} · Grafik: {gpu} · {self.info.ollama}"
                            + (f" · frei für Modelle {self.info.disk_free_gb:g} GB" if self.info.disk_free_gb is not None
                               else ""))
        self.lbl_summary.setText(self.plan.summary)
        self.tree.blockSignals(True)
        self.tree.clear()
        for c in self.plan.choices:
            it = QTreeWidgetItem([c.model.name, ROLE_TEXT.get(c.role, ""), c.stars, c.where or "passt nicht",
                                  c.speed, f"{c.model.size_gb:g} GB",
                                  ("installiert · " if c.installed else "") + (c.model.note if c.fits else c.reason)])
            it.setData(0, Qt.ItemDataRole.UserRole, c.model.name)
            flags = it.flags() | Qt.ItemFlag.ItemIsUserCheckable
            if not c.fits:
                flags &= ~Qt.ItemFlag.ItemIsEnabled
            it.setFlags(flags)
            want = c.fits and self.plan.enough_ram and (c.role == "empfohlen" or c.model.name in self.preselect)
            it.setCheckState(0, Qt.CheckState.Checked if want else Qt.CheckState.Unchecked)
            if c.role == "empfohlen":
                for k in range(len(COLS)):
                    f = it.font(k)
                    f.setBold(True)
                    it.setFont(k, f)
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)
        for k in range(len(COLS)):
            self.tree.resizeColumnToContents(k)
        no_ollama = "nicht installiert" in self.info.ollama
        self.chk_ollama.setVisible(no_ollama)
        self.chk_ollama.setChecked(no_ollama and self.plan.enough_ram)
        if "nicht erreichbar" in self.info.ollama:
            self.out.show()
            self.out.appendPlainText("Ollama ist installiert, läuft aber nicht – wird beim Installieren gestartet.")
        self.chk_on.setChecked(self.plan.enough_ram)
        self.btn_google.setEnabled(True)
        self.btn_install.setEnabled(True)
        self._update_use()

    def checked(self) -> list[str]:
        out = []
        for k in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(k)
            if it.checkState(0) == Qt.CheckState.Checked:
                out.append(it.data(0, Qt.ItemDataRole.UserRole))
        return out

    def set_checked(self, names: list[str]) -> None:
        for k in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(k)
            if it.flags() & Qt.ItemFlag.ItemIsEnabled:
                it.setCheckState(0, Qt.CheckState.Checked if it.data(0, Qt.ItemDataRole.UserRole) in names
                                 else Qt.CheckState.Unchecked)

    def _update_use(self) -> None:
        """Auswahl 'einstellen als': angekreuzte und schon installierte Modelle, Empfehlung zuerst."""
        cur = self.cb_use.currentText()
        names = self.checked() + [m for m in (self.info.models if self.info else []) if m not in self.checked()]
        rec = self.plan.recommended.model.name if self.plan and self.plan.recommended else ""
        if rec in names:
            names.remove(rec)
            names.insert(0, rec)
        self.cb_use.blockSignals(True)
        self.cb_use.clear()
        self.cb_use.addItems(names)
        if cur in names:
            self.cb_use.setCurrentText(cur)
        elif self.checked():
            self.cb_use.setCurrentText(rec if rec in self.checked() else self.checked()[0])
        self.cb_use.blockSignals(False)

    def open_google(self) -> str:
        from app import hwinfo
        if not self.info:
            return ""
        url = hwinfo.google_url(hwinfo.google_prompt(self.info))
        QDesktopServices.openUrl(QUrl(url))
        return url

    # ------------------------------------------------------------ Installieren
    def install(self, wait: bool = False) -> None:
        """Ollama (falls angekreuzt) und die angekreuzten, noch fehlenden Modelle installieren."""
        have = set(self.info.models if self.info else [])
        names = [n for n in self.checked() if n not in have]
        need_ollama = not self.chk_ollama.isHidden() and self.chk_ollama.isChecked()
        self.btn_install.setEnabled(False)
        self.tree.setEnabled(False)
        self.btn_close.setText("Abbrechen")
        self.out.show()
        self.bar.show()
        self.bar.setRange(0, 0)
        self.stop = False
        if not names and not need_ollama:
            self._log("Alle gewählten Modelle sind schon installiert.")
            self._done(True, [])
            return
        self._log("Wird installiert: " + ", ".join((["Ollama"] if need_ollama else []) + names))
        self._install_thread = threading.Thread(target=self._install, args=(names, need_ollama), daemon=True,
                                                name="ki-installieren")
        self._install_thread.start()
        if wait:
            self.wait_installed()

    def wait_installed(self, timeout: float = 60) -> None:
        if self._install_thread:
            self._install_thread.join(timeout)
        QApplication.processEvents()

    def _install(self, names: list[str], need_ollama: bool) -> None:
        from app import system_check
        from app.llm import modelpack, ollama
        log = self.bridge.log.emit
        try:
            if need_ollama:
                log("Ollama wird installiert (Windows fragt evtl. nach) …")
                if not system_check.install("ollama", log=log):
                    self.bridge.done.emit(False, [])
                    return
            exe = modelpack.find_ollama()
            if not exe:
                log("Ollama nicht gefunden – bitte https://ollama.com/download installieren und hier erneut "
                    "‹Installieren› wählen.")
                self.bridge.done.emit(False, [])
                return
            if not modelpack.ensure_server(exe, wait=60):
                log("Ollama startet nicht – bitte Ollama aus dem Startmenü starten und erneut versuchen.")
                self.bridge.done.emit(False, [])
                return
            loaded = []
            for n in names:
                if self.stop:
                    break
                log(f"{n} wird geladen …")
                ok, msg = ollama.pull_model(self.settings, n,
                                            progress=lambda st, d, t, n=n: self.bridge.progress.emit(n, d, t),
                                            cancelled=lambda: self.stop)
                log(("✔ " if ok else "⚠ ") + msg)
                if ok:
                    loaded.append(n)
            self.bridge.done.emit(not self.stop and len(loaded) == len(names), loaded)
        except Exception as e:                                # noqa: BLE001
            log(f"Fehler: {type(e).__name__}: {e}")
            self.bridge.done.emit(False, [])

    def _log(self, text: str) -> None:
        self.out.show()
        self.out.appendPlainText(text)

    def _progress(self, name: str, done: int, total: int) -> None:
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / total))
            self.bar.setFormat(f"{name}: {done / 1e9:.1f} von {total / 1e9:.1f} GB")
        else:
            self.bar.setRange(0, 0)

    def _done(self, ok: bool, loaded) -> None:
        self.loaded = list(loaded or [])
        self.bar.hide()
        self.btn_close.setText("Schliessen")
        have = set(self.info.models if self.info else []) | set(self.loaded)
        use = self.cb_use.currentText()
        if use and use in have:
            self.apply_settings(use, self.chk_on.isChecked())
            self._log(f"Eingestellt: {use} als Text- und Bildmodell"
                      + (", KI eingeschaltet (nur wenn unsicher)." if self.chk_on.isChecked() else "."))
        elif use:
            self._log(f"{use} ist nicht installiert – Einstellung nicht geändert.")
        self._log("Fertig." if ok else "Nicht alles hat geklappt – siehe oben. ‹Installieren› versucht es erneut.")
        self.tree.setEnabled(True)
        self.btn_install.setEnabled(True)
        if ok:
            self.btn_install.setText("Erneut installieren")

    def apply_settings(self, model: str, switch_on: bool) -> None:
        """Modell als Text- und Bildmodell einstellen, KI auf 'nur wenn unsicher' (wenn sie aus war)."""
        from app.settings import Settings
        values = {"ollama_model": model, "ollama_vision_model": model}
        st = Settings.load()
        if switch_on and st.ki_modus == "aus":
            values["ki_modus"] = "auto"
        win = self.parent()
        if win is not None and hasattr(win, "_save_setting"):
            win._save_setting(**values)
            if "ki_modus" in values and hasattr(win, "set_ki_mode"):
                win.set_ki_mode("auto")
                for mode, act in getattr(win, "ki_actions", {}).items():
                    act.setChecked(mode == "auto")
        else:
            for k, v in values.items():
                setattr(st, k, v)
            st.save()
        for k, v in values.items():
            setattr(self.settings, k, v)

    def reject(self) -> None:
        if self._install_thread and self._install_thread.is_alive():
            self.stop = True                                  # Download haelt beim naechsten Block an
            self._log("Wird abgebrochen …")
        super().reject()


def run_standalone(preselect_file: str | None = None) -> int:
    """Rechnungs-Sortierer.exe --ki-einrichten [--modelle-liste DATEI] (am Schluss des Setups)."""
    from pathlib import Path
    from app import datadir, defaults, shared
    for fn in (datadir.adopt_previous, defaults.apply_first_start, shared.first_start_import):
        try:                                                  # wie beim ersten Start: Standard-Einstellungen zuerst
            fn()
        except Exception:                                     # noqa: BLE001 - KI einrichten trotzdem anbieten
            pass
    pre = []
    if preselect_file and Path(preselect_file).exists():
        from app.llm.modelpack import read_list
        pre = read_list(Path(preselect_file))
    dlg = KiSetupDialog(None, preselect=pre)
    dlg.exec()
    return 0
