"""Benutzerdaten sichern und auf einen anderen Rechner mitnehmen.

Auf dem alten Rechner:   python -m app.cli --daten-export            (oder Daten_exportieren.bat)
  -> rechnungs-sortierer-daten_JJJJ-MM-TT.zip auf dem Desktop
Auf dem neuen Rechner:   die ZIP-Datei neben Installieren.bat legen - der Installer uebernimmt sie,
                         oder spaeter:  python -m app.cli --daten-import PFAD.zip

Im Paket: settings.json (Profile, Empfaenger, Pfade), kategorien.json, dokumenttypen.json,
lieferanten.json, gelernt.json, tabellen_vorlagen.json, Pruefungs-Verlauf, Ablage-Protokolle,
Fenster-Einstellungen und eigene Sprachdaten fuer die Texterkennung (tessdata).
Nicht im Paket: fehler.log. Die PDFs selbst (Eingang, Ablage, Archiv) gehoeren nicht dazu.
"""
from __future__ import annotations

import json
import platform
import zipfile
from datetime import datetime
from pathlib import Path

from app.settings import Settings, data_dir

MARKER = "rechnungs-sortierer-daten.json"
SKIP = {"fehler.log"}


def default_export_path(folder: str | Path | None = None) -> Path:
    """Vorschlag fuer den Export: zuletzt gewaehlter Ordner, sonst Desktop."""
    desk = Path.home() / "Desktop"
    base = Path(folder) if folder and Path(folder).is_dir() else (desk if desk.is_dir() else Path.home())
    return base / f"rechnungs-sortierer-daten_{datetime.now():%Y-%m-%d}.zip"


def export_data(target: Path | None = None) -> Path:
    """Ganzes Datenverzeichnis als ZIP. Liefert den Pfad."""
    src = data_dir()
    target = Path(target) if target else default_export_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    files = [p for p in sorted(src.rglob("*")) if p.is_file() and p.name not in SKIP and p != target]
    info = {"programm": "rechnungs-sortierer", "erstellt": datetime.now().isoformat(timespec="seconds"),
            "rechner": platform.node(), "datenordner": str(src), "dateien": len(files)}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MARKER, json.dumps(info, indent=2, ensure_ascii=False))
        for p in files:
            z.write(p, p.relative_to(src).as_posix())
    return target


def _backup_current(dst: Path) -> Path | None:
    files = [p for p in dst.rglob("*") if p.is_file()]
    if not files:
        return None
    backup = dst.parent / f"{dst.name}-sicherung_{datetime.now():%Y-%m-%d_%H%M%S}.zip"
    k = 2
    while backup.exists():                               # gleiche Sekunde: fruehere Sicherung nicht ueberschreiben
        backup = backup.with_name(f"{dst.name}-sicherung_{datetime.now():%Y-%m-%d_%H%M%S}_{k}.zip")
        k += 1
    with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, p.relative_to(dst).as_posix())
    return backup


def _clear(dst: Path) -> None:
    """Inhalt des Datenordners entfernen (nach der Sicherung)."""
    import shutil
    for p in list(dst.iterdir()):
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        except OSError:
            pass


def reset_data() -> list[str]:
    """Benutzerdaten zuruecksetzen (Setup: 'alles ueberschreiben' ohne mitgelieferte Daten): vorher sichern,
    dann leeren - beim naechsten Start gelten die Standard-Einstellungen."""
    dst = data_dir()
    backup = _backup_current(dst)
    _clear(dst)
    return ([f"Bisherige Daten gesichert: {backup}"] if backup else []) + [f"Benutzerdaten zurückgesetzt: {dst}"]


def import_data(package: Path, replace: bool = False) -> list[str]:
    """Datenpaket einspielen (vorhandene Daten werden vorher gesichert). replace=True: vorher alles Bisherige
    entfernen (Setup: 'alles ueberschreiben'), sonst werden nur die Dateien aus dem Paket ueberschrieben.
    Liefert Meldungen."""
    package = Path(package)
    msgs: list[str] = []
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
        if MARKER not in names:
            raise ValueError(f"{package.name} ist kein Datenpaket des Rechnungs-Sortierers")
        info = json.loads(z.read(MARKER).decode("utf-8"))
        dst = data_dir()
        backup = _backup_current(dst)
        if backup:
            msgs.append(f"Bisherige Daten gesichert: {backup}")
        if replace:
            _clear(dst)
            msgs.append("Bisherige Benutzerdaten ersetzt.")
        for n in names:
            if n == MARKER or n.endswith("/"):
                continue
            target = (dst / n).resolve()
            if dst.resolve() not in target.parents:          # Schutz vor '../' im Paket
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(n))
    msgs.append(f"Daten von '{info.get('rechner', '?')}' ({info.get('erstellt', '?')}) übernommen "
                f"nach {dst}")
    msgs += check_paths()
    return msgs


def _paths(st: Settings) -> list[tuple[str, str]]:
    out = [("eingang", st.input_dir), ("ablage", st.target_dir), ("archiv", st.archive_dir),
           ("unbekannt", st.unbekannt_dir)]
    for name, p in (st.profile or {}).items():
        if not isinstance(p, dict):
            continue
        for k in ("eingang", "archiv", "unbekannt"):
            out.append((f"Profil {name}: {k}", p.get(k, "")))
        for r in p.get("empfaenger", []):
            if isinstance(r, dict):
                out.append((f"Profil {name}, {r.get('name', '?')}: ablage", r.get("ablage", "")))
                out.append((f"Profil {name}, {r.get('name', '?')}: unbekannt", r.get("unbekannt", "")))
    return [(k, v) for k, v in out if v]


def check_paths() -> list[str]:
    """Pfade aus den Einstellungen pruefen (auf dem neuen Rechner koennen Laufwerke anders heissen)."""
    from app.settings import find_tesseract
    st = Settings.load()
    msgs = []
    if st.tesseract_cmd and not Path(st.tesseract_cmd).exists():
        st.tesseract_cmd = find_tesseract()
        st.save()
        msgs.append("Tesseract-Pfad angepasst: " + (st.tesseract_cmd or "nicht gefunden (Texterkennung aus)"))
    missing = [(k, v) for k, v in _paths(st) if not Path(v).exists()]
    if missing:
        msgs.append("Diese Ordner gibt es auf diesem Rechner (noch) nicht - anlegen oder Pfad ändern:")
        msgs += [f"  {k}: {v}" for k, v in missing]
        msgs.append('  Ändern z. B.: python -m app.cli --profil NAME --empfaenger "Vorname Name" ablage="D:\\Ablage"')
    else:
        msgs.append("Alle Ordner aus den Einstellungen sind vorhanden.")
    return msgs
