"""Kurzzeit-Zwischenspeicher fuer Dateiangaben (Groesse, Aenderungszeit).

Auf einem Netzlaufwerk kostet jede Abfrage beim Server Zeit (oft Sekunden). Dieselbe Datei wird beim
Erkennen und Anzeigen aber dutzendfach abgefragt (Zwischenspeicher-Schluessel fuer Seiten, Vorschau, Woerter).
Hier werden die Angaben TTL Sekunden lang gemerkt. Pfade werden ohne Serverzugriff vereinheitlicht
(os.path.abspath statt Path.resolve, das unter Windows den Server nach dem 'echten' Pfad fragt).
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

TTL = 10.0
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def norm(path) -> str:
    """Vereinheitlichter Pfad (gross/klein unter Windows egal) - ohne Zugriff auf das Laufwerk."""
    return os.path.normcase(os.path.abspath(str(path)))


def stat(path):
    """os.stat_result (zwischengespeichert); OSError wie os.stat, wenn die Datei fehlt."""
    key = norm(path)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
    if hit is not None and now - hit[0] < TTL:
        if isinstance(hit[1], OSError):
            raise hit[1]
        return hit[1]
    try:
        st = os.stat(str(path))
    except OSError as e:
        with _lock:
            _cache[key] = (now, e)
        raise
    with _lock:
        _cache[key] = (now, st)
    return st


def forget(path=None) -> None:
    """Angaben vergessen (eine Datei oder alle), z. B. nachdem die App selbst geschrieben hat."""
    with _lock:
        if path is None:
            _cache.clear()
        else:
            _cache.pop(norm(path), None)
