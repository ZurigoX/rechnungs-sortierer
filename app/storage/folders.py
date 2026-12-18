"""Abgleich mit der bestehenden Ablage (Lieferanten-/Ersteller-Ordner)."""
from __future__ import annotations

import re
from pathlib import Path


def list_supplier_folders(target_dir: str | Path | None) -> list[str]:
    """Namen der Ordner direkt unter der Ablage-Wurzel."""
    if not target_dir:
        return []
    import os
    root = Path(target_dir)
    # os.scandir: die Angabe 'Ordner?' kommt unter Windows mit der Liste - EIN Zugriff auf das Netzlaufwerk
    # statt einer Rueckfrage beim Server je Eintrag (bei hunderten Lieferanten sonst viele Sekunden)
    try:
        with os.scandir(root) as it:
            names = [e.name for e in it if not e.name.startswith((".", "$", "_")) and e.is_dir()]
    except OSError:
        return []
    return sorted(names)


def suppliers_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "lieferanten.json"


def load_supplier_settings(path: Path | None = None) -> dict:
    """lieferanten.json: Einstellungen je Lieferant, z. B. {"Swisscom": {"typ_unterordner": true}}.

    Wird beim ersten Lauf mit einem Beispiel angelegt.
    """
    import json
    path = path or suppliers_path()
    if not path.exists():
        path.write_text(json.dumps({
            "_hinweis": ["Je Lieferant (Name wie der Ordner in der Ablage):",
                         "  typ_unterordner: true  = Ablage in Unterordnern nach Dokumenttyp (Rechnungen, Vertraege, ...)",
                         "  typ_unterordner: false = immer direkt in den Lieferanten-Ordner",
                         "  aliase: weitere Namen/Webadressen dieses Lieferanten, z. B. [\"Elektroberatungscenter\"]",
                         "Ohne Eintrag gilt settings.json 'typ_unterordner' (auto = wie in der Ablage vorhanden)."],
            "Beispiel Lieferant": {"typ_unterordner": True, "aliase": ["Anderer Name", "beispiel.ch"]},
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_") and k != "Beispiel Lieferant"}


def supplier_aliases(supplier_settings: dict) -> dict[str, str]:
    """{'Elektroberatungscenter': 'Bänziger + Zollinger GMBH', ...} aus lieferanten.json."""
    out = {}
    for folder, spec in supplier_settings.items():
        for a in spec.get("aliase", []) if isinstance(spec, dict) else []:
            a = str(a).strip()
            if a:
                out[a.rsplit(".", 1)[0] if re.fullmatch(r"[\w.-]+\.[a-z]{2,}", a) else a] = folder
    return out


def remember_alias(folder: str, alias: str, path: Path | None = None) -> bool:
    """Weiteren Namen eines bestehenden Lieferanten-Ordners in lieferanten.json merken.

    Wird genutzt, wenn in der Pruefmaske ein erkannter Name einem Ordner zugeordnet wird.
    Liefert True, wenn etwas neu gespeichert wurde.
    """
    import json
    alias = alias.strip()
    if not folder or not alias or alias.lower() == folder.lower():
        return False
    path = path or suppliers_path()
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    spec = raw.get(folder) if isinstance(raw.get(folder), dict) else {}
    aliases = list(spec.get("aliase", []))
    if alias.lower() in {a.lower() for a in aliases}:
        return False
    spec["aliase"] = aliases + [alias]
    raw[folder] = spec
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    return True
