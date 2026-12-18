"""Ganze App exportieren: Installationspaket fuer einen anderen Rechner - auf Wunsch mit allen Benutzerdaten.

    python -m app.cli --app-export [ZIEL.zip]          (mit Daten)
    python -m app.cli --app-export ZIEL.zip --ohne-daten
    Oberflaeche: Datei > Ganze App exportieren…

Das Paket entpacken, Installieren.bat doppelklicken. Liegt ein Datenpaket darin
(rechnungs-sortierer-daten_*.zip), uebernimmt der Installer es automatisch.

Inhalt:
    Rechnungs-Sortierer-Installer/
        Installieren.bat, LIESMICH.txt
        installer/                 install.ps1, uninstall.ps1
        programm/                  app/, requirements.txt, README.md, start_gui.bat, Daten_exportieren.bat
        rechnungs-sortierer-daten_JJJJ-MM-TT.zip   (nur mit Daten)
Funktioniert aus dem Entwicklungsordner und aus einer installierten Version.
"""
from __future__ import annotations

import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from app import __version__

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
TOP = "Rechnungs-Sortierer-Installer"
PROGRAM_FILES = ["requirements.txt", "README.md", "start_gui.bat", "Daten_exportieren.bat"]

LIESMICH = """Rechnungs-Sortierer {version} - Installation auf einem neuen Rechner
=====================================================================

AUF DEM ALTEN RECHNER (Daten mitnehmen)
  1. Im Programmordner "Daten_exportieren.bat" doppelklicken
     (bei installierter Version: Startmenue > Rechnungs-Sortierer > Daten exportieren).
  2. Auf dem Desktop liegt jetzt  rechnungs-sortierer-daten_JJJJ-MM-TT.zip
     (Einstellungen, Profile, Empfaenger, Gelerntes, Vorlagen, Protokolle).

AUF DEM NEUEN RECHNER
  1. Dieses Paket entpacken (Rechtsklick > Alle extrahieren).
  2. Die Datei rechnungs-sortierer-daten_....zip in denselben Ordner wie Installieren.bat legen.
  3. Installieren.bat doppelklicken. Es braucht eine Internetverbindung und keine Administratorrechte.
     Falls Windows "Der Computer wurde durch Windows geschuetzt" meldet:
     "Weitere Informationen" > "Trotzdem ausfuehren".
     Liegt das Datenpaket schon im Paket (Export "Ganze App" mit Daten), ist Schritt 2 nicht noetig.
  4. Fragen mit Enter beantworten (Standard) oder j/n eingeben:
     - Tesseract (Texterkennung fuer Scans) installieren: ja
     - Datenpaket uebernehmen: ja
     - KI-Modelle: liegt ein Ordner "ki-modelle" (oder rechnungs-sortierer-modelle_....zip) im Paket,
       werden die Modelle ohne Internet eingespielt
     - Ollama/KI: nur wenn gewuenscht (ca. 5 GB)
  5. Am Ende listet der Installer Ordner aus den Einstellungen auf, die es auf diesem Rechner nicht gibt
     (Eingang, Ablage, Archiv ...). Diese anlegen oder die Pfade aendern, z. B. in
     Startmenue > Rechnungs-Sortierer Kommandozeile:
        python -m app.cli --profil NAME --empfaenger "Vorname Name" ablage="D:\\Ablage"
        python -m app.cli --profil NAME --einstellen eingang="D:\\Scans"

Handbuch:           in der App Hilfe > Handbuch (F1)
Installiert nach:   %LOCALAPPDATA%\\Programs\\Rechnungs-Sortierer
Benutzerdaten:      %APPDATA%\\rechnungs-sortierer
Start:              Desktop-Symbol "Rechnungs-Sortierer"
Aktualisieren:      neues Paket entpacken, Installieren.bat - Daten bleiben erhalten
Entfernen:          Einstellungen > Apps > Rechnungs-Sortierer > Deinstallieren
Protokoll:          %TEMP%\\rechnungs-sortierer-installation.log
"""


def default_target(with_data: bool = True, folder: str | Path | None = None) -> Path:
    """Vorschlag fuer das Installationspaket: zuletzt gewaehlter Ordner, sonst Desktop."""
    desk = Path.home() / "Desktop"
    base = Path(folder) if folder and Path(folder).is_dir() else (desk if desk.is_dir() else Path.home())
    kind = "Komplett" if with_data else "Installer"
    return base / f"Rechnungs-Sortierer-{kind}_{__version__.split()[0]}_{datetime.now():%Y-%m-%d}.zip"


LIESMICH_FERTIG = """Rechnungs-Sortierer {version} - fertiges Programm (ohne Python)
=================================================================

AUF DEM NEUEN RECHNER
  1. Dieses Paket entpacken (Rechtsklick > Alle extrahieren).
  2. Installieren.bat doppelklicken. Es braucht weder Internet noch Python noch Administratorrechte;
     die Texterkennung (Tesseract, Deutsch/Englisch) ist dabei, falls sie beim Bauen mitgepackt wurde.
     Falls Windows warnt: "Weitere Informationen" > "Trotzdem ausfuehren".
  3. Liegt ein Datenpaket (rechnungs-sortierer-daten_....zip) im Paket, werden Einstellungen, Profile,
     Gelerntes und Vorlagen uebernommen. Danach meldet der Installer Ordner, die es hier nicht gibt.
  4. Liegt ein Ordner "ki-modelle" im Paket, werden die KI-Modelle eingespielt (Ollama selbst muss
     installiert sein bzw. werden: https://ollama.com/download).

Handbuch:           in der App Hilfe > Handbuch (F1)
Installiert nach:   %LOCALAPPDATA%\\Programs\\Rechnungs-Sortierer
Benutzerdaten:      %APPDATA%\\rechnungs-sortierer
Start:              Desktop-Symbol "Rechnungs-Sortierer"
Entfernen:          Einstellungen > Apps > Rechnungs-Sortierer > Deinstallieren
"""


def build(target: Path | None = None, with_data: bool = True, models: list[str] | None = None,
          progress=None, pull: list[str] | None = None) -> Path:
    """Installationspaket schreiben. Liefert den Pfad.

    Laeuft das Programm als fertiges Programm (PyInstaller/Nuitka), wird der Programmordner selbst
    verpackt - der andere Rechner braucht dann kein Python.
    """
    from app.settings import is_frozen
    target = Path(target) if target else default_target(with_data)
    if target.is_dir():
        target = target / default_target(with_data).name
    target.parent.mkdir(parents=True, exist_ok=True)
    if is_frozen():
        return build_frozen(target, with_data, models=models, progress=progress, pull=pull)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        inst = APP_DIR / "installer"
        z.write(inst / "Installieren.bat", f"{TOP}/Installieren.bat")
        for f in ("install.ps1", "uninstall.ps1"):
            z.write(inst / f, f"{TOP}/installer/{f}")
        z.writestr(f"{TOP}/LIESMICH.txt", "\ufeff" + LIESMICH.format(version=__version__).replace("\n", "\r\n"))
        for f in PROGRAM_FILES:
            if (ROOT / f).exists():
                z.write(ROOT / f, f"{TOP}/programm/{f}")
        for p in sorted(APP_DIR.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                z.write(p, f"{TOP}/programm/app/{p.relative_to(APP_DIR).as_posix()}")
        if with_data:
            from app.datenpaket import export_data
            with tempfile.TemporaryDirectory() as tmp:
                data = export_data(Path(tmp) / f"rechnungs-sortierer-daten_{datetime.now():%Y-%m-%d}.zip")
                z.write(data, f"{TOP}/{data.name}")
        if models:                                   # KI-Modelle: Ordner ki-modelle (unkomprimiert)
            from app.llm.modelpack import PREFIX, add_to_zip
            add_to_zip(z, models, f"{TOP}/{PREFIX}", progress=progress)
        if pull:                                     # oder: Liste - der Installer laedt sie aus dem Internet
            from app.llm.modelpack import LIST_NAME
            z.writestr(f"{TOP}/{LIST_NAME}", "# KI-Modelle (ollama pull)\n" + "\n".join(pull) + "\n")
    return target


def build_frozen(target: Path, with_data: bool = True, program: Path | None = None,
                 models: list[str] | None = None, progress=None, pull: list[str] | None = None) -> Path:
    """Paket aus dem Ordner des fertigen Programms (Rechnungs-Sortierer.exe ...) + Installer ohne Python."""
    from app.settings import program_dir
    program = program or program_dir()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        inst = APP_DIR / "installer"
        z.writestr(f"{TOP}/Installieren.bat",
                   "@echo off\r\nrem Rechnungs-Sortierer (fertiges Programm) installieren\r\n"
                   'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\\install_fertig.ps1" %*\r\n')
        for f in ("install_fertig.ps1", "uninstall.ps1"):
            z.write(inst / f, f"{TOP}/installer/{f}")
        z.writestr(f"{TOP}/LIESMICH.txt",
                   "\ufeff" + LIESMICH_FERTIG.format(version=__version__).replace("\n", "\r\n"))
        for p in sorted(program.rglob("*")):
            if p.is_file() and p.suffix.lower() != ".zip":
                z.write(p, f"{TOP}/programm/{p.relative_to(program).as_posix()}")
        if with_data:
            from app.datenpaket import export_data
            with tempfile.TemporaryDirectory() as tmp:
                data = export_data(Path(tmp) / f"rechnungs-sortierer-daten_{datetime.now():%Y-%m-%d}.zip")
                z.write(data, f"{TOP}/{data.name}")
        if models:                                   # KI-Modelle: Ordner ki-modelle (unkomprimiert)
            from app.llm.modelpack import PREFIX, add_to_zip
            add_to_zip(z, models, f"{TOP}/{PREFIX}", progress=progress)
        if pull:                                     # oder: Liste - der Installer laedt sie aus dem Internet
            from app.llm.modelpack import LIST_NAME
            z.writestr(f"{TOP}/{LIST_NAME}", "# KI-Modelle (ollama pull)\n" + "\n".join(pull) + "\n")
    return target
