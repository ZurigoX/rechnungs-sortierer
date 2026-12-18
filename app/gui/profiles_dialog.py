"""Profilverwaltung: Profile anlegen, kopieren, umbenennen, loeschen, aktiv setzen und alle Angaben aendern.

Profil: Eingangsordner, Archiv, Ordner fuer Unbekanntes, Empfaenger, Dateinamen (Standard und je Typ).
Empfaenger: Name, Ablage, eigener Unbekannt-Ordner, weitere Schreibweisen, Adressen (je Zeile eine).
Standardprofil: wird beim Start immer geoeffnet; ohne Standardprofil das zuletzt verwendete.
Gespeichert wird erst mit OK (in settings.json); Abbrechen verwirft alle Aenderungen.
"""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from app.profiles import Profile, Recipient, load_profiles, save_profile
from app.settings import Settings
from app.storage.naming import PLACEHOLDERS, build_values, render

LAST = "Zuletzt verwendetes Profil"
# Beispielwerte fuer die Vorschau (Leistungsdatum leer: zeigt, dass leere Felder wegfallen)
SAMPLE = build_values(supplier="Swisscom", doctype="Rechnung", number="1664630880", date_iso="2026-12-04",
                      date_display="2026.12.04", service="Internet + TV", category="Telekommunikation",
                      amount="56.45", currency="CHF", recipient="Markus Zürcher")


def _missing_dir(path: Path, timeout: float = 3.0) -> bool:
    """Fehlt der Ordner? Mit Zeitlimit: antwortet ein Netzlaufwerk nicht, gilt er als vorhanden
    (sonst haengt der Dialog beim Schliessen)."""
    import threading
    res: dict = {}
    t = threading.Thread(target=lambda: res.setdefault("ok", path.is_dir()), daemon=True)
    t.start()
    t.join(timeout)
    return t.is_alive() is False and res.get("ok") is False


def _folder_row(parent: QWidget, edit: QLineEdit, title: str) -> QWidget:
    w = QWidget(parent)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    b = QToolButton(w)
    b.setText("…")
    b.setToolTip("Ordner wählen")

    def choose():
        d = QFileDialog.getExistingDirectory(parent, title, edit.text() or str(Path.home()))
        if d:
            edit.setText(str(Path(d)))
            edit.editingFinished.emit()
    b.clicked.connect(choose)
    lay.addWidget(b)
    return w


class ProfilesDialog(QDialog):
    def __init__(self, settings: Settings | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Profile verwalten")
        self.resize(900, 620)
        self.settings = settings or Settings.load()
        self.profiles: dict[str, Profile] = copy.deepcopy(load_profiles(self.settings))
        # Standardprofil: beim Start immer dieses ("" = zuletzt verwendetes)
        self.active = self.settings.start_profil if self.settings.start_profil in self.profiles else ""
        self._prof: str | None = None          # gerade bearbeitetes Profil
        self._rec: int = -1                    # gerade bearbeiteter Empfaenger
        self._loading = False
        self._build()
        self._fill_profiles()

    # ------------------------------------------------------------ Aufbau
    def _build(self) -> None:
        # Profile
        self.lst_prof = QListWidget()
        self.btn_new = QPushButton("Neu…")
        self.btn_copy = QPushButton("Kopieren…")
        self.btn_rename = QPushButton("Umbenennen…")
        self.btn_delete = QPushButton("Löschen")
        self.btn_active = QPushButton("Als Standard setzen")
        self.btn_active.setToolTip("Dieses Profil beim Start immer öffnen")
        self.cb_start = QComboBox()
        self.cb_start.setToolTip("Mit welchem Profil startet die App?\n"
                                 f"'{LAST}': das Profil, das beim letzten Schliessen offen war.\n"
                                 "Ein Profilname: immer dieses (★ in der Liste).")
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>Profile</b>"))
        ll.addWidget(self.lst_prof, 1)
        for b in (self.btn_new, self.btn_copy, self.btn_rename, self.btn_delete, self.btn_active):
            ll.addWidget(b)
        ll.addSpacing(8)
        ll.addWidget(QLabel("Beim Start öffnen:"))
        ll.addWidget(self.cb_start)

        # Profil-Angaben
        self.ed_in, self.ed_arch, self.ed_unk = QLineEdit(), QLineEdit(), QLineEdit()
        st = self.settings
        arch_default = st.archive_dir or "<Eingang>\\_Archiv"
        unk_default = st.unbekannt_dir or "<Ablage>\\Unbekannt"
        self.ed_in.setPlaceholderText("(allgemein: " + (st.input_dir or "nicht gesetzt") + ")")
        self.ed_arch.setPlaceholderText("(allgemein: " + arch_default + ")")
        self.ed_unk.setPlaceholderText("(allgemein: " + unk_default + ")")
        gp = QGroupBox("Profil")
        fp = QFormLayout(gp)
        fp.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        fp.addRow("Eingangsordner", _folder_row(self, self.ed_in, "Eingangsordner"))
        fp.addRow("Archiv", _folder_row(self, self.ed_arch, "Archiv für verarbeitete Originale"))
        self.ed_unk.setToolTip("Unbekannt-Ordner des Profils:\n"
                               "• Dokumente, bei denen der EMPFÄNGER nicht erkannt wird (mehrere Empfänger im Profil)\n"
                               "• Dokumente mit unbekanntem LIEFERANTEN von Empfängern ohne eigenen Unbekannt-Ordner")
        fp.addRow("Unbekannt (Profil)", _folder_row(self, self.ed_unk, "Ordner für unbekannte Dokumente"))
        self.ed_tax = QLineEdit()
        self.ed_tax.setPlaceholderText("(leer = Steuerunterlagen nur normal ablegen)")
        self.ed_tax.setToolTip("Steuerunterlagen werden normal abgelegt und zusätzlich hierhin kopiert.")
        self.ed_tax_sub = QLineEdit()
        self.ed_tax_sub.setPlaceholderText("{Steuerjahr}")
        self.ed_tax_sub.setToolTip("Unterordner im Steuerordner. Platzhalter: {Steuerjahr}, {Jahr}, {Empfaenger}, "
                                   "{Lieferant}; mit \\ mehrere Ebenen, z. B. {Steuerjahr}\\{Empfaenger}.\n"
                                   "Steuerjahr: im Dokument genanntes Jahr (Steuerausweis 2025, per 31.12.2025), "
                                   "sonst Jahr des Leistungs- bzw. Dokumentdatums.\nLeer = direkt in den "
                                   "Steuerordner.")
        fp.addRow("Steuerordner", _folder_row(self, self.ed_tax, "Ordner für Steuerunterlagen"))
        fp.addRow("Steuer-Unterordner", self.ed_tax_sub)
        self.chk_xml = QCheckBox("XML neben PDF speichern")
        self.chk_xml.setToolTip("Beim Ablegen die Angaben als .xml neben das PDF schreiben – nur in diesem Profil.\n"
                                "Gleich wie der Schalter in der Werkzeugleiste, wenn dieses Profil aktiv ist.")
        fp.addRow("", self.chk_xml)
        for e in (self.ed_in, self.ed_arch, self.ed_unk, self.ed_tax, self.ed_tax_sub):
            e.editingFinished.connect(self._commit_profile)
        self.chk_xml.toggled.connect(lambda _on: self._commit_profile())

        # Empfaenger
        self.lst_rec = QListWidget()
        self.btn_rnew = QPushButton("Neu")
        self.btn_rdel = QPushButton("Entfernen")
        self.btn_rup = QPushButton("▲")
        self.btn_rdown = QPushButton("▼")
        self.btn_rup.setToolTip("Nach oben (der erste Empfänger gilt, wenn keiner erkannt wird)")
        rb = QHBoxLayout()
        for b in (self.btn_rnew, self.btn_rdel, self.btn_rup, self.btn_rdown):
            rb.addWidget(b)
        self.btn_rup.setMaximumWidth(36)
        self.btn_rdown.setMaximumWidth(36)
        self.ed_rname, self.ed_rabl, self.ed_runk = QLineEdit(), QLineEdit(), QLineEdit()
        self.ed_runk.setPlaceholderText("(leer = Unbekannt-Ordner des Profils)")
        self.ed_runk.setToolTip("Dokumente DIESES Empfängers, deren Lieferant unbekannt ist.\n"
                                "Leer = Unbekannt-Ordner des Profils.")
        self.ed_names = QPlainTextEdit()
        self.ed_names.setPlaceholderText("je Zeile eine weitere Schreibweise, z. B.\nM. Zürcher\nZürcher Markus")
        self.ed_addr = QPlainTextEdit()
        self.ed_addr.setPlaceholderText("je Zeile eine Adresse (auch frühere), z. B.\nBaumgartenweg 1, 5300 Turgi\n"
                                        "Brühlstrasse 17, 5412 Gebenstorf")
        for e in (self.ed_names, self.ed_addr):
            e.setTabChangesFocus(True)
            e.setMaximumHeight(90)
            e.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        gr = QGroupBox("Empfänger")
        vr = QVBoxLayout(gr)
        top = QHBoxLayout()
        lw = QWidget()
        lw.setMaximumWidth(240)
        lv = QVBoxLayout(lw)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.lst_rec, 1)
        lv.addLayout(rb)
        top.addWidget(lw)
        fr = QFormLayout()
        fr.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        fr.addRow("Name", self.ed_rname)
        fr.addRow("Ablage", _folder_row(self, self.ed_rabl, "Ablage dieses Empfängers"))
        fr.addRow("Unbekannter Lieferant", _folder_row(self, self.ed_runk, "Unbekannt-Ordner dieses Empfängers"))
        fr.addRow("Weitere Namen", self.ed_names)
        fr.addRow("Adressen", self.ed_addr)
        fw = QWidget()
        fw.setLayout(fr)
        top.addWidget(fw, 1)
        vr.addLayout(top)
        for e in (self.ed_rname, self.ed_rabl, self.ed_runk):
            e.editingFinished.connect(self._commit_recipient)
        self.ed_names.textChanged.connect(self._commit_recipient)
        self.ed_addr.textChanged.connect(self._commit_recipient)

        page1 = QWidget()
        rl = QVBoxLayout(page1)
        rl.addWidget(gp)
        rl.addWidget(gr, 1)
        self.right = QTabWidget()
        self.right.addTab(page1, "Ordner und Empfänger")
        self.right.addTab(self._build_names(), "Dateinamen")

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.right)
        split.setSizes([220, 680])
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Speichern")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        hint = QLabel("Ein Profil ist eine Arbeitsumgebung (z. B. Familie, Firma). Jeder Empfänger hat seine eigene "
                      "Ablage; erkannt wird er am Namen auf der ersten Seite, bei gleichem Namen an der Adresse.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555")
        lay.addWidget(hint)
        lay.addWidget(self.buttons)

        self.lst_prof.currentRowChanged.connect(lambda _: self._show_profile())
        self.lst_rec.currentRowChanged.connect(lambda _: self._show_recipient())
        self.btn_new.clicked.connect(lambda: self.new_profile())
        self.btn_copy.clicked.connect(lambda: self.copy_profile())
        self.btn_rename.clicked.connect(lambda: self.rename_profile())
        self.btn_delete.clicked.connect(lambda: self.delete_profile())
        self.btn_active.clicked.connect(self.set_active)
        self.cb_start.activated.connect(self._start_chosen)
        self.btn_rnew.clicked.connect(lambda: self.new_recipient())
        self.btn_rdel.clicked.connect(self.delete_recipient)
        self.btn_rup.clicked.connect(lambda: self.move_recipient(-1))
        self.btn_rdown.clicked.connect(lambda: self.move_recipient(+1))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def _build_names(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        st = self.settings
        general = st.name_lang if st.dateiname == "lang" else st.name_kurz
        info = QLabel("Wie heissen die abgelegten Dateien? Felder in geschweiften Klammern werden mit den "
                      "erkannten Angaben gefüllt. <b>Leere Felder werden übersprungen</b> – samt Trennzeichen. "
                      "<b>{Zusatz|Leistung}</b> nimmt den Zusatz, wenn er leer ist die Leistung – nie beide.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText(f"(allgemein: {general})")
        self.ed_name.setToolTip("Standard für alle Dokumente dieses Profils. Leer = allgemeine Einstellung.")
        self.btn_field = QToolButton()
        self.btn_field.setText("Feld einfügen ▾")
        self.btn_field.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(self.btn_field)
        for ph in PLACEHOLDERS:
            m.addAction("{" + ph + "}", lambda ph=ph: self.insert_field(ph))
        m.addSeparator()
        alt = m.addAction("{Zusatz|Leistung}  – Zusatz, wenn leer die Leistung",
                          lambda: self.insert_field("Zusatz|Leistung"))
        alt.setToolTip("Eines von beiden, nie beide. Allgemein: {A|B} nimmt A, wenn A leer ist B.")
        m.setToolTipsVisible(True)
        self.btn_field.setMenu(m)
        row = QHBoxLayout()
        row.addWidget(QLabel("Standard:"))
        row.addWidget(self.ed_name, 1)
        row.addWidget(self.btn_field)
        lay.addLayout(row)
        self.lbl_example = QLabel()
        self.lbl_example.setStyleSheet("color: #555")
        self.lbl_example.setWordWrap(True)
        lay.addWidget(self.lbl_example)
        lay.addSpacing(6)
        lay.addWidget(QLabel("<b>Abweichend für bestimmte Dokumenttypen</b>"))
        self.tbl_types = QTableWidget(0, 2)
        self.tbl_types.setHorizontalHeaderLabels(["Dokumenttyp", "Vorlage"])
        self.tbl_types.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tbl_types.setColumnWidth(0, 160)
        self.tbl_types.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_types.verticalHeader().hide()
        lay.addWidget(self.tbl_types, 1)
        tb = QHBoxLayout()
        self.btn_tadd = QPushButton("+ Typ")
        self.btn_tadd.setToolTip("Eigene Namensvorlage für einen Dokumenttyp (z. B. Kontoauszug)")
        self.btn_tdel = QPushButton("Entfernen")
        tb.addWidget(self.btn_tadd)
        tb.addWidget(self.btn_tdel)
        tb.addStretch(1)
        lay.addLayout(tb)
        self.ed_name.textChanged.connect(self._commit_names)
        self.tbl_types.itemChanged.connect(lambda _: self._commit_names())
        self.tbl_types.currentCellChanged.connect(lambda *_: self._update_example())
        self.btn_tadd.clicked.connect(lambda: self.add_type_template())
        self.btn_tdel.clicked.connect(self.delete_type_template)
        self._last_name_edit: QLineEdit | None = None
        return w

    def insert_field(self, ph: str) -> None:
        """Platzhalter an der Schreibmarke einfuegen (Standard oder gewaehlte Typ-Vorlage)."""
        text = "{" + ph + "}"
        row = self.tbl_types.currentRow()
        ed = self.tbl_types.focusWidget() if isinstance(self.tbl_types.focusWidget(), QLineEdit) else None
        if ed is not None:
            ed.insert(text)
        elif self.tbl_types.hasFocus() and row >= 0:
            it = self.tbl_types.item(row, 1)
            it.setText(it.text() + ("_" if it.text() else "") + text)
        else:
            cur = self.ed_name.text()
            pos = self.ed_name.cursorPosition()
            sep = "_" if pos > 0 and cur[pos - 1] not in "_- " else ""
            self.ed_name.setText(cur[:pos] + sep + text + cur[pos:])
            self.ed_name.setCursorPosition(pos + len(sep) + len(text))

    def _doctype_names(self) -> list[str]:
        from app.recognition.doctype import load_doctypes
        try:
            return sorted(load_doctypes(), key=str.casefold)
        except Exception:
            return []

    def add_type_template(self, doctype: str | None = None, template: str = "") -> None:
        p = self.current_profile()
        if not p:
            return
        if doctype is None:
            names = [n for n in self._doctype_names() if n not in p.name_typen]
            doctype, ok = QInputDialog.getItem(self, "Dokumenttyp", "Für welchen Dokumenttyp?", names, 0, True)
            if not ok or not doctype.strip():
                return
        doctype = doctype.strip()
        p.name_typen[doctype] = template or p.name_typen.get(doctype) or p.name_vorlage or ""
        self._show_names(p, select=doctype)

    def delete_type_template(self) -> None:
        p = self.current_profile()
        row = self.tbl_types.currentRow()
        if not p or row < 0:
            return
        p.name_typen.pop(self.tbl_types.item(row, 0).text(), None)
        self._show_names(p)

    def _show_names(self, p: Profile | None, select: str | None = None) -> None:
        self._loading = True
        self.ed_name.setText(p.name_vorlage if p else "")
        self.tbl_types.setRowCount(0)
        for k, (typ, tpl) in enumerate(sorted((p.name_typen if p else {}).items(), key=lambda x: x[0].casefold())):
            self.tbl_types.insertRow(k)
            a = QTableWidgetItem(typ)
            a.setFlags(a.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl_types.setItem(k, 0, a)
            self.tbl_types.setItem(k, 1, QTableWidgetItem(tpl))
            if typ == select:
                self.tbl_types.setCurrentCell(k, 1)
        self._loading = False
        self._update_example()

    def _commit_names(self) -> None:
        if self._loading or not self._prof or self._prof not in self.profiles:
            return
        p = self.profiles[self._prof]
        p.name_vorlage = self.ed_name.text().strip()
        p.name_typen = {self.tbl_types.item(k, 0).text(): (self.tbl_types.item(k, 1).text().strip()
                                                            if self.tbl_types.item(k, 1) else "")
                        for k in range(self.tbl_types.rowCount())}
        self._update_example()

    def example(self, template: str, doctype: str = "Rechnung") -> str:
        st = self.settings
        tpl = template or (st.name_lang if st.dateiname == "lang" else st.name_kurz)
        return (render(tpl, {**SAMPLE, "Typ": doctype}) or "Dokument") + ".pdf"

    def _update_example(self) -> None:
        p = self.current_profile()
        if not p:
            self.lbl_example.setText("")
            return
        lines = [f"Beispiel: {self.example(p.name_vorlage)}"]
        row = self.tbl_types.currentRow()
        if 0 <= row < self.tbl_types.rowCount():
            typ = self.tbl_types.item(row, 0).text()
            tpl = self.tbl_types.item(row, 1).text() if self.tbl_types.item(row, 1) else ""
            lines.append(f"{typ}: {self.example(tpl or p.name_vorlage, typ)}")
        lines.append("(Leistungsdatum leer → wird übersprungen)")
        self.lbl_example.setText("\n".join(lines))

    def _fill_start(self) -> None:
        self.cb_start.blockSignals(True)
        self.cb_start.clear()
        self.cb_start.addItem(LAST, "")
        for n in sorted(self.profiles, key=str.casefold):
            self.cb_start.addItem(n, n)
        idx = self.cb_start.findData(self.active)
        self.cb_start.setCurrentIndex(max(idx, 0))
        self.cb_start.blockSignals(False)

    def _start_chosen(self, _=None) -> None:
        self.active = self.cb_start.currentData() or ""
        cur = self.current_profile()
        self._fill_profiles(cur.name if cur else None)

    # ------------------------------------------------------------ Anzeige
    def _fill_profiles(self, select: str | None = None) -> None:
        self._loading = True
        self.lst_prof.clear()
        names = sorted(self.profiles, key=str.casefold)
        for n in names:
            self.lst_prof.addItem(f"★ {n}" if n == self.active else n)
            self.lst_prof.item(self.lst_prof.count() - 1).setData(Qt.ItemDataRole.UserRole, n)
        self._loading = False
        self._fill_start()
        if select is None:
            last = self.settings.letztes_profil
            select = self.active or (last if last in self.profiles else None)
        sel = select if select in self.profiles else (self.active or (names[0] if names else None))
        self.lst_prof.setCurrentRow(names.index(sel) if sel in names else -1)
        self._show_profile()

    def current_profile(self) -> Profile | None:
        it = self.lst_prof.currentItem()
        return self.profiles.get(it.data(Qt.ItemDataRole.UserRole)) if it else None

    def _show_profile(self) -> None:
        if self._loading:
            return
        self._commit_recipient()
        p = self.current_profile()
        self._prof = p.name if p else None
        self.right.setEnabled(p is not None)
        for b in (self.btn_copy, self.btn_rename, self.btn_delete, self.btn_active):
            b.setEnabled(p is not None)
        self._loading = True
        self.ed_in.setText(p.eingang if p else "")
        self.ed_arch.setText(p.archiv if p else "")
        self.ed_unk.setText(p.unbekannt if p else "")
        self.chk_xml.setChecked(bool(p.xml_on(self.settings)) if p else False)
        self.ed_tax.setText(p.steuer_ordner if p else "")
        self.ed_tax_sub.setText(p.steuer_unterordner if p else "{Steuerjahr}")
        self.lst_rec.clear()
        for r in (p.empfaenger if p else []):
            self.lst_rec.addItem(r.name or "(ohne Name)")
        self._loading = False
        self._rec = -1
        self.lst_rec.setCurrentRow(0 if p and p.empfaenger else -1)
        self._show_recipient()
        self._show_names(p)
        self.btn_active.setText("Kein Standard mehr" if p and p.name == self.active else "Als Standard setzen")

    def _show_recipient(self) -> None:
        if self._loading:
            return
        self._commit_recipient()
        p = self.current_profile()
        k = self.lst_rec.currentRow()
        r = p.empfaenger[k] if p and 0 <= k < len(p.empfaenger) else None
        self._rec = k if r else -1
        self._loading = True
        for e in (self.ed_rname, self.ed_rabl, self.ed_runk, self.ed_names, self.ed_addr):
            e.setEnabled(r is not None)
        self.ed_rname.setText(r.name if r else "")
        self.ed_rabl.setText(r.ablage if r else "")
        self.ed_runk.setText(r.unbekannt if r else "")
        self.ed_names.setPlainText("\n".join(r.namen) if r else "")
        self.ed_addr.setPlainText("\n".join(r.adressen) if r else "")
        self._loading = False
        self.btn_rdel.setEnabled(r is not None)

    # ------------------------------------------------------------ Uebernehmen in die Arbeitskopie
    def _commit_profile(self) -> None:
        if self._loading or not self._prof or self._prof not in self.profiles:
            return
        p = self.profiles[self._prof]
        p.eingang, p.archiv, p.unbekannt = (e.text().strip() for e in (self.ed_in, self.ed_arch, self.ed_unk))
        p.steuer_ordner, p.steuer_unterordner = self.ed_tax.text().strip(), self.ed_tax_sub.text().strip()
        if self.chk_xml.isChecked() != p.xml_on(self.settings):
            p.metadaten_xml = self.chk_xml.isChecked()

    def _commit_recipient(self) -> None:
        if self._loading or not self._prof or self._prof not in self.profiles:
            return
        p = self.profiles[self._prof]
        k = self._rec
        if not (0 <= k < len(p.empfaenger)):
            return
        r = p.empfaenger[k]
        r.name = self.ed_rname.text().strip()
        r.ablage = self.ed_rabl.text().strip()
        r.unbekannt = self.ed_runk.text().strip()
        r.namen = [x.strip() for x in self.ed_names.toPlainText().splitlines() if x.strip()]
        r.adressen = [x.strip() for x in self.ed_addr.toPlainText().splitlines() if x.strip()]
        it = self.lst_rec.item(k)
        if it is not None and it.text() != (r.name or "(ohne Name)"):
            it.setText(r.name or "(ohne Name)")

    def commit(self) -> None:
        self._commit_profile()
        self._commit_recipient()
        self._commit_names()

    # ------------------------------------------------------------ Profile
    def _ask_name(self, title: str, text: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, "Name des Profils:", text=text)
        name = name.strip() if ok else ""
        if not name:
            return None
        if name in self.profiles and name != text:
            QMessageBox.warning(self, title, f"Ein Profil '{name}' gibt es schon.")
            return None
        return name

    def new_profile(self, name: str | None = None) -> None:
        self.commit()
        name = name or self._ask_name("Neues Profil")
        if not name:
            return
        self.profiles[name] = Profile(name, empfaenger=[Recipient("")])
        self._fill_profiles(name)
        self.ed_rname.setFocus()

    def copy_profile(self, name: str | None = None) -> None:
        self.commit()
        p = self.current_profile()
        if not p:
            return
        name = name or self._ask_name("Profil kopieren", f"{p.name} (Kopie)")
        if not name:
            return
        c = copy.deepcopy(p)
        c.name = name
        self.profiles[name] = c
        self._fill_profiles(name)

    def rename_profile(self, name: str | None = None) -> None:
        self.commit()
        p = self.current_profile()
        if not p:
            return
        name = name or self._ask_name("Profil umbenennen", p.name)
        if not name or name == p.name:
            return
        del self.profiles[p.name]
        if self.active == p.name:
            self.active = name
        p.name = name
        self.profiles[name] = p
        self._prof = name
        self._fill_profiles(name)

    def delete_profile(self, confirm: bool = True) -> None:
        p = self.current_profile()
        if not p:
            return
        if confirm and QMessageBox.question(self, "Profil löschen",
                                            f"Profil '{p.name}' löschen? Ordner und abgelegte Dateien bleiben "
                                            "unverändert.") != QMessageBox.StandardButton.Yes:
            return
        del self.profiles[p.name]
        self._prof = None
        if self.active == p.name:
            self.active = ""                           # wieder: zuletzt verwendetes
        self._fill_profiles()

    def set_active(self) -> None:
        """Gewaehltes Profil als Standard (beim Start immer dieses); nochmals = kein Standard mehr."""
        self.commit()
        p = self.current_profile()
        if p:
            self.active = "" if self.active == p.name else p.name
            self._fill_profiles(p.name)

    # ------------------------------------------------------------ Empfaenger
    def new_recipient(self, name: str = "") -> None:
        self.commit()
        p = self.current_profile()
        if not p:
            return
        p.empfaenger.append(Recipient(name))
        self.lst_rec.addItem(name or "(ohne Name)")
        self.lst_rec.setCurrentRow(len(p.empfaenger) - 1)
        self.ed_rname.setFocus()

    def delete_recipient(self) -> None:
        p = self.current_profile()
        k = self.lst_rec.currentRow()
        if not p or not (0 <= k < len(p.empfaenger)):
            return
        del p.empfaenger[k]
        self._rec = -1
        self._show_profile()

    def move_recipient(self, step: int) -> None:
        self.commit()
        p = self.current_profile()
        k = self.lst_rec.currentRow()
        j = k + step
        if not p or not (0 <= k < len(p.empfaenger)) or not (0 <= j < len(p.empfaenger)):
            return
        p.empfaenger[k], p.empfaenger[j] = p.empfaenger[j], p.empfaenger[k]
        self._rec = -1
        self._show_profile()
        self.lst_rec.setCurrentRow(j)

    # ------------------------------------------------------------ Pruefen und speichern
    def problems(self) -> tuple[list[str], list[Path]]:
        """(Fehler, fehlende Ordner)."""
        errors, missing = [], []
        for p in self.profiles.values():
            recs = p.empfaenger
            if not recs:
                errors.append(f"Profil '{p.name}': mindestens ein Empfänger nötig.")
            names = [r.name for r in recs]
            if any(not n for n in names):
                errors.append(f"Profil '{p.name}': jeder Empfänger braucht einen Namen.")
            if len(set(names)) != len(names):
                errors.append(f"Profil '{p.name}': Empfänger-Namen doppelt.")
            if recs and not any(r.ablage for r in recs):
                errors.append(f"Profil '{p.name}': mindestens ein Empfänger braucht eine Ablage.")
            for d in [p.eingang, p.archiv, p.unbekannt, p.steuer_ordner] + [x for r in recs for x in (r.ablage, r.unbekannt)]:
                if d and Path(d) not in missing and _missing_dir(Path(d)):
                    missing.append(Path(d))
        return errors, missing

    def save(self) -> None:
        st = Settings.load()
        st.profile = {}
        for p in self.profiles.values():
            save_profile(st, p)
        st.start_profil = self.active if self.active in self.profiles else ""
        if st.start_profil:
            st.aktives_profil = st.start_profil              # Kommandozeile ohne --profil: dasselbe
        elif st.aktives_profil not in self.profiles:
            last = st.letztes_profil if st.letztes_profil in self.profiles else ""
            st.aktives_profil = last or (sorted(self.profiles, key=str.casefold)[0] if self.profiles else "")
        st.save()
        self.settings = st

    def accept(self) -> None:
        self.commit()
        errors, missing = self.problems()
        if errors:
            QMessageBox.warning(self, "Profile", "\n".join(errors))
            return
        if missing:
            r = QMessageBox.question(self, "Ordner fehlen",
                                     "Diese Ordner gibt es nicht:\n" + "\n".join(str(m) for m in missing)
                                     + "\n\nJetzt anlegen?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                     | QMessageBox.StandardButton.Cancel)
            if r == QMessageBox.StandardButton.Cancel:
                return
            if r == QMessageBox.StandardButton.Yes:
                for m in missing:
                    try:
                        m.mkdir(parents=True, exist_ok=True)
                    except OSError as e:
                        QMessageBox.warning(self, "Ordner", f"{m}: {e}")
                        return
        self.save()
        super().accept()
