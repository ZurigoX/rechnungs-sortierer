"""Profilverwaltung: Profile anlegen, kopieren, umbenennen, loeschen, aktiv setzen und alle Angaben aendern.

Profil: Eingangsordner, Archiv, Ordner fuer Unbekanntes, Empfaenger.
Empfaenger: Name, Ablage, eigener Unbekannt-Ordner, weitere Schreibweisen, Adressen (je Zeile eine).
Gespeichert wird erst mit OK (in settings.json); Abbrechen verwirft alle Aenderungen.
"""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QToolButton, QVBoxLayout, QWidget)

from app.profiles import Profile, Recipient, load_profiles, save_profile
from app.settings import Settings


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
        self.resize(900, 600)
        self.settings = settings or Settings.load()
        self.profiles: dict[str, Profile] = copy.deepcopy(load_profiles(self.settings))
        self.active = self.settings.aktives_profil if self.settings.aktives_profil in self.profiles else ""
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
        self.btn_active = QPushButton("Als aktiv setzen")
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>Profile</b>"))
        ll.addWidget(self.lst_prof, 1)
        for b in (self.btn_new, self.btn_copy, self.btn_rename, self.btn_delete, self.btn_active):
            ll.addWidget(b)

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
        fp.addRow("Unbekannte Dokumente", _folder_row(self, self.ed_unk, "Ordner für unbekannte Dokumente"))
        for e in (self.ed_in, self.ed_arch, self.ed_unk):
            e.editingFinished.connect(self._commit_profile)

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
        self.ed_runk.setPlaceholderText("(Unbekannt-Ordner des Profils)")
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
        fr.addRow("Unbekannte", _folder_row(self, self.ed_runk, "Unbekannt-Ordner dieses Empfängers"))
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

        self.right = QWidget()
        rl = QVBoxLayout(self.right)
        rl.addWidget(gp)
        rl.addWidget(gr, 1)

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
        self.btn_rnew.clicked.connect(lambda: self.new_recipient())
        self.btn_rdel.clicked.connect(self.delete_recipient)
        self.btn_rup.clicked.connect(lambda: self.move_recipient(-1))
        self.btn_rdown.clicked.connect(lambda: self.move_recipient(+1))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    # ------------------------------------------------------------ Anzeige
    def _fill_profiles(self, select: str | None = None) -> None:
        self._loading = True
        self.lst_prof.clear()
        names = sorted(self.profiles, key=str.casefold)
        for n in names:
            self.lst_prof.addItem(f"★ {n}" if n == self.active else n)
            self.lst_prof.item(self.lst_prof.count() - 1).setData(Qt.ItemDataRole.UserRole, n)
        self._loading = False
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
        self.lst_rec.clear()
        for r in (p.empfaenger if p else []):
            self.lst_rec.addItem(r.name or "(ohne Name)")
        self._loading = False
        self._rec = -1
        self.lst_rec.setCurrentRow(0 if p and p.empfaenger else -1)
        self._show_recipient()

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
        if not self.active:
            self.active = name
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
            self.active = sorted(self.profiles, key=str.casefold)[0] if self.profiles else ""
        self._fill_profiles()

    def set_active(self) -> None:
        self.commit()
        p = self.current_profile()
        if p:
            self.active = p.name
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
            for d in [p.eingang, p.archiv, p.unbekannt] + [x for r in recs for x in (r.ablage, r.unbekannt)]:
                if d and not Path(d).is_dir() and Path(d) not in missing:
                    missing.append(Path(d))
        return errors, missing

    def save(self) -> None:
        st = Settings.load()
        st.profile = {}
        for p in self.profiles.values():
            save_profile(st, p)
        st.aktives_profil = self.active if self.active in self.profiles else ""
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
