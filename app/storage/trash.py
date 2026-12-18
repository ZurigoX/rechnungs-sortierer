"""Dateien 'loeschen' - immer wiederherstellbar.

Lokales Laufwerk unter Windows: in den Papierkorb (wie Entf im Explorer).
Netzlaufwerk (kein Papierkorb - Windows wuerde endgueltig loeschen) und andere Systeme: in einen Ordner
'_Geloescht\\jjjj.mm.tt' (Ordner mit '_' am Anfang werden beim Einlesen und als Lieferant uebersprungen).
"""
from __future__ import annotations

import datetime
import os
import shutil
import sys
from pathlib import Path

FOLDER = "_Geloescht"


def _recycle(path: Path) -> bool:
    """Windows: in den Papierkorb (SHFileOperation mit Rueckgaengig). False, wenn nicht moeglich."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
        op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(str(path)) + "\0", None,
                             FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return res == 0 and not op.fAnyOperationsAborted and not path.exists()
    except Exception:
        return False


def _free(target: Path) -> Path:
    if not target.exists():
        return target
    for n in range(2, 1000):
        cand = target.with_name(f"{target.stem}_{n}{target.suffix}")
        if not cand.exists():
            return cand
    raise OSError(f"kein freier Name fuer {target}")


def remove(path: str | Path, fallback_root: str | Path, remote: bool = False) -> tuple[str, Path | None]:
    """Datei entfernen. Liefert ('papierkorb', None) oder ('verschoben', neuer Pfad).

    fallback_root: darunter entsteht '_Geloescht\\jjjj.mm.tt' (z. B. Eingang oder Ablage-Wurzel)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if not remote and _recycle(path):
        return "papierkorb", None
    folder = Path(fallback_root) / FOLDER / datetime.date.today().strftime("%Y.%m.%d")
    folder.mkdir(parents=True, exist_ok=True)
    target = _free(folder / path.name)
    shutil.move(str(path), str(target))
    return "verschoben", target


def restore(original: str | Path, moved: str | Path) -> bool:
    """Aus '_Geloescht' zurueck an den alten Ort (Rueckgaengig). False, wenn nicht moeglich."""
    original, moved = Path(original), Path(moved)
    if original.exists() or not moved.exists():
        return False
    original.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(moved), str(original))
    return True
