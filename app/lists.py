"""Listen hinter den Auswahlfeldern bearbeiten: Lieferanten, Dokumenttypen, Leistungsarten, gelernte Regeln.

Alles liegt als JSON im Datenverzeichnis und wird hier gelesen/geschrieben, damit Oberflaeche und Tests
dieselbe Logik nutzen. Umbenennen zieht die Namen in den anderen Dateien nach (gelernte Regeln,
Tabellen-Vorlagen, Namensvorlagen der Profile); Ordner in der Ablage werden nie umbenannt oder geloescht.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.recognition.category import categories_path, load_categories
from app.recognition.doctype import doctypes_path, load_doctypes
from app.recognition.learned import learned_path, load_learned, save_learned
from app.storage.folders import list_supplier_folders, suppliers_path


# ---------------------------------------------------------------- Rohdaten
def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    from app.fsutil import replace
    replace(tmp, path)


def entries(raw: dict) -> dict:
    return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}


def _replace_entries(raw: dict, new: dict) -> dict:
    """Eintraege ersetzen, '_version', '_hinweis' usw. behalten (Reihenfolge: Meta zuerst)."""
    out = {k: v for k, v in raw.items() if k.startswith("_")}
    out.update(new)
    return out


# ---------------------------------------------------------------- Lieferanten
def supplier_settings_raw() -> dict:
    from app.storage.folders import load_supplier_settings
    load_supplier_settings()                          # legt die Datei bei Bedarf an
    return _read(suppliers_path())


def registered_suppliers() -> list[str]:
    """Lieferanten aus lieferanten.json (auch ohne Ordner in der Ablage)."""
    return [k for k in entries(supplier_settings_raw()) if k != "Beispiel Lieferant"]


def all_suppliers(roots: list[Path]) -> list[dict]:
    """Alle bekannten Lieferanten: Ordner der Ablagen + lieferanten.json + gelernte Regeln.

    Je Eintrag: name, aliase, typ_unterordner (None/True/False), ordner (in einer Ablage vorhanden),
    regeln (Anzahl gelernter Regeln).
    """
    raw = entries(supplier_settings_raw())
    learned = load_learned()
    names: dict[str, None] = {}
    folders: set[str] = set()
    for r in roots:
        for f in list_supplier_folders(r):
            names[f] = None
            folders.add(f.casefold())
    for n in raw:
        if n != "Beispiel Lieferant":
            names[n] = None
    for n in learned:
        if not n.startswith("_") and isinstance(learned[n], dict):
            names[n] = None
    out = []
    for n in sorted(names, key=str.casefold):
        spec = raw.get(n, {})
        rules = learned.get(n, {}) if isinstance(learned.get(n), dict) else {}
        n_rules = sum(len(v) if isinstance(v, list) else 1 for v in rules.values())
        out.append({"name": n, "aliase": list(spec.get("aliase", [])), "typ_unterordner": spec.get("typ_unterordner"),
                    "unterordner": str(spec.get("unterordner") or ""),
                    "ordner": n.casefold() in folders, "regeln": n_rules})
    return out


def add_supplier(name: str) -> bool:
    """Neuen Lieferanten in lieferanten.json eintragen (erscheint sofort in der Auswahl). True = neu."""
    name = name.strip()
    if not name:
        return False
    raw = supplier_settings_raw()
    if any(k.casefold() == name.casefold() for k in raw if not k.startswith("_")):
        return False
    raw[name] = {}
    _write(suppliers_path(), raw)
    return True


def save_supplier(name: str, aliases: list[str], typ_unterordner: bool | None) -> None:
    raw = supplier_settings_raw()
    spec = dict(raw.get(name) or {})
    spec["aliase"] = [a.strip() for a in aliases if a.strip()]
    if not spec["aliase"]:
        spec.pop("aliase")
    if typ_unterordner is None:
        spec.pop("typ_unterordner", None)
    else:
        spec["typ_unterordner"] = bool(typ_unterordner)
    raw[name] = spec
    _write(suppliers_path(), raw)


def rename_supplier(old: str, new: str) -> list[str]:
    """Lieferant umbenennen: lieferanten.json, gelernt.json (Regeln, IBAN), tabellen_vorlagen.json.

    Der alte Name wird weiterer Name (Alias), damit er weiter erkannt wird. Ordner bleiben unveraendert.
    """
    new = new.strip()
    if not new or new == old:
        return []
    msgs = []
    raw = supplier_settings_raw()
    spec = dict(raw.pop(old, {}) or {})
    target = dict(raw.get(new) or {})
    aliases = list(dict.fromkeys([*target.get("aliase", []), *spec.get("aliase", []), old]))
    target.update({k: v for k, v in spec.items() if k != "aliase"})
    target["aliase"] = [a for a in aliases if a.casefold() != new.casefold()]
    raw[new] = target
    _write(suppliers_path(), raw)
    learned = load_learned()
    if isinstance(learned.get(old), dict):
        merged = learned.pop(old)
        merged.update(learned.get(new) or {})
        learned[new] = merged
        msgs.append("gelernte Regeln übernommen")
    for iban, sup in list((learned.get("_iban") or {}).items()):
        if sup == old:
            learned["_iban"][iban] = new
    for entry in (learned.get("_logos") or {}).values():
        if isinstance(entry, dict) and entry.get("lieferant") == old:
            entry["lieferant"] = new
    save_learned(learned)
    from app.pdf.tables import templates_path
    tpl = _read(templates_path())
    if old in tpl:
        tpl[new] = tpl.pop(old)
        _write(templates_path(), tpl)
        msgs.append("Tabellen-Vorlage übernommen")
    return msgs


def delete_supplier(name: str) -> None:
    """Eintrag in lieferanten.json und gelernte Regeln entfernen (Ordner in der Ablage bleiben)."""
    raw = supplier_settings_raw()
    raw.pop(name, None)
    _write(suppliers_path(), raw)
    learned = load_learned()
    learned.pop(name, None)
    learned["_iban"] = {k: v for k, v in (learned.get("_iban") or {}).items() if v != name}
    learned["_logos"] = {k: v for k, v in (learned.get("_logos") or {}).items()
                         if not (isinstance(v, dict) and v.get("lieferant") == name)}
    save_learned(learned)


# ---------------------------------------------------------------- Dokumenttypen / Leistungsarten
KEYWORD_KEYS_TYPE = ("stark", "schwach", "gegen")
KEYWORD_KEYS_CAT = ("lieferanten", "stark", "schwach", "gegen", "kontext")


def doctypes_raw() -> dict:
    load_doctypes()
    return _read(doctypes_path())


def categories_raw() -> dict:
    load_categories()
    return _read(categories_path())


def save_doctypes(types: dict) -> None:
    _write(doctypes_path(), _replace_entries(doctypes_raw(), types))


def save_categories(cats: dict) -> None:
    _write(categories_path(), _replace_entries(categories_raw(), cats))


def _rename_in_learned(key: str, old: str, new: str | None) -> None:
    """Gelernte wenn/dann-Regeln eines Feldes anpassen (new=None: Regeln mit diesem Wert entfernen)."""
    learned = load_learned()
    for sup, rules in learned.items():
        if sup.startswith("_") or not isinstance(rules, dict):
            continue
        lst = []
        for r in rules.get(key, []):
            if old in (r.get("wenn"), r.get("dann")):
                if new is None:
                    continue
                r = {"wenn": new if r.get("wenn") == old else r.get("wenn", ""),
                     "dann": new if r.get("dann") == old else r.get("dann", "")}
            lst.append(r)
        if key in rules:
            rules[key] = lst
    save_learned(learned)


def rename_doctype(old: str, new: str) -> None:
    from app.profiles import load_profiles, save_profile
    from app.settings import Settings
    types = entries(doctypes_raw())
    if new in types or old not in types:
        raise ValueError(f"Typ '{new}' gibt es schon" if new in types else f"Typ '{old}' fehlt")
    types = {(new if k == old else k): v for k, v in types.items()}
    save_doctypes(types)
    _rename_in_learned("Typ", old, new)
    st = Settings.load()
    changed = False
    for p in load_profiles(st).values():
        if old in p.name_typen:
            p.name_typen = {(new if k == old else k): v for k, v in p.name_typen.items()}
            save_profile(st, p)
            changed = True
    if changed:
        st.save()


def delete_doctype(name: str) -> None:
    types = entries(doctypes_raw())
    types.pop(name, None)
    save_doctypes(types)
    _rename_in_learned("Typ", name, None)


def rename_category(old: str, new: str) -> None:
    cats = entries(categories_raw())
    if new in cats or old not in cats:
        raise ValueError(f"Leistungsart '{new}' gibt es schon" if new in cats else f"'{old}' fehlt")
    save_categories({(new if k == old else k): v for k, v in cats.items()})
    _rename_in_learned("Leistungsart", old, new)


def delete_category(name: str) -> None:
    cats = entries(categories_raw())
    cats.pop(name, None)
    save_categories(cats)
    _rename_in_learned("Leistungsart", name, None)


def add_category(name: str) -> bool:
    """Neue Leistungsart (von Hand eingetragen); der Name selbst wird Stichwort. True = neu."""
    name = name.strip()
    cats = entries(categories_raw())
    if not name or any(k.casefold() == name.casefold() for k in cats):
        return False
    cats[name] = {"lieferanten": [], "stark": [name.lower()], "schwach": [], "leistungen": {}}
    save_categories(cats)
    return True


# ---------------------------------------------------------------- gelernte Regeln
def learned_rules() -> list[dict]:
    """Flache Liste aller gelernten Regeln (fuer die Tabelle).

    art: 'wenn/dann' (Typ, Leistungsart, Leistung), 'Beschriftung' (Nummer, Datum, ...), 'IBAN'.
    """
    data = load_learned()
    out = []
    for h, entry in (data.get("_logos") or {}).items():
        sup = entry.get("lieferant") if isinstance(entry, dict) else str(entry)
        out.append({"lieferant": sup, "feld": "Lieferant", "art": "Logo", "wenn": h, "dann": sup})
    for iban, sup in (data.get("_iban") or {}).items():
        out.append({"lieferant": sup, "feld": "Lieferant", "art": "IBAN", "wenn": iban, "dann": sup})
    for sup, rules in data.items():
        if sup.startswith("_") or not isinstance(rules, dict):
            continue
        for key, val in rules.items():
            if isinstance(val, list):
                for r in val:
                    out.append({"lieferant": sup, "feld": key, "art": "wenn/dann", "wenn": r.get("wenn", ""),
                                "dann": r.get("dann", "")})
            elif isinstance(val, dict):
                if val.get("label"):
                    out.append({"lieferant": sup, "feld": key, "art": "Beschriftung", "wenn": "",
                                "dann": val["label"]})
                if isinstance(val.get("bereich"), dict):
                    z = val["bereich"]
                    desc = (f"bei «{z['anker']}»" if z.get("anker") else "feste Stelle") + f", Seite {z.get('seite', 1)}"
                    out.append({"lieferant": sup, "feld": key, "art": "Bereich", "wenn": "", "dann": desc,
                                "bereich": z})
    return sorted(out, key=lambda r: (r["lieferant"].casefold(), r["feld"], r["wenn"]))


def save_learned_rules(rules: list[dict]) -> None:
    """Regeln aus der Tabelle zurueckschreiben (ersetzt alle)."""
    data = {"_hinweis": load_learned().get("_hinweis", [])} if load_learned().get("_hinweis") else {}
    ibans: dict[str, str] = {}
    logos: dict[str, dict] = {}
    old_logos = load_learned().get("_logos") or {}
    for r in rules:
        sup, key, art = r["lieferant"].strip(), r["feld"], r["art"]
        if not sup:
            continue
        if art == "Logo":
            entry = dict(old_logos.get(r["wenn"]) or {})
            entry["lieferant"] = (r["dann"] or sup).strip()
            logos[r["wenn"]] = entry
            continue
        if art == "IBAN":
            if r["wenn"].strip():
                ibans[r["wenn"].strip().replace(" ", "")] = sup
            continue
        entry = data.setdefault(sup, {})
        if art == "Beschriftung":
            if r["dann"].strip():
                entry.setdefault(key, {})["label"] = r["dann"].strip()
        elif art == "Bereich":
            if r.get("bereich"):
                entry.setdefault(key, {})["bereich"] = r["bereich"]
        elif r["dann"].strip():
            entry.setdefault(key, []).append({"wenn": r["wenn"].strip(), "dann": r["dann"].strip()})
    if ibans:
        data["_iban"] = ibans
    if logos:
        data["_logos"] = logos
    save_learned(data)


def set_label_rule(supplier: str, key: str, label: str) -> None:
    """Beschriftung festlegen, hinter der ein Wert bei diesem Lieferanten steht ('' = Regel entfernen)."""
    data = load_learned()
    rules = data.setdefault(supplier, {})
    rule = rules.get(key) if isinstance(rules.get(key), dict) else {}
    if label.strip():
        rule["label"] = label.strip()
    else:
        rule.pop("label", None)
        rule.pop("bereich", None)               # Regel entfernen: auch den gelernten Bereich
    if rule:
        rules[key] = rule
    else:
        rules.pop(key, None)
    save_learned(data)


def set_value_rule(supplier: str, key: str, when: str, then: str) -> None:
    """wenn/dann-Regel fuer Typ, Leistungsart, Leistung setzen ('' als then = Regel entfernen)."""
    data = load_learned()
    rules = data.setdefault(supplier, {})
    lst = [r for r in rules.get(key, []) if r.get("wenn") != when]
    if then.strip():
        lst.append({"wenn": when, "dann": then.strip()})
    rules[key] = lst
    save_learned(data)


def remove_learned(supplier: str, key: str) -> None:
    data = load_learned()
    if isinstance(data.get(supplier), dict):
        data[supplier].pop(key, None)
    save_learned(data)


def data_files() -> list[Path]:
    return [suppliers_path(), doctypes_path(), categories_path(), learned_path()]
