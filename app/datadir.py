"""Speicherort der Benutzerdaten waehlen und umziehen.

Beim Setup (und mit Installieren.bat) waehlt man den Ort; er steht in `datenordner.txt` im Programmordner.
In der App: Datei > Speicherort der Benutzerdaten… (kopiert die Daten und gilt ab dem naechsten Start).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

MARKERS = ("settings.json", "gelernt.json", "lieferanten.json")


def has_data(folder: Path) -> bool:
    try:
        return any((Path(folder) / m).exists() for m in MARKERS)
    except OSError:
        return False


def copy_data(src: Path, dst: Path) -> int:
    """Alle Dateien von src nach dst kopieren (vorhandene bleiben). Liefert die Anzahl kopierter Dateien."""
    src, dst = Path(src), Path(dst)
    n = 0
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in files:
            target = dst / rel / f
            if not target.exists():
                shutil.copy2(Path(root) / f, target)
                n += 1
    return n


def adopt_previous() -> str:
    """Neuer Speicherort (beim Setup gewaehlt) ist noch leer, am Standard-Ort liegen Daten: hinueberkopieren.
    Liefert eine Meldung ('' = nichts getan). Der alte Ort bleibt unveraendert (Sicherheit)."""
    from app.settings import default_data_dir, pointed_data_dir
    if os.environ.get("RS_DATA_DIR"):
        return ""
    new = pointed_data_dir()
    old = default_data_dir()
    if not new or new == old or has_data(new) or not has_data(old):
        return ""
    try:
        n = copy_data(old, new)
    except OSError as e:
        return f"Benutzerdaten nicht übernommen ({e}); sie liegen weiter in {old}"
    return f"Benutzerdaten von {old} nach {new} übernommen ({n} Dateien; der alte Ordner bleibt bestehen)."


def move_to(new: str | Path) -> tuple[Path, int]:
    """Datei > Speicherort der Benutzerdaten: aktuelle Daten nach new kopieren und den Ort festlegen.
    Gilt ab dem naechsten Start. Liefert (Zeiger-Datei, kopierte Dateien)."""
    from app.settings import data_dir, set_data_dir
    new = Path(new)
    cur = data_dir()
    if new.resolve() == cur.resolve():
        return set_data_dir(new), 0
    new.mkdir(parents=True, exist_ok=True)
    n = copy_data(cur, new)
    return set_data_dir(new), n
