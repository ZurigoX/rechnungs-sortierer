"""Benoetigte Python-Pakete pruefen und nachinstallieren (Python-Version, nicht im fertigen Programm).

Nach einem Update kann requirements.txt neue Pakete enthalten (z. B. extract-msg fuer Outlook-Mails).
Beim Start vergleicht die Oberflaeche requirements.txt mit dem Stand der letzten Pruefung und bietet an,
fehlende Pakete zu installieren.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

from app.settings import data_dir, is_frozen, program_dir

# pip-Name -> Modul zum Pruefen (pytest nur fuer Tests: nicht noetig)
MODULES = {"pymupdf": "pymupdf", "pytesseract": "pytesseract", "pillow": "PIL", "rapidfuzz": "rapidfuzz",
           "pyside6": "PySide6", "ollama": "ollama", "extract-msg": "extract_msg", "xlrd": "xlrd",
           "pillow-heif": "pillow_heif", "pywin32": "win32com"}
OPTIONAL = {"pytest"}


def requirements_file() -> Path:
    return program_dir() / "requirements.txt"


def requirements() -> list[str]:
    """pip-Namen aus requirements.txt, die auf diesem System gelten (Bedingung sys_platform)."""
    try:
        lines = requirements_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        req, _, marker = line.partition(";")
        m = re.search(r"sys_platform\s*==\s*['\"](\w+)['\"]", marker)
        if m and m.group(1) != sys.platform:
            continue
        name = re.split(r"[<>=!~\[ ]", req.strip(), maxsplit=1)[0].strip()
        if name:
            out.append(name)
    return out


def _importable(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def missing() -> list[str]:
    """Fehlende Pakete (pip-Namen)."""
    if is_frozen():
        return []
    out = []
    for name in requirements():
        if name.lower() in OPTIONAL:
            continue
        mod = MODULES.get(name.lower(), name.replace("-", "_"))
        if not _importable(mod):
            out.append(name)
    return out


def _stamp_path() -> Path:
    return data_dir() / "pakete_geprueft.txt"


def requirements_hash() -> str:
    try:
        return hashlib.sha1(requirements_file().read_bytes()).hexdigest()
    except OSError:
        return ""


def needs_check() -> bool:
    """requirements.txt seit der letzten Pruefung geaendert?"""
    if is_frozen():
        return False
    try:
        return _stamp_path().read_text(encoding="utf-8").strip() != requirements_hash()
    except OSError:
        return True


def mark_checked() -> None:
    try:
        _stamp_path().write_text(requirements_hash(), encoding="utf-8")
    except OSError:
        pass


def install_command(names: list[str]) -> list[str]:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":                 # Oberflaeche ohne Konsole: python.exe fuer pip
        exe = exe.with_name("python.exe")
    return [str(exe), "-m", "pip", "install", "--disable-pip-version-check", *names]


def install(names: list[str]) -> tuple[bool, str]:
    """Pakete installieren (blockiert). (erfolgreich, Ausgabe)."""
    try:
        res = subprocess.run(install_command(names), capture_output=True, text=True, timeout=900,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    importlib.invalidate_caches()
    return res.returncode == 0, (res.stdout + res.stderr)[-3000:]


def package_from_message(message: str) -> str | None:
    """'... brauchen das Paket extract-msg (pip install extract-msg)' -> 'extract-msg'."""
    m = re.search(r"pip install ([\w.\-]+)", message or "")
    return m.group(1) if m else None
