"""Gelerntes zuruecksetzen - ganz oder teilweise, immer mit Sicherung.

Teile (PARTS):
  regeln      gelernt.json: wenn/dann-Regeln, Beschriftungen und Lagen je Lieferant
  iban        gelernt.json "_iban": IBAN -> Lieferant
  logos       gelernt.json "_logos": Logo-Fingerabdruecke
  beispiele   ki_beispiele.jsonl: Beispiele fuer die KI (und Quelle der Gegenwort-Vorschlaege)
  tabellen    tabellen_vorlagen.json: gelernte Spalten der Positionstabellen

Nicht beruehrt: Lieferanten-, Dokumenttyp- und Leistungsarten-Listen (von Hand gepflegt), Einstellungen,
Profile. Mit 'lieferant' wird nur das Gelernte dieses Lieferanten entfernt.

Vor dem Loeschen werden die Dateien nach <Datenordner>\\sicherung\\gelernt-JJJJMMTT-HHMMSS kopiert;
restore() spielt eine Sicherung zurueck.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

PARTS = {
    "regeln": "Regeln, Beschriftungen und Lagen je Lieferant",
    "iban": "IBAN-Zuordnungen",
    "logos": "Logos",
    "beispiele": "KI-Beispiele (auch Quelle für Gegenwort-Vorschläge)",
    "tabellen": "Tabellenvorlagen (Spalten der Positionen)",
}
FILES = ("gelernt.json", "ki_beispiele.jsonl", "tabellen_vorlagen.json")


def _dir() -> Path:
    from app.settings import data_dir
    return data_dir()


def backup() -> Path:
    target = _dir() / "sicherung" / time.strftime("gelernt-%Y%m%d-%H%M%S")
    k = 1
    while target.exists():
        target = target.with_name(target.name.split("_")[0] + f"_{k}")
        k += 1
    target.mkdir(parents=True)
    for name in FILES:
        src = _dir() / name
        if src.exists():
            shutil.copy2(src, target / name)
    return target


def backups() -> list[Path]:
    root = _dir() / "sicherung"
    return sorted((p for p in root.glob("gelernt-*") if p.is_dir()), reverse=True) if root.is_dir() else []


def restore(folder: Path) -> None:
    for name in FILES:
        src, dst = Path(folder) / name, _dir() / name
        if src.exists():
            shutil.copy2(src, dst)
        elif dst.exists():
            dst.unlink()


def counts(supplier: str = "") -> dict[str, int]:
    """Wie viele Eintraege je Teil (fuer die Anzeige im Dialog)."""
    from app.llm.examples import load
    from app.recognition.learned import load_learned
    data = load_learned()
    same = (lambda n: n.casefold() == supplier.casefold()) if supplier else (lambda n: True)
    logos = data.get("_logos") or {}
    out = {
        "regeln": sum(1 for k, v in data.items() if not k.startswith("_") and isinstance(v, dict) and same(k)),
        "iban": sum(1 for v in (data.get("_iban") or {}).values() if same(str(v))),
        "logos": sum(1 for v in logos.values()
                     if same(v.get("lieferant", "") if isinstance(v, dict) else str(v))),
        "beispiele": sum(1 for e in load() if same(e.get("werte", {}).get("Lieferant", ""))),
        "tabellen": 0,
    }
    try:
        tv = json.loads((_dir() / "tabellen_vorlagen.json").read_text(encoding="utf-8"))
        out["tabellen"] = sum(1 for k in tv if not k.startswith("_") and same(k)) if isinstance(tv, dict) else 0
    except (OSError, ValueError):
        pass
    return out


def reset(parts: set[str], supplier: str = "") -> tuple[Path, dict[str, int]]:
    """Gewaehlte Teile loeschen (nur fuer 'supplier', wenn angegeben). Liefert (Sicherung, geloeschte Anzahl)."""
    from app.llm import examples
    from app.recognition.learned import load_learned, save_learned
    before = counts(supplier)
    folder = backup()
    same = (lambda n: n.casefold() == supplier.casefold()) if supplier else (lambda n: True)
    data = load_learned()
    if "regeln" in parts:
        for k in [k for k, v in data.items() if not k.startswith("_") and isinstance(v, dict) and same(k)]:
            del data[k]
    if "iban" in parts:
        data["_iban"] = {i: s for i, s in (data.get("_iban") or {}).items() if not same(str(s))}
    if "logos" in parts:
        data["_logos"] = {h: v for h, v in (data.get("_logos") or {}).items()
                          if not same(v.get("lieferant", "") if isinstance(v, dict) else str(v))}
    for key in ("_iban", "_logos"):
        if key in data and not data[key]:
            del data[key]
    if parts & {"regeln", "iban", "logos"}:
        save_learned(data)
    if "beispiele" in parts:
        keep = [e for e in examples.load() if not same(e.get("werte", {}).get("Lieferant", ""))]
        examples._save(keep) if keep else examples.clear()
    if "tabellen" in parts:
        p = _dir() / "tabellen_vorlagen.json"
        try:
            tv = json.loads(p.read_text(encoding="utf-8"))
            tv = {k: v for k, v in tv.items() if k.startswith("_") or not same(k)} if isinstance(tv, dict) else {}
            p.write_text(json.dumps(tv, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            pass
    after = counts(supplier)
    return folder, {k: before[k] - after[k] for k in parts}
