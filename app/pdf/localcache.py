"""Lokale Kopien von PDFs auf Netzlaufwerken.

Liegen die Scans auf einem Netzlaufwerk (z. B. N:\\ oder \\\\server\\freigabe), wird jede Datei einmal in
einen lokalen Zwischenspeicher kopiert (%APPDATA%\\rechnungs-sortierer\\cache). Lesen, Texterkennung,
Vorschau und Ablegen arbeiten mit der Kopie - das Netz wird nur einmal pro Datei gelesen. Das Original
bleibt die massgebliche Datei: Protokoll, Archivieren und Rueckgaengig beziehen sich darauf.
Kopien werden wiederverwendet, solange Groesse und Aenderungszeit gleich sind; alte werden geloescht.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

from app import debuglog

DRIVE_REMOTE = 4


def is_remote(path: str | Path) -> bool:
    """Netzlaufwerk? (Windows: UNC-Pfad oder verbundenes Laufwerk)."""
    s = str(path)
    if os.environ.get("RS_NETZ_TEST") and s.startswith(os.environ["RS_NETZ_TEST"]):
        return True                                       # fuer Tests
    if s.startswith("\\\\") or s.startswith("//"):
        return True
    if sys.platform != "win32" or len(s) < 2 or s[1] != ":":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(f"{s[0]}:\\") == DRIVE_REMOTE
    except Exception:
        return False


class LocalCopies:
    def __init__(self, cache_dir: Path | None = None, max_age_days: int = 7):
        from app.settings import data_dir
        self.dir = cache_dir or data_dir() / "cache"
        self.max_age = max_age_days * 86400
        self._map: dict[Path, Path] = {}
        self._remote: dict[str, bool] = {}

    def _is_remote(self, path: Path) -> bool:
        key = str(path)[:3] if not str(path).startswith(("\\\\", "//")) else "unc"
        if os.environ.get("RS_NETZ_TEST"):
            return is_remote(path)
        if key not in self._remote:
            self._remote[key] = is_remote(path)
        return self._remote[key]

    def get(self, path: Path) -> Path:
        """Lokale Kopie (bei Netzlaufwerk) oder das Original."""
        path = Path(path)
        hit = self._map.get(path)
        if hit is not None:
            return hit
        if not self._is_remote(path):
            self._map[path] = path
            return path
        with debuglog.timed("Datei vom Netzlaufwerk holen", datei=path.name):
            try:
                st = path.stat()
                key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:20]
                local = self.dir / f"{key}{path.suffix.lower()}"
                if not local.exists() or local.stat().st_size != st.st_size:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    tmp = local.with_suffix(".tmp")
                    shutil.copyfile(path, tmp)
                    after = path.stat()
                    if (tmp.stat().st_size != st.st_size or after.st_size != st.st_size
                            or after.st_mtime_ns != st.st_mtime_ns):
                        # waehrend des Kopierens veraendert: wird noch geschrieben (Scanner) - nicht merken
                        debuglog.log("Datei wird noch geschrieben", datei=path.name, vorher=st.st_size,
                                     nachher=after.st_size)
                        tmp.unlink(missing_ok=True)
                        return path
                    os.replace(tmp, local)
                self._map[path] = local
                return local
            except OSError:
                return path                               # Kopieren nicht moeglich: direkt vom Netz lesen

    def forget(self, path: Path) -> None:
        self._map.pop(Path(path), None)

    def cleanup(self) -> None:
        """Kopien loeschen, die laenger nicht benutzt wurden."""
        if not self.dir.is_dir():
            return
        now = time.time()
        for f in self.dir.iterdir():
            try:
                if now - f.stat().st_atime > self.max_age and now - f.stat().st_mtime > self.max_age:
                    f.unlink()
            except OSError:
                pass
