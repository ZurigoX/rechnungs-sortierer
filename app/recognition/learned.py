"""Gelerntes aus Korrekturen in der Pruefmaske (Knopf 'Korrekturen lernen').

Gespeichert in %APPDATA%\\rechnungs-sortierer\\gelernt.json, je Lieferant (Ordnername):

    {
      "_iban": {"CH9300762011623852957": "Swisscom"},          IBAN -> Lieferant
      "Swisscom": {
        "Typ":          [{"wenn": "Infoschreiben", "dann": "Rechnung"}],
        "Leistungsart": [{"wenn": "", "dann": "Internet & TV"}],
        "Leistung":     [{"wenn": "Internet", "dann": "Internet + Festnetz"}],
        "Nummer":       {"label": "Kundennummer"},          Wert steht nach dieser Beschriftung
        "Datum":        {"label": "Rechnungsdatum"},
        "Betrag":       {"label": "Total inkl. MWST"}
      }
    }

Regeln 'wenn/dann': ist der erkannte Wert gleich 'wenn' ("" = nichts erkannt), wird 'dann' gesetzt.
Beschriftungen: der Wert wird hinter (oder unter) dieser Beschriftung gelesen.
Der Lieferanten-Name selbst wird als weiterer Name in lieferanten.json gemerkt (aliase).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

RULE_FIELDS = ("Typ", "Leistungsart", "Leistung")
LABEL_FIELDS = {"Nummer": "Dokumentnummer", "Datum": "Datum", "Leistungsdatum": "Leistungsdatum",
                "Betrag": "Betrag"}


def learned_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "gelernt.json"


def load_learned(path: Path | None = None) -> dict:
    try:
        return json.loads((path or learned_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_learned(data: dict, path: Path | None = None) -> None:
    p = path or learned_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data.setdefault("_hinweis", ["Gelernt aus Korrekturen in der Pruefmaske (Knopf 'Korrekturen lernen').",
                                 "Je Lieferant: wenn/dann-Regeln fuer Typ, Leistungsart, Leistung;",
                                 "Beschriftung (label), hinter der Nummer/Datum/Betrag stehen. Frei bearbeitbar."])
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- Werte hinter Beschriftung
def _norm_key(key: str, text: str) -> str:
    from app.session import normalize_value
    return normalize_value(key, text)


def _value_after_label(text: str, label: str, key: str) -> str:
    """Wert hinter der Beschriftung (gleiche Zeile) oder in der Zeile darunter."""
    lines = text.splitlines()
    pat = re.compile(re.escape(label).replace(r"\ ", r"\s+") + r"\s*:?", re.I)
    for i, line in enumerate(lines):
        m = pat.search(line)
        if not m:
            continue
        for cand in (line[m.end():], lines[i + 1] if i + 1 < len(lines) else ""):
            cand = cand.strip(" :\t")
            if not cand:
                continue
            if key == "Nummer":
                tok = re.match(r"\S*\d[\w./-]*(?:\s\d{2,}(?=\s|$))*", cand)
                if tok:
                    return tok.group(0)
                continue
            v = _norm_key(key, cand)
            if key in ("Datum", "Leistungsdatum") and not re.match(r"\d{4}\.\d{2}\.\d{2}", v):
                continue
            if key == "Betrag" and not re.fullmatch(r"-?\d+\.\d{2}", v):
                continue
            return v
    return ""


def find_label(text: str, key: str, value: str) -> str:
    """Beschriftung vor (oder ueber) dem Wert im Text suchen - zum Lernen einer Korrektur."""
    if not value:
        return ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        pos = _value_pos(line, key, value)
        if pos is None:
            continue
        before = line[:pos].strip(" :\t")
        words = re.findall(r"[^\W\d_][\w.\-/]*", before)
        if words:
            label = " ".join(before.split()[-4:]).strip(" :")
            label = re.sub(r"^[\d.,'\s-]+", "", label)
            if re.search(r"[^\W\d_]{3,}", label):
                return label
        elif not before and i > 0:                       # Wert allein in der Zeile: Beschriftung darueber
            above = lines[i - 1].strip(" :\t")
            if above and len(above.split()) <= 4 and re.search(r"[^\W\d_]{3,}", above) \
                    and not _value_pos(above, key, value):
                return above
    return ""


def _value_pos(line: str, key: str, value: str) -> int | None:
    if key in ("Datum", "Leistungsdatum"):
        from app.recognition.fields import dates_in_line, format_date
        first = value.split("-")[0] if key == "Leistungsdatum" else value
        for pos, iso, _ in dates_in_line(line):
            if format_date(iso) == first:
                return pos
        return None
    if key == "Betrag":
        from app.recognition.fields import parse_amount
        for m in re.finditer(r"-?\d[\d'’ ]*[.,]\d{2}\b", line):
            v = parse_amount(m.group(0).strip())
            if v is not None and f"{v:.2f}" == value:
                return m.start()
        return None
    i = line.find(value)
    return i if i >= 0 else None


# ---------------------------------------------------------------- Lernen
def learn(values: dict, detected: dict, row: dict, text: str, path: Path | None = None,
          zones: dict | None = None, auto: bool = False) -> list[str]:
    """Korrekturen eines Dokuments merken. Liefert lesbare Meldungen.

    zones: {Feld: Bereich} aus der Lage auf der Seite (markiert oder gefunden), siehe layout.zone_from_rect.
    auto: automatisch beim Ablegen - dann keine Standard-Leistung je Lieferant ('nichts erkannt' -> Leistung),
          weil eine einmalige Leistung (z. B. eine Reparatur) sonst fuer alle kuenftigen Rechnungen gelten wuerde.
          Diese Regel lernt nur der Knopf 'Korrekturen lernen'.
    """
    zones = zones or {}
    from app.storage.folders import remember_alias
    supplier = values.get("Lieferant", "").strip()
    if not supplier:
        return ["Nichts gelernt: ohne Lieferant lassen sich Korrekturen nicht zuordnen."]
    data = load_learned(path)
    rules = data.setdefault(supplier, {})
    msgs: list[str] = []
    sup = row.get("supplier")
    if values.get("Lieferant") != detected.get("Lieferant"):
        name = (sup.detected or sup.name) if sup else ""
        if name and remember_alias(supplier, name):
            msgs.append(f"'{name}' gehört zu '{supplier}'")
        ibans = data.setdefault("_iban", {})
        for iban in row.get("ibans") or []:
            if ibans.get(iban) != supplier:
                ibans[iban] = supplier
                msgs.append(f"IBAN {iban} gehört zu '{supplier}'")
    for key in RULE_FIELDS:
        new, old = values.get(key, ""), detected.get(key, "")
        if auto and key == "Leistung" and not old:
            continue
        if new and new != old:
            lst = [r for r in rules.get(key, []) if r.get("wenn") != old]
            lst.append({"wenn": old, "dann": new})
            rules[key] = lst
            msgs.append(f"{supplier}: {key} '{old or '(nichts)'}' → '{new}'")
    for key in LABEL_FIELDS:
        new, old = values.get(key, ""), detected.get(key, "")
        if new and new != old:
            label = find_label(text, key, new)
            rule = {}
            if label:
                rule["label"] = label
                msgs.append(f"{supplier}: {key} steht nach '{label}'")
            if zones.get(key):
                rule["bereich"] = zones[key]
                where = f"bei «{zones[key]['anker']}»" if zones[key].get("anker") else "an dieser Stelle der Seite"
                msgs.append(f"{supplier}: {key} steht {where} (Bereich gemerkt)")
            if rule:
                rules[key] = rule
            else:
                msgs.append(f"{supplier}: {key} '{new}' nicht im Text gefunden - nicht gelernt")
    save_learned(data, path)
    return msgs or ["Keine Änderungen zum Lernen."]


# ---------------------------------------------------------------- Anwenden (bei jeder Erkennung)
def learned_supplier(ibans: list[str], data: dict | None = None) -> str | None:
    data = data if data is not None else load_learned()
    for iban in ibans:
        if iban in data.get("_iban", {}):
            return data["_iban"][iban]
    return None


def found_for(key: str, v: str, conf: float, hint: str):
    """Found-Objekt fuer ein Feld der Pruefmaske (Datum/Leistungsdatum in ISO umrechnen)."""
    from app.recognition.fields import Found
    if key == "Datum":
        return Found(v.replace(".", "-"), conf, hint, v)
    if key == "Leistungsdatum":
        a, _, b = v.partition("-")                      # '2026.12.01-2026.12.31'
        return Found(a.replace(".", "-") + (("/" + b.replace(".", "-")) if b else ""), conf, hint, v)
    return Found(v, conf, hint)


def apply_learned(r: dict, text: str, doctypes: dict, categories: dict, data: dict | None = None,
                  layout=None) -> list[str]:
    """Regeln des Lieferanten auf ein Erkennungs-Ergebnis anwenden (veraendert r). Liefert Treffer.

    layout(seite) -> Layout der Dokumentseite (1-basiert) fuer gelernte Bereiche; ohne nur Beschriftungen.
    """
    from app.recognition.category import CategoryGuess
    from app.recognition.doctype import DocTypeGuess
    from app.recognition.fields import Found
    from app.recognition.service import ServiceGuess
    data = data if data is not None else load_learned()
    sup = r.get("supplier")
    supplier = (sup.folder or sup.name) if sup else ""
    rules = data.get(supplier) if supplier else None
    if not rules:
        return []
    hits = []
    current = {"Typ": r["doctype"].name if r.get("doctype") else "",
               "Leistungsart": r["category"].name if r.get("category") else "",
               "Leistung": r["service"].name if r.get("service") else ""}
    for key in RULE_FIELDS:
        for rule in rules.get(key, []):
            if rule.get("wenn", "") == current[key] and rule.get("dann"):
                new = rule["dann"]
                if key == "Typ":
                    r["doctype"] = DocTypeGuess(new, 0.95, ["gelernt"], [current[key]] if current[key] else [],
                                                doctypes.get(new, {}))
                elif key == "Leistungsart":
                    r["category"] = CategoryGuess(new, 0.95, ["gelernt"])
                else:
                    r["service"] = ServiceGuess(new, 0.95, "gelernt")
                hits.append(key)
                break
    for key, fkey in LABEL_FIELDS.items():
        rule = rules.get(key) if isinstance(rules.get(key), dict) else {}
        zone, label = rule.get("bereich"), rule.get("label")
        if zone and layout:                              # zuerst der gelernte Bereich auf der Seite
            from app.recognition.layout import read_zone
            try:
                lay = layout(int(zone.get("seite", 1)))
            except Exception:
                lay = None
            v, how = read_zone(lay, zone, key) if lay else ("", "")
            if v:
                r["fields"][fkey] = found_for(key, v, 0.97, f"gelernt: Bereich {how}")
                hits.append(key)
                continue
        if not label:
            continue
        v = _value_after_label(text, label, key)
        if not v:
            continue
        r["fields"][fkey] = found_for(key, v, 0.95, f"gelernt: {label}")
        hits.append(key)
    return hits
