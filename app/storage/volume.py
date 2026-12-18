"""Dateisystem eines Ziels (USB-Stick, Netzlaufwerk ...): FAT32 kann keine Dateien ueber 4 GB speichern."""
from __future__ import annotations

import os
from pathlib import Path

FAT32_MAX = 4 * 1024 ** 3 - 1


def filesystem(path: str | Path) -> str | None:
    """'NTFS', 'exFAT', 'FAT32' ... (Windows); None, wenn unbekannt."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(260)
        if not k32.GetVolumePathNameW(str(Path(path)), buf, 260):
            return None
        name = ctypes.create_unicode_buffer(64)
        ok = k32.GetVolumeInformationW(buf.value, None, 0, None, None, None, name, 64)
        return name.value if ok else None
    except Exception:
        return None


def too_big_for(path: str | Path, size: int, fs: str | None = None) -> str:
    """Warnung, wenn eine Datei dieser Groesse auf das Ziel nicht passt (FAT32), sonst ''."""
    fs = fs if fs is not None else filesystem(path)
    if fs and fs.upper().startswith("FAT") and size > FAT32_MAX:
        return (f"Das Ziel {path} ist mit {fs} formatiert und kann keine Dateien über 4 GB speichern – das Paket "
                f"wird etwa {size / 1e9:.1f} GB gross. Ein anderes Ziel wählen, den Datenträger als exFAT oder NTFS "
                "formatieren oder die KI-Modelle auf dem neuen Rechner aus dem Internet laden.")
    return ""
