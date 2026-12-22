"""Voraussetzungen fuer 'Programm bauen' pruefen (Datei > Programm bauen > Voraussetzungen pruefen,
bzw. `python packaging/bauen.py pruefen`).

Prueft auf dem Bau-Rechner: Windows, Python, Pakete, PyInstaller/Nuitka, Inno Setup (mit deutscher Sprache),
Tesseract samt Sprachdaten, die Bau-Dateien, freien Platz und das Setup-Skript (setup.iss). Mit iscc=True
wird setup.iss zusaetzlich mit Inno Setup probeweise uebersetzt (mit einem Mini-Programm, dauert Sekunden) -
so findet man Fehler im Setup-Skript, ohne das ganze Programm zu bauen.
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app.system_check import Item

PACKAGES = [("fitz", "pymupdf"), ("pytesseract", "pytesseract"), ("PIL", "pillow"), ("rapidfuzz", "rapidfuzz"),
            ("PySide6", "PySide6")]
OPTIONAL = [("extract_msg", "extract-msg", "Outlook-Mails (.msg)"), ("xlrd", "xlrd", "alte Excel-Dateien (.xls)"),
            ("pillow_heif", "pillow-heif", "iPhone-Fotos (.heic)"),
            ("win32com", "pywin32", "Office-Vorschau (Word/Excel/PowerPoint)")]
BUILD_FILES = ["packaging/bauen.py", "packaging/rechnungs_sortierer.spec", "packaging/entry_gui.py",
               "packaging/entry_cli.py", "packaging/setup.iss", "packaging/icon.ico"]
MIN_FREE = 3 * 1024 ** 3          # Bauen braucht etwa 1-2 GB (build\ und dist\), plus Reserve


def root() -> Path:
    from app.settings import program_dir
    return program_dir()


# ---------------------------------------------------------------- setup.iss ohne Inno Setup pruefen
def pascal_problems(code: str) -> list[str]:
    """Kleiner Pascal-Scanner fuer den [Code]-Teil von setup.iss: Kommentare, die zu frueh enden
    ('{ ... {app} ... }' - der haeufigste Fehler), offene Kommentare/Strings, begin/end, die nicht aufgehen."""
    probs, i, depth, line = [], 0, 0, 1
    while i < len(code):
        ch = code[i]
        if ch == "\n":
            line += 1
        if code.startswith("//", i):
            j = code.find("\n", i)
            i = len(code) if j < 0 else j
            continue
        if ch == "{":
            j = code.find("}", i)
            if j < 0:
                probs.append(f"Zeile {line}: Kommentar {{ ohne }}")
                break
            if "{" in code[i + 1:j]:
                probs.append(f"Zeile {line}: '{{' in einem {{...}}-Kommentar - der Kommentar endet zu frueh "
                             "(Kommentare mit // schreiben)")
            line += code[i:j].count("\n")
            i = j + 1
            continue
        if code.startswith("(*", i):
            j = code.find("*)", i)
            if j < 0:
                probs.append(f"Zeile {line}: Kommentar (* ohne *)")
                break
            line += code[i:j].count("\n")
            i = j + 2
            continue
        if ch == "'":
            j = code.find("'", i + 1)
            if j < 0 or "\n" in code[i:j]:
                probs.append(f"Zeile {line}: Text in '...' ohne Ende")
                break
            i = j + 1
            continue
        m = re.match(r"[A-Za-z_]\w*", code[i:i + 64])
        if m:
            w = m.group().lower()
            if w in ("begin", "case", "try", "record"):     # record ... end; (Typen, z. B. TMemoryStatusEx)
                depth += 1
            elif w == "end":
                depth -= 1
                if depth < 0:
                    probs.append(f"Zeile {line}: 'end' ohne 'begin'")
                    depth = 0
            i += len(m.group())
            continue
        i += 1
    if depth:
        probs.append(f"begin/end gehen nicht auf ({depth} offen)")
    return probs


def iss_problems(path: Path | None = None) -> list[str]:
    """Pruefungen am Setup-Skript ohne Inno Setup (laufen auch in den Tests)."""
    path = path or root() / "packaging" / "setup.iss"
    try:
        raw = path.read_bytes()
    except OSError as e:
        return [f"{path} nicht lesbar: {e}"]
    probs = []
    if not raw.startswith(b"\xef\xbb\xbf") and any(b > 127 for b in raw):
        probs.append("setup.iss hat Umlaute, aber kein UTF-8-BOM - Inno Setup zeigt sie falsch an")
    text = raw.decode("utf-8-sig", errors="replace")
    head, _, code = text.partition("[Code]")
    off = head.count("\n")
    for p in pascal_problems(code):
        probs.append(re.sub(r"^Zeile (\d+)", lambda m: f"Zeile {int(m.group(1)) + off}", p))
    for name in sorted(set(re.findall(r"\{code:(\w+)", text)) | set(re.findall(r"Check:\s*(\w+)", text))):
        if not re.search(rf"function\s+{name}\s*\(", code):
            probs.append(f"Funktion {name} wird benutzt, fehlt aber im [Code]-Teil")
    opens = len(re.findall(r"^\s*#if", text, re.M))
    ends = len(re.findall(r"^\s*#endif", text, re.M))
    if opens != ends:
        probs.append(f"#if/#ifdef ({opens}) und #endif ({ends}) gehen nicht auf")
    return probs


# ---------------------------------------------------------------- Werkzeuge suchen
def find_tesseract_dir() -> Path | None:
    from app.settings import Settings
    cands = []
    try:
        exe = Settings.load().tesseract_cmd
        if exe:
            cands.append(Path(exe).parent)
    except Exception:
        pass
    which = shutil.which("tesseract")
    if which:
        cands.append(Path(which).parent)
    cands += [Path(r"C:\Program Files\Tesseract-OCR"), Path(r"C:\Program Files (x86)\Tesseract-OCR")]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR")
    exe_name = "tesseract.exe" if os.name == "nt" else "tesseract"
    for c in cands:
        try:
            if (c / exe_name).exists():
                return c
        except OSError:
            continue
    return None


def iscc_test_compile(iscc: str, timeout: int = 180) -> tuple[bool, str]:
    """setup.iss mit einem Mini-Programm uebersetzen - einmal ohne, einmal mit Daten und Modell-Liste
    (alle #ifdef-Zweige). (ok, Meldung)."""
    iss = root() / "packaging" / "setup.iss"
    with tempfile.TemporaryDirectory(prefix="rs-iss-test-") as tmp:
        t = Path(tmp)
        prog = t / "prog"
        prog.mkdir()
        (prog / "Rechnungs-Sortierer.exe").write_bytes(b"MZ test")
        (prog / "rs.exe").write_bytes(b"MZ test")
        (t / "daten.zip").write_bytes(b"PK\x05\x06" + b"\0" * 18)
        (t / "ki-modelle.txt").write_text("qwen3.5:9b\n", encoding="utf-8")
        runs = [[], [f"/DDataZip={t / 'daten.zip'}", f"/DModelList={t / 'ki-modelle.txt'}",
                     "/DModelNames=qwen3.5:9b"]]
        for k, extra in enumerate(runs):
            cmd = [iscc, "/Q", f"/DSourceDir={prog}", "/DAppVersion=0.0.0", "/DVariant=test", f"/DOutDir={t}",
                   f"/DOutName=probe{k}", *extra, str(iss)]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                                     cwd=str(iss.parent))
            except (OSError, subprocess.TimeoutExpired) as e:
                return False, f"ISCC liess sich nicht starten: {e}"
            if res.returncode != 0:
                lines = [ln for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip()]
                hits = [ln for ln in lines if "rror" in ln or "Line" in ln or "Zeile" in ln] or lines[-6:]
                return False, (f"Probe-Uebersetzung {'mit Daten/Modell-Liste' if extra else 'einfach'} "
                               f"fehlgeschlagen (Code {res.returncode}): " + " | ".join(hits[-6:]))
    return True, "setup.iss laesst sich uebersetzen (mit und ohne Daten/Modell-Liste)"


# ---------------------------------------------------------------- Gesamtpruefung
def check(iscc: bool = True, want_setup: bool = True) -> list[Item]:
    from app.buildtools import find_iscc
    out: list[Item] = []
    win = os.name == "nt"
    out.append(Item("Windows", win, "Windows" if win else f"{sys.platform} – gebaut werden kann nur unter Windows "
                                                         "(oder per GitHub Actions)"))
    v = sys.version_info
    out.append(Item("Python", v >= (3, 11), f"{sys.version.split()[0]} ({sys.executable})"
                    + ("" if (v.major, v.minor) == (3, 13) else " – empfohlen ist 3.13 (getestet)"),
                    warn_only=v >= (3, 11) and (v.major, v.minor) != (3, 13)))
    venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    out.append(Item("Virtuelle Umgebung (.venv)", venv, sys.prefix if venv else
                    "nicht aktiv – bauen.py nimmt die Pakete des System-Pythons (besser: .venv\\Scripts\\activate)",
                    warn_only=True))
    miss = [pip for mod, pip in PACKAGES if importlib.util.find_spec(mod) is None]
    out.append(Item("Pakete (requirements.txt)", not miss, "alle vorhanden" if not miss else
                    "fehlen: " + ", ".join(miss) + " – pip install -r requirements.txt"))
    opt = [f"{pip} ({what})" for mod, pip, what in OPTIONAL
           if importlib.util.find_spec(mod) is None and not (pip == "pywin32" and not win)]
    out.append(Item("Zusatzpakete", not opt, "alle vorhanden" if not opt else
                    "fehlen (diese Dateiarten gehen im gebauten Programm nicht): " + "; ".join(opt), warn_only=True))
    for mod, name, how in (("PyInstaller", "PyInstaller", "pyinstaller>=6.10"), ("nuitka", "Nuitka", "nuitka>=2.4")):
        ok = importlib.util.find_spec(mod) is not None
        out.append(Item(name, ok, "installiert" if ok else f"nicht installiert – bauen.py installiert es selbst "
                        f"(braucht Internet; sonst: pip install {how})", warn_only=True))
    files = [f for f in BUILD_FILES if not (root() / f).exists()]
    out.append(Item("Bau-Dateien (packaging\\)", not files, "vollständig" if not files else "fehlen: " + ", ".join(files)))
    probs = iss_problems()
    out.append(Item("Setup-Skript (setup.iss)", not probs, "keine Fehler gefunden" if not probs else "; ".join(probs)))
    exe = find_iscc()
    if exe:
        from app.buildtools import iscc_language
        lang = iscc_language(exe)
        out.append(Item("Inno Setup 6 (für die Setup.exe)", lang is not None, exe if lang else
                        f"{exe} – Sprachdatei Languages\\German.isl nicht gefunden (Inno Setup neu installieren)"))
        if iscc and lang and not probs:
            ok, msg = iscc_test_compile(exe)
            out.append(Item("Setup probeweise übersetzen", ok, msg))
    else:
        out.append(Item("Inno Setup 6 (für die Setup.exe)", False,
                        "nicht gefunden – ohne Setup wird nur das ZIP-Paket gebaut. Installieren: "
                        "winget install JRSoftware.InnoSetup", install="innosetup", warn_only=not want_setup))
    tdir = find_tesseract_dir()
    if tdir:
        langs = set()
        try:
            langs = {p.stem for p in (tdir / "tessdata").glob("*.traineddata")}
        except OSError:
            pass
        miss = [x for x in ("deu", "eng") if x not in langs]
        out.append(Item("Tesseract (wird mitgepackt)", not miss and "osd" in langs, f"{tdir}" + (
            f" – {', '.join(miss)} fehlt, bauen.py lädt es aus dem Internet" if miss else "")
            + ("" if "osd" in langs else " – osd.traineddata fehlt (gedrehte Scans)"),
            warn_only=bool(miss) or "osd" not in langs))
    else:
        out.append(Item("Tesseract (wird mitgepackt)", False,
                        "nicht gefunden – das gebaute Programm hat dann keine Texterkennung (Setup bietet die "
                        "Installation am Zielrechner an). Besser: winget install UB-Mannheim.TesseractOCR",
                        install="tesseract", warn_only=True))
    try:
        free = shutil.disk_usage(root()).free
        out.append(Item("Freier Platz", free >= MIN_FREE, f"{free / 1024 ** 3:.1f} GB frei auf dem Laufwerk des "
                        f"Projekts (gebraucht: ca. 2-3 GB, mit KI-Modellen deren Grösse dazu)", warn_only=True))
    except OSError:
        pass
    return out


def text(items: list[Item]) -> str:
    return "\n".join(("OK      " if i.ok else ("HINWEIS " if i.warn_only else "FEHLT   ")) + f"{i.name}: {i.detail}"
                     for i in items)


def main(argv: list[str] | None = None) -> int:
    """Ausgabe fuer `python packaging/bauen.py pruefen`; Rueckgabe 1, wenn etwas Noetiges fehlt."""
    argv = list(argv or [])
    items = check(iscc="--ohne-iscc" not in argv, want_setup="--ohne-setup" not in argv)
    print(text(items))
    bad = [i for i in items if not i.ok and not i.warn_only]
    print("\nAlles bereit zum Bauen." if not bad else f"\n{len(bad)} Punkt(e) fehlen - siehe FEHLT.")
    return 1 if bad else 0
