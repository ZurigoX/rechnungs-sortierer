"""Dateien sicher ersetzen - auch unter Windows.

Unter Windows scheitert os.replace mit 'Zugriff verweigert' (WinError 5/32), solange ein anderer Thread, ein
Virenscanner oder die Indexsuche die Zieldatei gerade liest. Dann kurz warten und nochmals versuchen; klappt es
gar nicht, den Inhalt direkt in die Zieldatei schreiben (nicht atomar, aber nichts geht verloren).
"""
from __future__ import annotations

import os
import time
from pathlib import Path


def replace(tmp: str | Path, target: str | Path, tries: int = 40, wait: float = 0.05) -> None:
    tmp, target = Path(tmp), Path(target)
    for k in range(tries):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if k == tries - 1:
                break
            time.sleep(wait * (1 + k // 10))
    try:                                            # letzter Ausweg: direkt hineinschreiben
        target.write_bytes(tmp.read_bytes())
    finally:
        tmp.unlink(missing_ok=True)


def write_text(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    """Text ueber eine Zwischendatei schreiben und dann ersetzen (siehe replace)."""
    path = Path(path)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding=encoding)
    replace(tmp, path)
