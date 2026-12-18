"""Listen bearbeiten: Lieferanten, Dokumenttypen, Leistungsarten und gelernte Regeln.

Gearbeitet wird auf einer Kopie; erst 'Speichern' schreibt die Dateien (lieferanten.json,
dokumenttypen.json, kategorien.json, gelernt.json). Umbenennen zieht die Namen in den gelernten Regeln,
Tabellen-Vorlagen und Namensvorlagen der Profile nach. Ordner in der Ablage bleiben unveraendert.
"""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from app import lists

KEYWORD_HELP = ("Je Zeile ein Stichwort. Gross/klein egal. Stichwörter gelten am Wortanfang "
                "('strom' trifft 'Stromrechnung'); mit * davor auch mitten im Wort ('*strom' trifft 'Ökostrom'). "
                "Kurze Wörter (bis 4 Zeichen) nur als ganzes Wort.")
TABS = ("lieferanten", "typen", "leistungsarten", "regeln", "steuerunterlagen")


def _lines(edit: QPlainTextEdit) -> list[str]:
    return [x.strip() for x in edit.toPlainText().splitlines() if x.strip()]


def _kw_edit(tip: str, height: int = 70) -> QPlainTextEdit:
    e = QPlainTextEdit()
    e.setTabChangesFocus(True)
    e.setMaximumHeight(height)
    e.setToolTip(tip + "\n\n" + KEYWORD_HELP)
    e.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    return e


def _side(lst: QListWidget, buttons: list[QPushButton], filter_edit: QLineEdit | None = None) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    if filter_edit is not None:
        lay.addWidget(filter_edit)
    lay.addWidget(lst, 1)
    row = QHBoxLayout()
    for b in buttons:
        row.addWidget(b)
    lay.addLayout(row)
    return w


class ListsDialog(QDialog):
    def __init__(self, roots=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Listen bearbeiten")
        self.resize(980, 640)
        self.roots = list(roots or [])
        self.suppliers = {s["name"]: s for s in lists.all_suppliers(self.roots)}
        self.types = copy.deepcopy(lists.entries(lists.doctypes_raw()))
        self.cats = copy.deepcopy(lists.entries(lists.categories_raw()))
        self.rules = lists.learned_rules()
        self.ops: list[tuple] = []                 # Umbenennen/Loeschen, beim Speichern nachgezogen
        self._loading = False
        self._cur = {"lieferanten": None, "typen": None, "leistungsarten": None}
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_suppliers(), "Lieferanten")
        self.tabs.addTab(self._build_types(), "Dokumenttypen")
        self.tabs.addTab(self._build_cats(), "Leistungsarten")
        self.tabs.addTab(self._build_rules(), "Gelernte Regeln")
        self.tabs.addTab(self._build_tax(), "Steuerunterlagen")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("Speichern")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(self.buttons)
        self._fill_suppliers()
        self._fill_types()
        self._fill_cats()
        self._fill_rules()

    # ============================================================ Lieferanten
    def _build_suppliers(self) -> QWidget:
        self.sup_filter = QLineEdit()
        self.sup_filter.setPlaceholderText("Suchen …")
        self.sup_filter.textChanged.connect(lambda _: self._fill_suppliers(self._cur["lieferanten"]))
        self.sup_list = QListWidget()
        self.btn_sup_new, self.btn_sup_ren, self.btn_sup_del = (QPushButton("Neu…"), QPushButton("Umbenennen…"),
                                                                 QPushButton("Löschen"))
        self.sup_aliases = _kw_edit("Weitere Namen, unter denen dieser Lieferant in Dokumenten erscheint "
                                    "(z. B. Firmenname, Webadresse 'sunrise.ch').", 110)
        self.sup_aliases.setToolTip("Je Zeile ein weiterer Name oder eine Webadresse, z. B.\nSunrise UPC GmbH\n"
                                    "sunrise.ch")
        self.sup_sub = QComboBox()
        self.sup_sub.addItems(["Automatisch (wie in der Ablage)", "Ja – Unterordner je Dokumenttyp",
                               "Nein – alles direkt in den Lieferanten-Ordner"])
        self.sup_folder = QComboBox()
        self.sup_folder.setEditable(True)
        for label, tpl in SUBFOLDER_CHOICES:
            self.sup_folder.addItem(label, tpl)
        self.sup_folder.setToolTip(
            "Was die Unterordner unter dem Lieferanten-Ordner bestimmt (ersetzt die Typ-Unterordner).\n"
            "Platzhalter: {Typ} {Leistungsart} {Leistung} {Zusatz} {Jahr} {Empfaenger}; mehrere Ebenen mit \\.\n"
            "{Zusatz|Leistung}: Zusatz, wenn leer die Leistung. Leere Teile entfallen (dann direkt in den "
            "Lieferanten-Ordner).\nBeispiel Arzt: {Zusatz|Leistung} → Arzt\\Zahnreinigung\\…")
        self.sup_info = QLabel()
        self.sup_info.setWordWrap(True)
        self.sup_info.setStyleSheet("color:#555")
        form = QFormLayout()
        form.addRow("Weitere Namen", self.sup_aliases)
        form.addRow("Typ-Unterordner", self.sup_sub)
        form.addRow("Unterordner nach", self.sup_folder)
        form.addRow("", self.sup_info)
        self.sup_form = QWidget()
        self.sup_form.setLayout(form)
        self.sup_list.currentItemChanged.connect(lambda *_: self._show_supplier())
        self.sup_aliases.textChanged.connect(self._commit_supplier)
        self.sup_sub.activated.connect(lambda _: self._commit_supplier())
        self.sup_folder.currentTextChanged.connect(lambda _: self._commit_supplier())
        self.btn_sup_new.clicked.connect(lambda: self.new_supplier())
        self.btn_sup_ren.clicked.connect(lambda: self.rename_supplier())
        self.btn_sup_del.clicked.connect(lambda: self.delete_supplier())
        return self._split(_side(self.sup_list, [self.btn_sup_new, self.btn_sup_ren, self.btn_sup_del],
                                 self.sup_filter), self.sup_form)

    def _split(self, left: QWidget, right: QWidget) -> QSplitter:
        sp = QSplitter()
        sp.addWidget(left)
        sp.addWidget(right)
        sp.setSizes([280, 680])
        return sp

    def _fill_suppliers(self, select: str | None = None) -> None:
        self._loading = True
        self.sup_list.clear()
        f = self.sup_filter.text().strip().casefold()
        for n, s in sorted(self.suppliers.items(), key=lambda x: x[0].casefold()):
            if f and f not in n.casefold() and not any(f in a.casefold() for a in s["aliase"]):
                continue
            it = QListWidgetItem(("📁 " if s["ordner"] else "    ") + n)
            it.setData(Qt.ItemDataRole.UserRole, n)
            it.setToolTip("Ordner in der Ablage vorhanden" if s["ordner"] else "nur in der Liste (Ordner entsteht "
                                                                                "beim ersten Ablegen)")
            self.sup_list.addItem(it)
            if n == select:
                self.sup_list.setCurrentItem(it)
        self._loading = False
        if self.sup_list.currentItem() is None and self.sup_list.count():
            self.sup_list.setCurrentRow(0)
        self._show_supplier()

    def _show_supplier(self) -> None:
        if self._loading:
            return
        it = self.sup_list.currentItem()
        n = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._cur["lieferanten"] = n
        s = self.suppliers.get(n)
        self.sup_form.setEnabled(s is not None)
        for b in (self.btn_sup_ren, self.btn_sup_del):
            b.setEnabled(s is not None)
        self._loading = True
        self.sup_aliases.setPlainText("\n".join(s["aliase"]) if s else "")
        self.sup_sub.setCurrentIndex({None: 0, True: 1, False: 2}.get(s["typ_unterordner"] if s else None, 0))
        tpl = (s or {}).get("unterordner", "")
        k = self.sup_folder.findData(tpl)
        if k >= 0:
            self.sup_folder.setCurrentIndex(k)
        else:
            self.sup_folder.setEditText(tpl)
        self.sup_sub.setEnabled(not tpl)                  # eigene Vorlage ersetzt die Typ-Unterordner
        n_rules = sum(1 for r in self.rules if r["lieferant"] == n)
        self.sup_info.setText(
            (("Ordner in der Ablage vorhanden." if s["ordner"] else "Noch kein Ordner in der Ablage.")
             + f" Gelernte Regeln: {n_rules} (Reiter 'Gelernte Regeln').") if s else "")
        self._loading = False

    def _commit_supplier(self) -> None:
        if self._loading or not self._cur["lieferanten"]:
            return
        s = self.suppliers[self._cur["lieferanten"]]
        s["aliase"] = _lines(self.sup_aliases)
        s["typ_unterordner"] = {0: None, 1: True, 2: False}[self.sup_sub.currentIndex()]
        s["unterordner"] = subfolder_template(self.sup_folder)
        self.sup_sub.setEnabled(not s["unterordner"])
        s["geaendert"] = True

    def _ask(self, title: str, label: str, text: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, label, text=text)
        name = name.strip() if ok else ""
        return name or None

    def new_supplier(self, name: str | None = None) -> None:
        name = name or self._ask("Neuer Lieferant", "Name (wie der Ordner in der Ablage):")
        if not name:
            return
        if any(k.casefold() == name.casefold() for k in self.suppliers):
            QMessageBox.information(self, "Lieferant", f"'{name}' gibt es schon.")
        else:
            self.suppliers[name] = {"name": name, "aliase": [], "typ_unterordner": None, "ordner": False,
                                    "regeln": 0, "geaendert": True}
        self.sup_filter.clear()
        self._fill_suppliers(next(k for k in self.suppliers if k.casefold() == name.casefold()))

    def rename_supplier(self, new: str | None = None) -> None:
        old = self._cur["lieferanten"]
        if not old:
            return
        new = new or self._ask("Lieferant umbenennen", "Neuer Name:", old)
        if not new or new == old:
            return
        s = self.suppliers.pop(old)
        target = self.suppliers.get(new) or {"name": new, "aliase": [], "typ_unterordner": None, "ordner": False}
        target["aliase"] = list(dict.fromkeys([*target["aliase"], *s["aliase"], old]))
        if target.get("typ_unterordner") is None:
            target["typ_unterordner"] = s.get("typ_unterordner")
        target["geaendert"] = True
        self.suppliers[new] = target
        for r in self.rules:
            if r["lieferant"] == old:
                r["lieferant"] = new
        self.ops.append(("lieferant", old, new))
        self._fill_suppliers(new)
        self._fill_rules()

    def delete_supplier(self, confirm: bool = True) -> None:
        n = self._cur["lieferanten"]
        if not n:
            return
        s = self.suppliers[n]
        msg = (f"'{n}' aus der Liste löschen (weitere Namen und gelernte Regeln)?"
               + ("\n\nDer Ordner in der Ablage bleibt – darum erscheint der Lieferant weiterhin in der Auswahl."
                  if s["ordner"] else ""))
        if confirm and QMessageBox.question(self, "Lieferant löschen", msg) != QMessageBox.StandardButton.Yes:
            return
        del self.suppliers[n]
        self.rules = [r for r in self.rules if r["lieferant"] != n]
        self.ops.append(("lieferant-loeschen", n, None))
        self._fill_suppliers()
        self._fill_rules()

    # ============================================================ Dokumenttypen
    def _build_types(self) -> QWidget:
        self.type_list = QListWidget()
        self.btn_type_new, self.btn_type_ren, self.btn_type_del = (QPushButton("Neu…"), QPushButton("Umbenennen…"),
                                                                    QPushButton("Löschen"))
        self.type_folder = QLineEdit()
        self.type_folder.setToolTip("Name des Unterordners in der Ablage (leer = Name des Typs), z. B. 'Rechnungen'")
        self.type_strong = _kw_edit("Starke Stichwörter (+3 Punkte, im Kopf doppelt)")
        self.type_weak = _kw_edit("Schwache Hinweise (+1 Punkt)")
        self.type_against = _kw_edit("Gegen-Wörter (−3 Punkte je Treffer)")
        self.type_prio = QSpinBox()
        self.type_prio.setRange(0, 10)
        self.type_prio.setToolTip(
            "Vorrang: Zusatzpunkte, wenn ein starkes Stichwort dieses Typs gefunden wird.\n"
            "Hilft, wenn ein Dokument zu mehreren Typen passt – z. B. Mahnung vor Rechnung, weil jede "
            "Mahnung auch das Wort «Rechnung» enthält.\n0 = kein Vorrang. Höher = gewinnt eher.")
        self.type_prio.setToolTip("Zusatzpunkte, wenn ein starkes Stichwort im Kopf steht (z. B. Mahnung vor Rechnung)")
        self.type_service = QCheckBox("Leistungsart und Leistung bestimmen")
        self.type_person = QCheckBox("Ersteller ist die Person im Kopf (Lebenslauf, Bewerbung)")
        form = QFormLayout()
        form.addRow("Ordnername", self.type_folder)
        form.addRow("Starke Stichwörter", self.type_strong)
        form.addRow("Schwache Hinweise", self.type_weak)
        form.addRow("Gegen-Wörter", self.type_against)
        form.addRow("Vorrang", self.type_prio)
        form.addRow("", self.type_service)
        form.addRow("", self.type_person)
        hint = QLabel("Punkte: stark +3, schwach +1, gegen −3; im Kopf der ersten Seite doppelt, nur auf Folgeseiten "
                      "0.4-fach. Es gewinnt der Typ mit den meisten Punkten (mind. 3).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555")
        form.addRow("", hint)
        self.type_form = QWidget()
        self.type_form.setLayout(form)
        self.type_list.currentItemChanged.connect(lambda *_: self._show_type())
        for e in (self.type_strong, self.type_weak, self.type_against):
            e.textChanged.connect(self._commit_type)
        self.type_folder.textChanged.connect(lambda _: self._commit_type())
        self.type_prio.valueChanged.connect(lambda _: self._commit_type())
        self.type_service.toggled.connect(lambda _: self._commit_type())
        self.type_person.toggled.connect(lambda _: self._commit_type())
        self.btn_type_new.clicked.connect(lambda: self.new_type())
        self.btn_type_ren.clicked.connect(lambda: self.rename_type())
        self.btn_type_del.clicked.connect(lambda: self.delete_type())
        return self._split(_side(self.type_list, [self.btn_type_new, self.btn_type_ren, self.btn_type_del]),
                           self.type_form)

    def _fill_types(self, select: str | None = None) -> None:
        self._loading = True
        self.type_list.clear()
        for n in sorted(self.types, key=str.casefold):
            it = QListWidgetItem(n)
            it.setData(Qt.ItemDataRole.UserRole, n)
            self.type_list.addItem(it)
            if n == select:
                self.type_list.setCurrentItem(it)
        self._loading = False
        if self.type_list.currentItem() is None and self.type_list.count():
            self.type_list.setCurrentRow(0)
        self._show_type()

    def _show_type(self) -> None:
        if self._loading:
            return
        it = self.type_list.currentItem()
        n = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._cur["typen"] = n
        t = self.types.get(n)
        self.type_form.setEnabled(t is not None)
        self._loading = True
        t = t or {}
        self.type_folder.setText(t.get("ordner", ""))
        self.type_strong.setPlainText("\n".join(t.get("stark", [])))
        self.type_weak.setPlainText("\n".join(t.get("schwach", [])))
        self.type_against.setPlainText("\n".join(t.get("gegen", [])))
        self.type_prio.setValue(int(t.get("vorrang", 0) or 0))
        self.type_service.setChecked(t.get("leistung", True) is not False)
        self.type_person.setChecked(t.get("ersteller") == "person")
        self._loading = False

    def _commit_type(self) -> None:
        if self._loading or not self._cur["typen"]:
            return
        t = self.types[self._cur["typen"]]
        for key, e in (("stark", self.type_strong), ("schwach", self.type_weak), ("gegen", self.type_against)):
            t[key] = _lines(e)
        for key, val in (("ordner", self.type_folder.text().strip()), ("vorrang", self.type_prio.value())):
            if val:
                t[key] = val
            else:
                t.pop(key, None)
        if self.type_service.isChecked():
            t.pop("leistung", None)
        else:
            t["leistung"] = False
        if self.type_person.isChecked():
            t["ersteller"] = "person"
        else:
            t.pop("ersteller", None)

    def new_type(self, name: str | None = None) -> None:
        name = name or self._ask("Neuer Dokumenttyp", "Name:")
        if not name:
            return
        if name not in self.types:
            self.types[name] = {"stark": [name.lower()], "schwach": [], "gegen": []}
        self._fill_types(name)

    def rename_type(self, new: str | None = None) -> None:
        old = self._cur["typen"]
        new = new or (self._ask("Typ umbenennen", "Neuer Name:", old) if old else None)
        if not old or not new or new == old:
            return
        if new in self.types:
            QMessageBox.warning(self, "Dokumenttyp", f"'{new}' gibt es schon.")
            return
        self.types = {(new if k == old else k): v for k, v in self.types.items()}
        self._rename_rule_values("Typ", old, new)
        self.ops.append(("typ", old, new))
        self._fill_types(new)

    def delete_type(self, confirm: bool = True) -> None:
        n = self._cur["typen"]
        if not n:
            return
        if confirm and QMessageBox.question(self, "Dokumenttyp löschen", f"Typ '{n}' löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.types[n]
        self._rename_rule_values("Typ", n, None)
        self.ops.append(("typ-loeschen", n, None))
        self._fill_types()

    # ============================================================ Leistungsarten
    def _build_cats(self) -> QWidget:
        self.cat_list = QListWidget()
        self.btn_cat_new, self.btn_cat_ren, self.btn_cat_del = (QPushButton("Neu…"), QPushButton("Umbenennen…"),
                                                                 QPushButton("Löschen"))
        self.cat_sup = _kw_edit("Namensteile von Lieferanten, die (fast) nur diese Leistung anbieten (+4 Punkte)")
        self.cat_strong = _kw_edit("Starke Stichwörter (+3 Punkte)")
        self.cat_weak = _kw_edit("Schwache Hinweise (+1 Punkt)")
        self.cat_against = _kw_edit("Gegen-Wörter (−3 Punkte)", 50)
        self.cat_context = _kw_edit("Nur wenn mindestens eines dieser Wörter vorkommt (leer = immer)", 50)
        self.cat_prio = QSpinBox()
        self.cat_prio.setRange(0, 10)
        self.cat_prio.setToolTip(
            "Vorrang: Zusatzpunkte, wenn ein starkes Stichwort dieser Leistungsart gefunden wird\n"
            "(Punkte = Vorrang × Gewicht des Stichworts). Hilft, wenn ein Dokument zu mehreren Leistungsarten "
            "passt –\nz. B. Steuern vor Bank, weil eine Steuerrechnung auch Konto- und Zahlungswörter enthält.\n"
            "0 = kein Vorrang. Höher = gewinnt eher. (Die Reihenfolge der Leistungen darunter ist ein "
            "anderer Vorrang: bei mehreren Treffern zuerst die obere.)")
        self.svc_table = QTableWidget(0, 2)
        self.svc_table.setHorizontalHeaderLabels(["Leistung (genauer)", "Stichwörter (mit Komma getrennt)"])
        self.svc_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.svc_table.setColumnWidth(0, 200)
        self.svc_table.verticalHeader().hide()
        self.svc_table.setToolTip("Reihenfolge = Vorrang; mehrere Treffer werden mit ' + ' verbunden.\n"
                                  "{Jahr} im Namen wird mit dem Jahr des Dokuments gefüllt.\n"
                                  "Stichwort mit ! davor schliesst die Leistung aus.")
        self.btn_svc_add, self.btn_svc_del = QPushButton("+ Leistung"), QPushButton("Entfernen")
        self.btn_neg = QPushButton("Gegenwörter vorschlagen…")
        self.btn_neg.setToolTip("Aus Korrekturen: Wörter, die bei falsch erkannten Leistungen vorkamen, aber nie "
                                "bei richtigen.\nAnkreuzen, was als !Gegenwort eingetragen werden soll.")
        form = QFormLayout()
        form.addRow("Lieferanten", self.cat_sup)
        form.addRow("Starke Stichwörter", self.cat_strong)
        form.addRow("Schwache Hinweise", self.cat_weak)
        form.addRow("Gegen-Wörter", self.cat_against)
        form.addRow("Nur wenn", self.cat_context)
        form.addRow("Vorrang", self.cat_prio)
        sb = QHBoxLayout()
        sb.addWidget(self.btn_svc_add)
        sb.addWidget(self.btn_svc_del)
        sb.addStretch(1)
        sb.addWidget(self.btn_neg)
        right = QWidget()
        rl = QVBoxLayout(right)
        fw = QWidget()
        fw.setLayout(form)
        rl.addWidget(fw)
        rl.addWidget(QLabel("<b>Leistungen</b> (genauere Bezeichnung, z. B. 'Halbtax-Abo')"))
        rl.addWidget(self.svc_table, 1)
        rl.addLayout(sb)
        self.cat_form = right
        self.cat_list.currentItemChanged.connect(lambda *_: self._show_cat())
        for e in (self.cat_sup, self.cat_strong, self.cat_weak, self.cat_against, self.cat_context):
            e.textChanged.connect(self._commit_cat)
        self.cat_prio.valueChanged.connect(lambda _: self._commit_cat())
        self.svc_table.itemChanged.connect(lambda _: self._commit_cat())
        self.btn_svc_add.clicked.connect(self.add_service)
        self.btn_svc_del.clicked.connect(self.delete_service)
        self.btn_neg.clicked.connect(lambda: self.suggest_negatives())
        self.btn_cat_new.clicked.connect(lambda: self.new_cat())
        self.btn_cat_ren.clicked.connect(lambda: self.rename_cat())
        self.btn_cat_del.clicked.connect(lambda: self.delete_cat())
        return self._split(_side(self.cat_list, [self.btn_cat_new, self.btn_cat_ren, self.btn_cat_del]), right)

    def suggest_negatives(self, ask: bool = True) -> int:
        """Gegenwoerter aus Korrekturen vorschlagen (app.recognition.negatives); Gewaehltes eintragen."""
        from app.llm.examples import load
        from app.recognition.negatives import apply, suggest
        self._commit_cat()
        sug = suggest(load(), self.cats)
        if not sug:
            if ask:
                QMessageBox.information(
                    self, "Gegenwörter", "Noch keine Vorschläge.\n\nVorschläge entstehen, wenn eine von den Regeln "
                    "erkannte Leistung korrigiert und das Dokument abgelegt (oder «Korrekturen lernen») wurde.\n"
                    "(Dazu muss im Menü KI «Aus Korrekturen lernen» eingeschaltet sein.)")
            return 0
        dlg = NegativesDialog(sug, self)
        self.neg_dialog = dlg
        if ask and dlg.exec() != QDialog.DialogCode.Accepted:
            return 0
        n = apply(self.cats, dlg.chosen())
        self._show_cat()
        return n

    def _fill_cats(self, select: str | None = None) -> None:
        self._loading = True
        self.cat_list.clear()
        for n in sorted(self.cats, key=str.casefold):
            it = QListWidgetItem(n)
            it.setData(Qt.ItemDataRole.UserRole, n)
            self.cat_list.addItem(it)
            if n == select:
                self.cat_list.setCurrentItem(it)
        self._loading = False
        if self.cat_list.currentItem() is None and self.cat_list.count():
            self.cat_list.setCurrentRow(0)
        self._show_cat()

    def _show_cat(self) -> None:
        if self._loading:
            return
        it = self.cat_list.currentItem()
        n = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._cur["leistungsarten"] = n
        c = self.cats.get(n)
        self.cat_form.setEnabled(c is not None)
        c = c or {}
        self._loading = True
        for key, e in (("lieferanten", self.cat_sup), ("stark", self.cat_strong), ("schwach", self.cat_weak),
                       ("gegen", self.cat_against), ("kontext", self.cat_context)):
            e.setPlainText("\n".join(c.get(key, [])))
        self.cat_prio.setValue(int(c.get("vorrang", 0) or 0))
        self.svc_table.setRowCount(0)
        for k, (svc, kws) in enumerate((c.get("leistungen") or {}).items()):
            self.svc_table.insertRow(k)
            self.svc_table.setItem(k, 0, QTableWidgetItem(svc))
            self.svc_table.setItem(k, 1, QTableWidgetItem(", ".join(kws)))
        self._loading = False

    def _commit_cat(self) -> None:
        if self._loading or not self._cur["leistungsarten"]:
            return
        c = self.cats[self._cur["leistungsarten"]]
        for key, e in (("lieferanten", self.cat_sup), ("stark", self.cat_strong), ("schwach", self.cat_weak)):
            c[key] = _lines(e)
        for key, e in (("gegen", self.cat_against), ("kontext", self.cat_context)):
            if _lines(e):
                c[key] = _lines(e)
            else:
                c.pop(key, None)
        if self.cat_prio.value():
            c["vorrang"] = self.cat_prio.value()
        else:
            c.pop("vorrang", None)
        svcs = {}
        for k in range(self.svc_table.rowCount()):
            name = (self.svc_table.item(k, 0).text() if self.svc_table.item(k, 0) else "").strip()
            kws = self.svc_table.item(k, 1).text() if self.svc_table.item(k, 1) else ""
            if name:
                svcs[name] = [x.strip() for x in kws.split(",") if x.strip()]
        c["leistungen"] = svcs

    def add_service(self, name: str = "", keywords: str = "") -> None:
        k = self.svc_table.rowCount()
        self._loading = True
        self.svc_table.insertRow(k)
        self.svc_table.setItem(k, 0, QTableWidgetItem(name))
        self.svc_table.setItem(k, 1, QTableWidgetItem(keywords))
        self._loading = False
        self._commit_cat()
        self.svc_table.setCurrentCell(k, 0)
        if not name:
            self.svc_table.editItem(self.svc_table.item(k, 0))

    def delete_service(self) -> None:
        k = self.svc_table.currentRow()
        if k >= 0:
            self.svc_table.removeRow(k)
            self._commit_cat()

    def new_cat(self, name: str | None = None) -> None:
        name = name or self._ask("Neue Leistungsart", "Name:")
        if not name:
            return
        if name not in self.cats:
            self.cats[name] = {"lieferanten": [], "stark": [name.lower()], "schwach": [], "leistungen": {}}
        self._fill_cats(name)

    def rename_cat(self, new: str | None = None) -> None:
        old = self._cur["leistungsarten"]
        new = new or (self._ask("Leistungsart umbenennen", "Neuer Name:", old) if old else None)
        if not old or not new or new == old:
            return
        if new in self.cats:
            QMessageBox.warning(self, "Leistungsart", f"'{new}' gibt es schon.")
            return
        self.cats = {(new if k == old else k): v for k, v in self.cats.items()}
        self._rename_rule_values("Leistungsart", old, new)
        self.ops.append(("leistungsart", old, new))
        self._fill_cats(new)

    def delete_cat(self, confirm: bool = True) -> None:
        n = self._cur["leistungsarten"]
        if not n:
            return
        if confirm and QMessageBox.question(self, "Leistungsart löschen", f"Leistungsart '{n}' löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.cats[n]
        self._rename_rule_values("Leistungsart", n, None)
        self._fill_cats()

    # ============================================================ Gelernte Regeln
    def _build_rules(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel("Regeln aus 'Korrekturen lernen'. <b>wenn/dann</b>: wurde 'Wenn' erkannt (leer = nichts), "
                      "gilt 'Dann'. <b>Beschriftung</b>: der Wert steht hinter diesem Text. <b>IBAN</b>: diese IBAN "
                      "gehört zum Lieferanten. <b>Bereich</b>: Stelle auf der Seite (gelernt aus Markieren/Korrigieren). "
                      "<b>Logo</b>: Fingerabdruck eines Logos im Briefkopf (gelernt beim Ablegen). "
                      "Zellen per Doppelklick ändern.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.rule_filter = QLineEdit()
        self.rule_filter.setPlaceholderText("Nach Lieferant filtern …")
        self.rule_filter.textChanged.connect(lambda _: self._fill_rules())
        lay.addWidget(self.rule_filter)
        self.rule_table = QTableWidget(0, 5)
        self.rule_table.setHorizontalHeaderLabels(["Lieferant", "Feld", "Art", "Wenn", "Dann"])
        self.rule_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for c, wdt in enumerate((180, 110, 100, 180)):
            self.rule_table.setColumnWidth(c, wdt)
        self.rule_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rule_table.verticalHeader().hide()
        self.rule_table.itemChanged.connect(self._rule_edited)
        lay.addWidget(self.rule_table, 1)
        row = QHBoxLayout()
        self.btn_rule_del = QPushButton("Regel löschen")
        self.btn_rule_del.clicked.connect(self.delete_rule)
        row.addWidget(self.btn_rule_del)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def _fill_rules(self, select: dict | None = None) -> None:
        self._loading = True
        self.rule_table.setRowCount(0)
        f = self.rule_filter.text().strip().casefold() if hasattr(self, "rule_filter") else ""
        self._rule_rows = [r for r in self.rules if not f or f in r["lieferant"].casefold()]
        for k, r in enumerate(self._rule_rows):
            self.rule_table.insertRow(k)
            for c, key in enumerate(("lieferant", "feld", "art", "wenn", "dann")):
                it = QTableWidgetItem(r[key] if key != "wenn" or r["art"] != "wenn/dann" else (r[key] or "(nichts)"))
                editable = (key == "dann" and r["art"] not in ("Bereich",)) or \
                    (key == "wenn" and r["art"] in ("wenn/dann", "IBAN"))
                if not editable:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.rule_table.setItem(k, c, it)
            if r is select:
                self.rule_table.setCurrentCell(k, 4)
        self._loading = False

    def _rule_edited(self, it: QTableWidgetItem) -> None:
        if self._loading:
            return
        r = self._rule_rows[it.row()]
        key = ("lieferant", "feld", "art", "wenn", "dann")[it.column()]
        val = it.text().strip()
        r[key] = "" if key == "wenn" and val == "(nichts)" else val

    def delete_rule(self) -> None:
        k = self.rule_table.currentRow()
        if 0 <= k < len(self._rule_rows):
            self.rules.remove(self._rule_rows[k])
            self._fill_rules()

    def _rename_rule_values(self, field: str, old: str, new: str | None) -> None:
        keep = []
        for r in self.rules:
            if r["feld"] == field and r["art"] == "wenn/dann" and old in (r["wenn"], r["dann"]):
                if new is None:
                    continue
                r["wenn"] = new if r["wenn"] == old else r["wenn"]
                r["dann"] = new if r["dann"] == old else r["dann"]
            keep.append(r)
        self.rules = keep
        self._fill_rules()

    # ============================================================ Oeffnen / Speichern
    def _build_tax(self) -> QWidget:
        from app.recognition import tax
        data = tax.load()
        self.tax_markers = QPlainTextEdit("\n".join(data["marker"]))
        self.tax_markers.setToolTip("Je Zeile ein Text. Steht er im Dokument (Gross/klein und Zeilenumbrüche egal), "
                                    "ist es eine Steuerunterlage.")
        self.tax_against = QPlainTextEdit("\n".join(data["gegen"]))
        self.tax_against.setMaximumHeight(90)
        self.tax_against.setToolTip("Steht einer dieser Texte im Dokument, ist es keine Steuerunterlage.")
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel("Steuerunterlagen werden normal abgelegt und zusätzlich in den <b>Steuerordner des Profils</b> "
                      "kopiert (Listen › Empfänger und Profile). Marker lassen sich auch direkt aus dem PDF "
                      "übernehmen: beim Haken «Steuerunterlage» auf «PDF» klicken und den Text markieren.")
        info.setWordWrap(True)
        lay.addWidget(info)
        lay.addWidget(QLabel("<b>Marker</b> – je Zeile ein Text, z. B. «für das Ausfüllen Ihrer Steuererklärung». "
                             "Kurze Marker (1–2 Wörter wie «Lohnausweis») zählen nur als Überschrift, "
                             "nicht im Fliesstext."))
        lay.addWidget(self.tax_markers, 1)
        lay.addWidget(QLabel("<b>Gegen-Marker</b> – dann keine Steuerunterlage"))
        lay.addWidget(self.tax_against)
        return w

    def tax_data(self) -> dict:
        lines = lambda e: [x.strip() for x in e.toPlainText().splitlines() if x.strip()]   # noqa: E731
        return {"marker": lines(self.tax_markers), "gegen": lines(self.tax_against)}

    def open_at(self, tab: str, name: str = "") -> None:
        """Reiter waehlen und Eintrag markieren (aus 'Erkennung erklaeren')."""
        self.tabs.setCurrentIndex(TABS.index(tab))
        if tab == "lieferanten" and name:
            if name not in self.suppliers:
                self.new_supplier(name)
            self._fill_suppliers(name)
        elif tab == "typen" and name in self.types:
            self._fill_types(name)
        elif tab == "leistungsarten" and name in self.cats:
            self._fill_cats(name)
        elif tab == "regeln":
            self.rule_filter.setText(name)
        elif tab == "steuerunterlagen" and name:
            from app.recognition.tax import norm
            doc = self.tax_markers.document()
            for k in range(doc.blockCount()):
                if norm(doc.findBlockByNumber(k).text()) == norm(name):
                    from PySide6.QtGui import QTextCursor
                    cur = QTextCursor(doc.findBlockByNumber(k))
                    cur.select(QTextCursor.SelectionType.LineUnderCursor)
                    self.tax_markers.setTextCursor(cur)
                    break

    def save(self) -> None:
        for kind, old, new in self.ops:                # Namen in anderen Dateien nachziehen
            try:
                if kind == "lieferant":
                    lists.rename_supplier(old, new)
                elif kind == "typ":
                    lists.rename_doctype(old, new)
                elif kind == "leistungsart":
                    lists.rename_category(old, new)
            except ValueError:
                pass
        raw = lists.supplier_settings_raw()
        for kind, old, _ in self.ops:
            if kind == "lieferant-loeschen":
                raw.pop(old, None)
        for n, s in self.suppliers.items():
            if s.get("geaendert") or n in raw:
                spec = dict(raw.get(n) or {})
                if s["aliase"]:
                    spec["aliase"] = s["aliase"]
                else:
                    spec.pop("aliase", None)
                if s["typ_unterordner"] is None:
                    spec.pop("typ_unterordner", None)
                else:
                    spec["typ_unterordner"] = s["typ_unterordner"]
                if s.get("unterordner"):
                    spec["unterordner"] = s["unterordner"]
                else:
                    spec.pop("unterordner", None)
                raw[n] = spec
        lists._write(lists.suppliers_path(), raw)
        lists.save_doctypes(self.types)
        lists.save_categories(self.cats)
        lists.save_learned_rules(self.rules)
        from app.recognition import tax
        tax.save(self.tax_data())

    def accept(self) -> None:
        empty = [n for n, t in self.types.items() if not t.get("stark") and not t.get("schwach")]
        if empty and QMessageBox.question(
                self, "Dokumenttypen", "Ohne Stichwörter wird dieser Typ nie erkannt (nur von Hand wählbar):\n"
                + ", ".join(empty) + "\n\nTrotzdem speichern?") != QMessageBox.StandardButton.Yes:
            return
        self.save()
        super().accept()


SUBFOLDER_CHOICES = [
    ("Standard (Typ-Unterordner wie oben)", ""),
    ("Leistungsart", "{Leistungsart}"),
    ("Leistung", "{Leistung}"),
    ("Zusatz", "{Zusatz}"),
    ("Zusatz, sonst Leistung", "{Zusatz|Leistung}"),
    ("Typ \\ Leistung", "{Typ}\\{Leistung}"),
    ("Leistungsart \\ Leistung", "{Leistungsart}\\{Leistung}"),
    ("Jahr", "{Jahr}"),
]


def subfolder_template(box: QComboBox) -> str:
    """Vorlage aus der Auswahl: vordefiniert (Daten) oder selbst eingetippt ('{Jahr}\\{Leistung}')."""
    text = box.currentText().strip()
    for label, tpl in SUBFOLDER_CHOICES:
        if text == label:
            return tpl
    return text if "{" in text else ""


class NegativesDialog(QDialog):
    """Vorgeschlagene Gegenwoerter zum Ankreuzen (Standard: alle mit Hinweis 'Stichwort von ...')."""

    def __init__(self, suggestions, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gegenwörter vorschlagen")
        self.resize(860, 420)
        self.sug = list(suggestions)
        self.table = QTableWidget(len(self.sug), 4)
        self.table.setHorizontalHeaderLabels(["Gegenwort", "Leistung", "Leistungsart", "Warum"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for r, s in enumerate(self.sug):
            it = QTableWidgetItem("!" + s.word)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if s.keyword_of else Qt.CheckState.Unchecked)
            self.table.setItem(r, 0, it)
            for c, v in ((1, s.service), (2, s.category), (3, s.reason)):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Angekreuzte eintragen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Ein Gegenwort schliesst die Leistung aus, wenn es im Dokument steht. Nur eintragen, "
                             "was wirklich nie zu dieser Leistung passt. Wirksam nach «Speichern»."))
        lay.addWidget(self.table, 1)
        lay.addWidget(bb)

    def set_checked(self, row: int, on: bool) -> None:
        self.table.item(row, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def chosen(self):
        return [s for r, s in enumerate(self.sug) if self.table.item(r, 0).checkState() == Qt.CheckState.Checked]
