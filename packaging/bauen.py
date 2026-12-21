"""Fertiges Programm bauen - der Zielrechner braucht kein Python.

    python packaging/bauen.py pyinstaller [--setup] [--ohne-tesseract]
    python packaging/bauen.py nuitka      [--setup] [--ohne-tesseract]
    python packaging/bauen.py pruefen     [--ohne-iscc]   (nur Voraussetzungen pruefen, nichts bauen)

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


def numeric_version() -> str:
    """Fuer die Windows-Dateiversion nur Zahlen: '1.2.2-rc1' -> '1.2.2'."""
    import re
    m = re.match(r"\d+(?:\.\d+){0,3}", version())
    return m.group(0) if m else "0.0.0"


def run(cmd: list[str]) -> None:
    """Fuehrt einen Schritt aus und reicht seine Ausgabe weiter. Schlaegt er fehl, steht am Schluss die
    eigentliche Fehlermeldung des Werkzeugs (z. B. ISCC: Zeile und Grund) statt eines Python-Tracebacks."""
    print(">", " ".join(str(c) for c in cmd), flush=True)
    tail: list[str] = []
    proc = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace")
    for line in proc.stdout:
        print(line, end="", flush=True)
        if line.strip():
            tail = (tail + [line.rstrip()])[-40:]
    rc = proc.wait()
    if rc:
        name = Path(str(cmd[0])).name
        hits = [ln for ln in tail if any(w in ln for w in ("Error", "Fehler", "error", "Line ", "Zeile "))]
        detail = "\n".join((hits or tail)[-12:])
        raise SystemExit(f"FEHLER: {name} ist mit Code {rc} abgebrochen.\n{detail}")


# ---------------------------------------------------------------- Rueckmeldung (die App zeigt das an)
STEPS = {"n": 0, "total": 0}


def step(text: str) -> None:
    """'SCHRITT 3/7: ...' - die App zeigt Schritt und Text in der Statuszeile."""
    STEPS["n"] += 1
    print(f"SCHRITT {STEPS['n']}/{STEPS['total']}: {text}", flush=True)


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def progress(label: str):
    """Fortschritt in Bytes: 'FORTSCHRITT: label 37 % (1.2 von 3.4 GB)' - je Prozent, hoechstens alle 2 s."""
    import time
    last = {"pct": -1, "t": 0.0}

    def cb(done: int, total: int) -> None:
        pct = int(100 * done / total) if total else 100
        now = time.monotonic()
        if pct != last["pct"] and (now - last["t"] >= 2 or pct == 100 or last["pct"] < 0):
            last["pct"], last["t"] = pct, now
            print(f"FORTSCHRITT: {label} {pct} % ({_gb(done)} von {_gb(total)})", flush=True)
    return cb


class still_running:
    """Bei langen Arbeiten ohne eigene Ausgabe alle 10 s: '... laeuft noch: text (2:15)'."""

    def __init__(self, text: str, every: float = 10.0):
        self.text, self.every = text, every

    def __enter__(self):
        import threading
        import time
        self.t0, self.stop = time.monotonic(), threading.Event()

        def beat():
            while not self.stop.wait(self.every):
                sec = int(time.monotonic() - self.t0)
                print(f"... laeuft noch: {self.text} ({sec // 60}:{sec % 60:02d})", flush=True)
        self.th = threading.Thread(target=beat, daemon=True)
        self.th.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.th.join(1)
        return False


def copy_with_progress(src: Path, dst: Path) -> Path:
    """Kopieren in Stuecken mit Fortschritt (USB-Stick: bei GB-Dateien sonst minutenlang keine Rueckmeldung)."""
    src, dst = Path(src), Path(dst)
    total, done = src.stat().st_size, 0
    cb = progress(f"Kopieren {src.name}")
    tmp = dst.with_name(dst.name + ".partial")
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        while True:
            chunk = fin.read(8 << 20)
            if not chunk:
                break
            fout.write(chunk)
            done += len(chunk)
            cb(done, total)
    shutil.copystat(src, tmp)
    os.replace(tmp, dst)
    return dst


def check_models(path: Path) -> str:
    """Kontrolle nach dem Bauen: welche KI-Modelle stecken wirklich im Paket bzw. in der Modell-ZIP?"""
    import json
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            mk = next((n for n in z.namelist() if n.endswith("rechnungs-sortierer-modelle.json")), None)
            if mk is None:
                return f"KI-Modelle: KEINE in {Path(path).name}"
            info = json.loads(z.read(mk).decode("utf-8"))
            pre = mk[: -len("rechnungs-sortierer-modelle.json")]
            blobs = [i for i in z.infolist() if i.filename.startswith(pre + "blobs/")]
            size = sum(i.file_size for i in blobs)
            return (f"KI-Modelle geprueft: {', '.join(info.get('modelle') or [])} - {len(blobs)} Bausteine, "
                    f"{_gb(size)} in {Path(path).name}")
    except (OSError, zipfile.BadZipFile, ValueError) as e:
        return f"KI-Modelle: Pruefung fehlgeschlagen ({e})"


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
           "--include-data-dir=app/docs=app/docs",
           "--include-data-files=app/db/schema.sql=app/db/schema.sql",
           "--include-data-files=README.md=README.md",
           "--nofollow-import-to=pytest,tkinter,IPython,matplotlib,numpy,pandas,scipy,pymupdf.layout",
           f"--output-dir={BUILD / 'nuitka'}", "--output-filename=Rechnungs-Sortierer" + EXE,
           "--company-name=privat", "--product-name=Rechnungs-Sortierer", f"--file-version={numeric_version()}",
           f"--product-version={numeric_version()}"]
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
        print("WARNUNG: Tesseract auf diesem Rechner nicht gefunden - die Texterkennung ist NICHT im Paket. Auf dem "
              "neuen Rechner bietet das Setup bzw. Hilfe > Systempruefung die Installation an (oder hier zuerst: "
              "winget install UB-Mannheim.TesseractOCR, dann neu bauen).", flush=True)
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
    print(f"Tesseract mitgepackt aus {src} (Sprachen: "
          f"{', '.join(sorted(p.stem for p in tessdata.glob('*.traineddata')))})", flush=True)
    return True


# ---------------------------------------------------------------- Pakete
def make_zip(out: Path, variant: str, with_data: bool = False, models: list[str] | None = None,
             pull: list[str] | None = None, folder: Path | None = None) -> Path:
    sys.path.insert(0, str(ROOT))
    from app.bundle import build_frozen
    target = (folder or DIST) / f"Rechnungs-Sortierer-{variant}_{version()}.zip"
    if models:
        print(f"KI-Modelle mitnehmen (als Datei): {', '.join(models)}", flush=True)
    with still_running("Programm und Daten ins ZIP-Paket packen"):
        build_frozen(target, with_data=with_data, program=out, models=models,
                     progress=progress("KI-Modelle ins Paket") if models else None, pull=pull)
    return target


def extras_for_setup(folder: Path, models: list[str] | None) -> list[Path]:
    """Neben die Setup.exe: nur die KI-Modelle (zu gross fuer eine EXE). Die Benutzerdaten sind in der Setup.exe.
    folder: gleich der Zielordner (kein zweites Kopieren von vielen GB)."""
    sys.path.insert(0, str(ROOT))
    from datetime import datetime
    if not models:
        return []
    from app.llm.modelpack import export_models
    print(f"KI-Modelle mitnehmen (als Datei neben der Setup.exe): {', '.join(models)}", flush=True)
    target = Path(folder) / f"rechnungs-sortierer-modelle_{datetime.now():%Y-%m-%d}.zip"
    return [export_models(models, target, progress=progress("KI-Modelle schreiben"))]


DOWNLOAD_MODELS = ["qwen3.5:4b"]                    # Download-Version: Text- und Bildmodell (beim Setup geladen)
DOWNLOAD_NAME = "Rechnungs-Sortierer-Setup"         # fester Name: .../releases/latest/download/<Name>.exe


def prepare_download(out: Path) -> list[Path]:
    """Download-Version: Standard-Einstellungen (Profil 'Standard', qwen3.5:4b) und das gemeinsame Gelernte
    (gemeinsam/beitraege) in den Programmordner legen. Keine Benutzerdaten."""
    added = []
    tpl = ROOT / "packaging" / "download" / "standard_einstellungen.json"
    shutil.copy2(tpl, out / tpl.name)
    added.append(out / tpl.name)
    src = ROOT / "gemeinsam" / "beitraege"
    if src.is_dir():
        dst = out / "gemeinsam" / "beitraege"
        dst.mkdir(parents=True, exist_ok=True)
        for f in sorted(src.glob("*.json")):
            shutil.copy2(f, dst / f.name)
            added.append(dst / f.name)
    print(f"Download-Version: Standard-Einstellungen und {len(added) - 1} Beitrag/Beiträge gemeinsames Gelerntes",
          flush=True)
    return added


def make_setup(out: Path, variant: str, with_data: bool = False, pull: list[str] | None = None,
               name: str | None = None) -> Path | None:
    """Setup.exe (Inno Setup). with_data: Benutzerdaten IN die Setup.exe (eine einzige Datei);
    pull: Modellliste - die Setup.exe bietet am Schluss an, sie aus dem Internet zu laden."""
    sys.path.insert(0, str(ROOT))
    from app.buildtools import find_iscc
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup nicht gefunden - kein Setup.exe (installieren: winget install JRSoftware.InnoSetup).")
        return None
    extra = []
    work = DIST / "_setup"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    if with_data:
        from app.datenpaket import export_data
        data = export_data(work / "rechnungs-sortierer-daten.zip")
        extra.append(f"/DDataZip={data}")
        print(f"Benutzerdaten in die Setup.exe: {data.stat().st_size / 1e6:.1f} MB", flush=True)
    if pull:
        from app.llm.modelpack import write_list
        extra += [f"/DModelList={write_list(pull, work / 'ki-modelle.txt')}", f"/DModelNames={', '.join(pull)}"]
    name = name or f"Rechnungs-Sortierer-Setup_{version()}_{variant}" + ("_mit-Daten" if with_data else "")
    with still_running("Inno Setup packt die Setup.exe (kann einige Minuten dauern)", every=20):
        run([iscc, f"/DSourceDir={out}", f"/DAppVersion={version()}", f"/DFileVersion={numeric_version()}",
             f"/DVariant={variant}", f"/DOutDir={DIST}",
             f"/DOutName={name}", *extra, str(ROOT / "packaging" / "setup.iss")])
    shutil.rmtree(work, ignore_errors=True)
    return DIST / f"{name}.exe"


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
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "pruefen":               # nur Voraussetzungen pruefen (inkl. Probe-Uebersetzung setup.iss)
        sys.path.insert(0, str(ROOT))
        from app.build_check import main as check_main
        return check_main(argv[1:])
    ap = argparse.ArgumentParser(description="Fertiges Programm bauen (ohne Python auf dem Zielrechner)")
    ap.add_argument("variante", choices=["pyinstaller", "nuitka"])
    ap.add_argument("--setup", action="store_true", help="zusaetzlich Setup.exe mit Inno Setup")
    ap.add_argument("--ohne-tesseract", action="store_true", help="Texterkennung nicht mitpacken")
    ap.add_argument("--ziel", help="Paket (ZIP) und Setup zusaetzlich in diesen Ordner kopieren")
    ap.add_argument("--daten", action="store_true", help="Benutzerdaten mitnehmen (ins Paket, neben die Setup.exe)")
    ap.add_argument("--modelle", nargs="+", metavar="MODELL", help="diese KI-Modelle (Ollama) mitnehmen")
    ap.add_argument("--download", action="store_true",
                    help="Download-Version (GitHub): Setup ohne Benutzerdaten, nur Profil 'Standard', "
                         f"KI-Modell {', '.join(DOWNLOAD_MODELS)} wird beim Setup aus dem Internet geladen")
    ap.add_argument("--modelle-internet", action="store_true",
                    help="mit --modelle: nicht mitnehmen, sondern auf dem neuen Rechner aus dem Internet laden")
    args = ap.parse_args(argv)
    if args.download:
        if args.daten:
            raise SystemExit("FEHLER: --download nimmt keine Benutzerdaten mit (ohne --daten aufrufen)")
        args.setup, args.modelle, args.modelle_internet = True, list(DOWNLOAD_MODELS), True
    DIST.mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT))
    from app.build_check import iss_problems
    if args.setup and (probs := iss_problems()):    # Fehler im Setup-Skript gleich melden, nicht nach dem Bauen
        raise SystemExit("FEHLER: setup.iss: " + "; ".join(probs))
    files = None if args.modelle_internet else args.modelle      # Modell-Dateien mitnehmen
    pull = args.modelle if args.modelle_internet else None       # oder nur die Liste (ollama pull)
    ziel = Path(args.ziel) if args.ziel else None
    if ziel:
        ziel.mkdir(parents=True, exist_ok=True)
    same = ziel is None or ziel.resolve() == DIST.resolve()
    where = DIST if same else ziel                  # grosse Dateien gleich dorthin (nicht zweimal schreiben)
    # uebersetzen, testen, Setup/Paket (+ Tesseract, + Modell-Datei, + Setup kopieren)
    STEPS["total"] = 3 + (0 if args.ohne_tesseract else 1) + (1 if args.setup and files else 0) \
        + (1 if args.setup and not same else 0)
    step(f"Programm uebersetzen ({args.variante}) - dauert einige Minuten, Ausgabe folgt laufend")
    out = build_pyinstaller() if args.variante == "pyinstaller" else build_nuitka()
    if not args.ohne_tesseract:
        step("Texterkennung (Tesseract) mitkopieren")
        with still_running("Tesseract kopieren"):
            add_tesseract(out)
    step("Gebautes Programm kurz testen")
    smoke_test(out)
    if args.download:
        prepare_download(out)
    if os.environ.get("RS_UPDATE_TOKEN", "").strip():    # privates Repo: Token fuer Updates mitgeben
        (out / "update_token.txt").write_text(
            "# GitHub-Token fuer Updates (nur Leserecht auf das Repo). Achtung: wer das Programm hat, kann ihn lesen.\n"
            + os.environ["RS_UPDATE_TOKEN"].strip() + "\n", encoding="utf-8")
        print("HINWEIS: Update-Token (RS_UPDATE_TOKEN) ins Programm gelegt: update_token.txt", flush=True)
    print(f"Programmordner: {out}")
    if args.setup:                                  # Setup: EINE Datei (Programm + Daten), Modelle daneben
        step("Setup.exe erstellen" + (" (mit Benutzerdaten)" if args.daten else ""))
        setup = make_setup(out, args.variante, args.daten, pull, DOWNLOAD_NAME if args.download else None)
        pkg = None
        if not setup:
            step("ZIP-Paket erstellen (ohne Setup)")
            pkg = make_zip(out, args.variante, args.daten, files, pull, where)
    else:
        step("ZIP-Paket erstellen" + (" mit KI-Modellen" if files else ""))
        try:
            setup, pkg = None, make_zip(out, args.variante, args.daten, files, pull, where)
        except OSError as e:
            print(f"FEHLER: ZIP-Paket schreiben fehlgeschlagen: {e}")
            if "too large" in str(e).lower() or getattr(e, "errno", 0) == 27:
                print("Grund vermutlich: das Ziel ist FAT32 (keine Dateien ueber 4 GB).")
            return 3
    extras = []
    if setup and files:
        step("KI-Modelle als Datei schreiben" + ("" if same else f" (direkt nach {ziel})"))
        try:
            extras = extras_for_setup(where, files)
        except OSError as e:
            print(f"FEHLER: KI-Modelle schreiben fehlgeschlagen: {e}")
            if "too large" in str(e).lower() or getattr(e, "errno", 0) == 27:
                print("Grund vermutlich: das Ziel ist FAT32 (keine Dateien ueber 4 GB).")
            return 3
    if setup and not same:                          # Setup.exe (in dist gebaut) in den gewaehlten Ordner
        step(f"Setup.exe nach {ziel} kopieren")
        made = [setup]
        try:
            setup = copy_with_progress(setup, ziel / Path(setup).name)
        except OSError as e:
            big = max((Path(p).stat().st_size for p in made), default=0)
            print(f"FEHLER: Kopieren nach {ziel} fehlgeschlagen: {e}")
            if big > 4 * 1024 ** 3 - 1:
                print("Grund vermutlich: das Ziel ist FAT32 (keine Dateien ueber 4 GB). Die Dateien liegen in "
                      f"{DIST}.")
            for p in made:
                print(f"Liegt in:       {p}")
            return 3
    for p in ([pkg] if pkg and files else []) + extras:
        print(check_models(p), flush=True)
    if pull:
        print(f"KI-Modelle: werden auf dem neuen Rechner aus dem Internet geladen: {', '.join(pull)}", flush=True)
    if pkg:
        print(f"Paket:          {pkg}")
    for x in extras:
        print(f"Neben Setup:    {x}")
    if setup:
        print(f"Setup:          {setup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
