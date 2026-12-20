"""Systempruefung: ist alles da, was die App braucht? (Texterkennung, Ollama, KI-Modelle, Ordner)

Gedacht fuer den neuen Rechner nach der Installation: zeigt, was fehlt, und kann Tesseract und Ollama
installieren (winget; Ollama notfalls direkt von ollama.com). Wird in der App unter Hilfe > Systempruefung,
in der Kommandozeile mit --systempruefung und im Setup (am Schluss) benutzt.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

OLLAMA_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
WINGET_IDS = {"ollama": "Ollama.Ollama", "tesseract": "UB-Mannheim.TesseractOCR",
              "innosetup": "JRSoftware.InnoSetup"}       # Inno Setup: nur zum Bauen der Setup.exe


@dataclass
class Item:
    name: str
    ok: bool
    detail: str
    install: str = ""          # "ollama" / "tesseract": kann installiert werden
    warn_only: bool = False    # fehlt, ist aber nicht schlimm (z. B. Ordner auf einem Netzlaufwerk)
    extra: dict = field(default_factory=dict)


def _exists(p) -> bool:
    """Gibt es den Pfad? Nie eine Ausnahme (Netzlaufwerk weg, ungueltiger Name, keine Rechte)."""
    try:
        return bool(p) and Path(p).exists()
    except (OSError, ValueError):
        return False


def tesseract_langs(exe: str, folder: Path | None, timeout: int = 15) -> list[str] | None:
    """Sprachen, die Tesseract mit diesem Sprachordner wirklich laden kann (--list-langs); None = unbekannt."""
    import os
    import subprocess
    env = dict(os.environ)
    if folder is not None:
        env["TESSDATA_PREFIX"] = str(folder)
    try:
        res = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, errors="replace",
                             timeout=timeout, env=env,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    lines = (res.stdout + "\n" + res.stderr).splitlines()
    if not any("List of available languages" in ln for ln in lines):
        return None
    return sorted({ln.strip() for ln in lines if ln.strip() and " " not in ln.strip() and ":" not in ln})


def check(settings=None, profile=None, ping_ollama: bool = True) -> list[Item]:
    from app.llm import modelpack
    from app.settings import Settings
    st = settings or Settings.load()
    out: list[Item] = []
    # Texterkennung
    exe = st.tesseract_cmd
    if exe and _exists(exe):
        # so pruefen, wie die Texterkennung wirklich arbeitet: EIN Sprachordner (nicht die Summe aller Ordner -
        # frueher war die Pruefung gruen, die Erkennung aber scheiterte an fehlenden Sprachen im eigenen Ordner)
        from app.pdf import ocr
        need = [x for x in (st.ocr_languages or "deu+eng").split("+") if x]
        folder = ocr.tessdata_for(st)
        used = folder or ocr.install_tessdata(st)
        langs = sorted(ocr._langs_in(used))
        listed = tesseract_langs(exe, folder)
        if listed is not None:                         # Tesseract selbst fragen (--list-langs)
            langs = listed
        miss = [l for l in need if l not in langs]
        where = f"Sprachdaten aus {used}" if used else "Sprachdaten der Installation"
        out.append(Item("Texterkennung (Tesseract)", not miss, f"{exe}" + (
            f" – Sprachdaten fehlen: {', '.join(miss)} ({where})" if miss
            else f" – Sprachen: {', '.join(langs[:6])} ({where})"), "" if not miss else "tesseract"))
        osd_dir = ocr.tessdata_for(st, "osd") or ocr.install_tessdata(st)
        has_osd = "osd" in ocr._langs_in(osd_dir) or "osd" in langs
        out.append(Item("Lage-Erkennung gedrehter Scans (osd)", has_osd,
                        "vorhanden" if has_osd else "osd.traineddata fehlt – gedrehte Scans werden nicht "
                        "aufgerichtet", warn_only=True))
    else:
        out.append(Item("Texterkennung (Tesseract)", False, "nicht gefunden – Scans werden nicht gelesen",
                        "tesseract"))
    # Ollama
    exe = modelpack.find_ollama()
    names = modelpack.ollama_names(timeout=3) if ping_ollama else None
    if not exe and names is None:
        out.append(Item("KI (Ollama)", False, "nicht installiert – KI-Funktionen und Modelle nicht verfügbar",
                        "ollama"))
    elif names is None:
        out.append(Item("KI (Ollama)", False, f"installiert ({exe}), läuft aber nicht – Ollama starten "
                        "(Startmenü) oder den Rechner neu anmelden", warn_only=True))
    else:
        out.append(Item("KI (Ollama)", True, f"läuft ({st.ollama_url}), {len(names)} Modell(e)"))
    # Modelle: Dateien vs. was Ollama meldet
    try:
        files = [m["name"] for m in modelpack.list_models()]
    except OSError:
        files = []
    known = set(names or []) | set(files)
    wanted = [m for m in dict.fromkeys([st.ollama_model, st.ollama_vision_model, *(st.ki_fragen_modelle or [])])
              if m]
    missing = [m for m in wanted if m not in known and m + ":latest" not in known]
    detail = f"{len(files)} Modell(e) in {modelpack.models_dir()}"
    if files and names is None:
        detail += " – Ollama läuft nicht, darum sieht die App sie noch nicht"
    if missing:
        detail += f"; eingestellt, aber nicht vorhanden: {', '.join(missing)}"
    out.append(Item("KI-Modelle", bool(files or names) and not missing, detail,
                    warn_only=True, extra={"fehlen": missing}))
    # Ordner des Profils (neuer Rechner: Netzlaufwerk evtl. nicht verbunden)
    if profile is not None:
        for label, p in _profile_paths(profile):
            ok = _exists(p)
            out.append(Item(f"Ordner: {label}", ok, str(p) if ok else f"{p} – nicht erreichbar (Laufwerk "
                            "verbunden? Sonst unter Datei › Profile verwalten anpassen)", warn_only=True))
    return out


def _profile_paths(profile) -> list[tuple[str, str]]:
    out = []
    if getattr(profile, "eingang", None):
        out.append(("Eingang", str(profile.eingang)))
    for r in getattr(profile, "empfaenger", []) or []:
        if getattr(r, "ablage", None):
            out.append((f"Ablage {r.name or ''}".strip(), str(r.ablage)))
    for attr, label in (("unbekannt", "Unbekannt"), ("archiv", "Archiv"), ("steuer_ordner", "Steuerordner")):
        v = getattr(profile, attr, None)
        if v:
            out.append((label, str(v)))
    return out


def text(items: list[Item]) -> str:
    return "\n".join(f"{'✔' if i.ok else ('⚠' if i.warn_only else '✘')} {i.name}: {i.detail}" for i in items)


# ---------------------------------------------------------------- installieren
def has_winget() -> bool:
    return bool(shutil.which("winget"))


def install(what: str, runner=None, log=print) -> bool:
    """Tesseract oder Ollama installieren. winget (mit Rueckfrage von Windows), Ollama notfalls direkt.
    runner(cmd) -> Rueckgabecode (Tests). Liefert True bei Erfolg."""
    run = runner or (lambda cmd: subprocess.run(cmd).returncode)
    if what not in WINGET_IDS:
        raise ValueError(what)
    if has_winget() or runner is not None:
        log(f"Installiere {what} mit winget ({WINGET_IDS[what]}) …")
        code = run(["winget", "install", "-e", "--id", WINGET_IDS[what], "--accept-source-agreements",
                    "--accept-package-agreements"])
        if code == 0:
            log(f"{what}: installiert.")
            return True
        log(f"{what}: winget meldet Code {code}.")
    if what == "ollama" and os.name == "nt":
        return _install_ollama_direct(run, log)
    if what == "tesseract":
        log("Tesseract bitte von https://github.com/UB-Mannheim/tesseract/wiki installieren (Deutsch anhaken).")
    return False


def _install_ollama_direct(run, log) -> bool:
    import tempfile
    target = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
    log(f"Lade Ollama von {OLLAMA_SETUP_URL} …")
    try:
        with urllib.request.urlopen(OLLAMA_SETUP_URL, timeout=60) as r, open(target, "wb") as f:
            total, done = int(r.headers.get("Content-Length") or 0), 0
            last = -10
            while True:
                chunk = r.read(4 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                pct = int(100 * done / total) if total else 0
                if pct >= last + 10:
                    last = pct
                    log(f"  {pct} % ({done / 1e6:.0f} MB)")
    except OSError as e:
        log(f"Herunterladen fehlgeschlagen: {e} – bitte https://ollama.com/download öffnen.")
        return False
    code = run([str(target), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    log("Ollama installiert." if code == 0 else f"Ollama-Installation meldet Code {code}.")
    return code == 0


def main_install(args: list[str]) -> int:
    """CLI: --installieren ollama|tesseract (Fenster bleibt offen, wenn vom Setup gestartet)."""
    ok = all(install(a) for a in args)
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nFertig - Enter druecken zum Schliessen.")
        except EOFError:
            pass
    return 0 if ok else 2
