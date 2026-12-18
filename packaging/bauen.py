"""Fertiges Programm bauen - der Zielrechner braucht kein Python.

    python packaging/bauen.py pyinstaller [--setup] [--ohne-tesseract]
    python packaging/bauen.py nuitka      [--setup] [--ohne-tesseract]

Unter Windows ausfuehren (in der .venv des Projekts). Ergebnis in dist/:
    Rechnungs-Sortierer-<variante>/                Programmordner (Rechnungs-Sortierer.exe ...)
    Rechnungs-Sortierer-<variante>_<version>.zip   Paket mit Installieren.bat (ohne Python, ohne Daten)
    Rechnungs-Sortierer-Setup_<version>_<variante>.exe   mit --setup (Inno Setup 6 noetig)

PyInstaller ("ein Ordner"): zwei Programme im selben Ordner - Rechnungs-Sortierer.exe (Oberflaeche) und
rs.exe (Kommandozeile). Bauzeit wenige Minuten.
Nuitka: uebersetzt den Python-Code nach C und kompiliert ihn (C-Compiler wird bei Bedarf selbst geladen).
Eine Rechnungs-Sortierer.exe fuer beides: ohne Angaben Oberflaeche, mit 'cli' davor Kommandozeile
(rs.cmd ruft das auf). Bauzeit deutlich laenger (20-60 Minuten).
Tesseract (Texterkennung) wird aus der Installation auf dem Bau-Rechner mitkopiert, dazu die
Sprachdaten Deutsch und Englisch.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
EXE = ".exe" if os.name == "nt" else ""
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{lang}.traineddata"


def version() -> str:
    sys.path.insert(0, str(ROOT))
    from app import __version__
    return __version__.split()[0]


def run(cmd: list[str]) -> None:
    print(">", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def ensure(module: str, *packages: str) -> None:
    try:
        __import__(module)
    except ImportError:
        run([sys.executable, "-m", "pip", "install", *packages])


# ---------------------------------------------------------------- Bauen
def build_pyinstaller() -> Path:
    ensure("PyInstaller", "pyinstaller>=6.10")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(BUILD / "pyinstaller"),
         "--workpath", str(BUILD / "pyinstaller-work"), str(ROOT / "packaging" / "rechnungs_sortierer.spec")])
    out = DIST / "Rechnungs-Sortierer-pyinstaller"
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(BUILD / "pyinstaller" / "Rechnungs-Sortierer", out)
    return out


def build_nuitka() -> Path:
    ensure("nuitka", "nuitka>=2.4", "ordered-set", "zstandard")
    icon = ROOT / "packaging" / "icon.ico"
    cmd = [sys.executable, "-m", "nuitka", "--standalone", "--assume-yes-for-downloads",
           "--enable-plugin=pyside6", "--include-package=app",
           "--include-data-dir=app/recognition/standard_historie=app/recognition/standard_historie",
           "--include-data-files=app/recognition/standard_kategorien.json=app/recognition/standard_kategorien.json",
           "--include-data-dir=app/installer=app/installer",
           "--include-data-dir=app/gui/assets=app/gui/assets",
           "--include-data-files=app/db/schema.sql=app/db/schema.sql",
           "--include-data-files=README.md=README.md",
           "--nofollow-import-to=pytest,tkinter,IPython,matplotlib,numpy,pandas,scipy,pymupdf.layout",
           f"--output-dir={BUILD / 'nuitka'}", "--output-filename=Rechnungs-Sortierer" + EXE,
           "--company-name=privat", "--product-name=Rechnungs-Sortierer", f"--file-version={version()}",
           f"--product-version={version()}"]
    if os.name == "nt":
        cmd.append("--windows-console-mode=attach")        # Fenster ohne Konsole; 'cli' im Terminal mit Ausgabe
        if icon.exists():
            cmd.append(f"--windows-icon-from-ico={icon}")
    cmd.append(str(ROOT / "packaging" / "entry_gui.py"))
    run(cmd)
    out = DIST / "Rechnungs-Sortierer-nuitka"
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(BUILD / "nuitka" / "entry_gui.dist", out)
    # gleicher Aufruf wie bei PyInstaller: rs --profile
    (out / "rs.cmd").write_text('@"%~dp0Rechnungs-Sortierer.exe" cli %*\r\n', encoding="ascii")
    return out


# ---------------------------------------------------------------- Tesseract
def find_tesseract_dir() -> Path | None:
    cands = [Path(r"C:\Program Files\Tesseract-OCR"), Path(r"C:\Program Files (x86)\Tesseract-OCR")]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR")
    which = shutil.which("tesseract")
    if which and os.name == "nt":
        cands.insert(0, Path(which).parent)
    return next((c for c in cands if (c / ("tesseract" + EXE)).exists()), None)


def add_tesseract(out: Path) -> bool:
    src = find_tesseract_dir()
    if not src:
        print("Hinweis: Tesseract nicht gefunden - das Programm nutzt dann eine Tesseract-Installation auf dem "
              "Zielrechner (oder installieren: winget install UB-Mannheim.TesseractOCR).")
        return False
    dst = out / "tesseract"
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("unins*", "*.html", "doc"))
    tessdata = dst / "tessdata"
    tessdata.mkdir(exist_ok=True)
    for lang in ("deu", "eng"):
        f = tessdata / f"{lang}.traineddata"
        if not f.exists():
            print(f"Sprachdaten {lang} laden ...")
            urllib.request.urlretrieve(TESSDATA_URL.format(lang=lang), f)
    print(f"Tesseract mitgepackt aus {src}")
    return True


# ---------------------------------------------------------------- Pakete
def make_zip(out: Path, variant: str, with_data: bool = False, models: list[str] | None = None) -> Path:
    sys.path.insert(0, str(ROOT))
    from app.bundle import build_frozen
    target = DIST / f"Rechnungs-Sortierer-{variant}_{version()}.zip"
    last = [0]

    def progress(done: int, total: int) -> None:          # fuer das Protokoll der App: alle ~10 %
        pct = int(100 * done / total) if total else 100
        if pct >= last[0] + 10 or pct == 100:
            last[0] = pct
            print(f"KI-Modelle ins Paket: {pct} %", flush=True)
    if models:
        print(f"KI-Modelle mitnehmen: {', '.join(models)}", flush=True)
    build_frozen(target, with_data=with_data, program=out, models=models, progress=progress)
    return target


def extras_for_setup(folder: Path, with_data: bool, models: list[str] | None) -> list[Path]:
    """Neben die Setup.exe: Datenpaket und KI-Modelle (Setup.exe spielt beides ein, wenn es daneben liegt)."""
    sys.path.insert(0, str(ROOT))
    from datetime import datetime
    out = []
    if with_data:
        from app.datenpaket import export_data
        out.append(export_data(folder / f"rechnungs-sortierer-daten_{datetime.now():%Y-%m-%d}.zip"))
    if models:
        from app.llm.modelpack import export_models
        out.append(export_models(models, folder / f"rechnungs-sortierer-modelle_{datetime.now():%Y-%m-%d}.zip"))
    return out


def make_setup(out: Path, variant: str) -> Path | None:
    sys.path.insert(0, str(ROOT))
    from app.buildtools import find_iscc
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup nicht gefunden - kein Setup.exe (installieren: winget install JRSoftware.InnoSetup).")
        return None
    run([iscc, f"/DSourceDir={out}", f"/DAppVersion={version()}", f"/DVariant={variant}", f"/DOutDir={DIST}",
         str(ROOT / "packaging" / "setup.iss")])
    return DIST / f"Rechnungs-Sortierer-Setup_{version()}_{variant}.exe"


def smoke_test(out: Path) -> None:
    """Gebautes Programm einmal starten: Version und Datenordner."""
    cli = out / ("rs" + EXE)
    cmd = [str(cli), "--version"] if cli.exists() else [str(out / ("Rechnungs-Sortierer" + EXE)), "cli", "--version"]
    print(">", " ".join(cmd))
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    print(res.stdout.strip() or res.stderr.strip())
    if res.returncode != 0 or "Rechnungs-Sortierer" not in res.stdout:
        raise SystemExit("Test des gebauten Programms fehlgeschlagen")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fertiges Programm bauen (ohne Python auf dem Zielrechner)")
    ap.add_argument("variante", choices=["pyinstaller", "nuitka"])
    ap.add_argument("--setup", action="store_true", help="zusaetzlich Setup.exe mit Inno Setup")
    ap.add_argument("--ohne-tesseract", action="store_true", help="Texterkennung nicht mitpacken")
    ap.add_argument("--ziel", help="Paket (ZIP) und Setup zusaetzlich in diesen Ordner kopieren")
    ap.add_argument("--daten", action="store_true", help="Benutzerdaten mitnehmen (ins Paket, neben die Setup.exe)")
    ap.add_argument("--modelle", nargs="+", metavar="MODELL", help="diese KI-Modelle (Ollama) mitnehmen")
    args = ap.parse_args(argv)
    DIST.mkdir(exist_ok=True)
    out = build_pyinstaller() if args.variante == "pyinstaller" else build_nuitka()
    if not args.ohne_tesseract:
        add_tesseract(out)
    smoke_test(out)
    print(f"Programmordner: {out}")
    pkg = make_zip(out, args.variante, args.daten, args.modelle)
    setup = make_setup(out, args.variante) if args.setup else None
    extras = extras_for_setup(DIST, args.daten, args.modelle) if setup else []
    if args.ziel:                                   # gewaehlter Ordner (z. B. USB-Stick, Netzlaufwerk)
        ziel = Path(args.ziel)
        ziel.mkdir(parents=True, exist_ok=True)
        if ziel.resolve() != Path(pkg).parent.resolve():
            pkg = Path(shutil.copy2(pkg, ziel / Path(pkg).name))
            if setup:
                setup = Path(shutil.copy2(setup, ziel / Path(setup).name))
                extras = [Path(shutil.copy2(x, ziel / x.name)) for x in extras]
    print(f"Paket:          {pkg}")
    for x in extras:
        print(f"Neben Setup:    {x}")
    if setup:
        print(f"Setup:          {setup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
