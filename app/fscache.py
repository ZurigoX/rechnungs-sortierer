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
LIST_TTL = 300.0          # aus einer Ordnerliste (os.scandir) - die naechste Liste erneuert die Angaben ohnehin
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
    if hit is not None and now < hit[0]:
        if isinstance(hit[1], OSError):
            raise hit[1]
        return hit[1]
    try:
        st = os.stat(str(path))
    except OSError as e:
        with _lock:
            _cache[key] = (now + TTL, e)
        raise
    with _lock:
        _cache[key] = (now + TTL, st)
    return st


def put(path, st, ttl: float = LIST_TTL) -> None:
    """Angaben aus einer Ordnerliste merken (os.DirEntry.stat(): unter Windows ohne eigenen Serverzugriff)."""
    with _lock:
        _cache[norm(path)] = (time.monotonic() + ttl, st)


def forget(path=None) -> None:
    """Angaben vergessen (eine Datei oder alle), z. B. nachdem die App selbst geschrieben hat."""
    with _lock:
        if path is None:
            _cache.clear()
        else:
            _cache.pop(norm(path), None)
