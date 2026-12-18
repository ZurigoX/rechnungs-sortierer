"""Fertiges Programm bauen (aus der Oberflaeche: Datei > Programm bauen).

Ruft packaging/bauen.py auf; die Texte hier erklaeren die Varianten im Menue (Tooltips).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from app.settings import is_frozen, program_dir

VARIANTS = {
    "pyinstaller": (
        "PyInstaller – Modus «ein Ordner»",
        "Packt Python, alle Pakete und das Programm in einen Ordner mit Rechnungs-Sortierer.exe\n"
        "(Oberfläche) und rs.exe (Kommandozeile).\n"
        "• Bauzeit: wenige Minuten\n"
        "• Start schnell, Virenscanner melden selten etwas\n"
        "• Der Python-Code liegt (kompiliert) im Ordner – für den Eigengebrauch ideal\n"
        "Ergebnis: Programmordner + ZIP mit Installieren.bat (Ordner dist\\)."),
    "nuitka": (
        "Nuitka – kompiliert (C)",
        "Übersetzt den Python-Code nach C und kompiliert ihn zu einer echten Windows-Anwendung.\n"
        "• Bauzeit: 20–60 Minuten (C-Compiler wird beim ersten Mal selbst geladen)\n"
        "• Teilweise etwas schneller, Code schwerer auszulesen\n"
        "• Eine Rechnungs-Sortierer.exe; Kommandozeile mit 'cli' davor oder rs.cmd\n"
        "Ergebnis: Programmordner + ZIP mit Installieren.bat (Ordner dist\\)."),
}
SETUP_TIP = ("Zusätzlich eine Rechnungs-Sortierer-Setup.exe erstellen (Inno Setup 6):\n"
             "ein Installationsprogramm mit Startmenü, Desktop-Symbol und Deinstallation über\n"
             "Windows-Einstellungen › Apps. Liegt ein Benutzerdaten-ZIP neben der Setup.exe, werden\n"
             "die Daten übernommen. Inno Setup installieren: winget install JRSoftware.InnoSetup")


def script() -> Path:
    return program_dir() / "packaging" / "bauen.py"


def can_build() -> tuple[bool, str]:
    """(moeglich, Grund wenn nicht)."""
    if is_frozen():
        return False, ("Nur in der Python-Version möglich. Das fertige Programm gibt sich selbst weiter: "
                       "Datei › Ganze App exportieren.")
    if not script().exists():
        return False, f"Bau-Skript fehlt: {script()}"
    return True, ""


def find_iscc() -> str | None:
    """Inno Setup Compiler (ISCC.exe) oder None."""
    cands = [Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"), Path(r"C:\Program Files\Inno Setup 6\ISCC.exe")]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Inno Setup 6" / "ISCC.exe")
    return shutil.which("ISCC") or next((str(p) for p in cands if p.exists()), None)


def build_command(variant: str, setup: bool, target: str | Path | None = None, with_data: bool = False,
                  models: list[str] | None = None, internet: bool = False) -> list[str]:
    if variant not in VARIANTS:
        raise ValueError(variant)
    return ([sys.executable, "-u", str(script()), variant] + (["--setup"] if setup else [])
            + (["--ziel", str(target)] if target else []) + (["--daten"] if with_data else [])
            + (["--modelle", *models] if models else []) + (["--modelle-internet"] if models and internet else []))


def dist_dir() -> Path:
    return program_dir() / "dist"


def parse_result(output: str) -> dict[str, str]:
    """'Programmordner: ...', 'Paket: ...', 'Setup: ...' aus der Ausgabe von bauen.py."""
    out = {}
    for line in output.splitlines():
        for key in ("Programmordner", "Paket", "Setup", "Neben Setup", "Liegt in"):
            if line.startswith(key + ":"):
                out[key] = line.split(":", 1)[1].strip()
    return out
