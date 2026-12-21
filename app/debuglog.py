"""Debug-Protokoll: zeichnet (fast) alles mit Zeit und Dauer auf - fuer die Fehlersuche.

Einschalten: Menue Hilfe > Debug-Protokoll (oder settings.json "debug_protokoll": true).
Datei: <Datenordner>\\debug.log (wird bei 5 MB gewechselt, 3 alte Dateien bleiben: debug.log.1 ...; einstellbar,
siehe app/logs.py).

Je Zeile: Zeit mit Millisekunden, Thread (HAUPT = Oberflaeche), Text. Mit timed() gemessene Schritte
stehen mit Dauer da; dauert ein Schritt im Hauptfenster laenger als SLOW_MAIN Sekunden, steht '!! LANGSAM'
davor - genau diese Stellen lassen das Fenster haengen.

    from app import debuglog
    debuglog.log("Eingang", pfad=str(d))
    with debuglog.timed("Eingang lesen", pfad=str(d)):
        ...
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

SLOW_MAIN = 0.5      # Sekunden: so lange darf das Hauptfenster nicht blockiert sein
SLOW_ANY = 5.0       # Sekunden: auch im Hintergrund auffaellig

_logger = logging.getLogger("rechnungs-sortierer.debug")
_logger.propagate = False
_enabled = False
_lock = threading.Lock()


def path() -> Path:
    from app.settings import data_dir
    return data_dir() / "debug.log"


def enabled() -> bool:
    return _enabled


def enable(on: bool) -> None:
    """Protokoll ein/aus (Datei-Handler anlegen bzw. schliessen)."""
    global _enabled
    with _lock:
        for h in list(_logger.handlers):
            _logger.removeHandler(h)
            h.close()
        _enabled = bool(on)
        if _enabled:
            try:
                from app import logs
                mb, keep, _, _ = logs.limits()
            except Exception:
                mb, keep = 5, 3
            h = RotatingFileHandler(path(), maxBytes=mb * 1024 * 1024, backupCount=keep, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            _logger.addHandler(h)
            _logger.setLevel(logging.DEBUG)
    if on:
        try:
            from app import __version__
        except Exception:
            __version__ = "?"
        log(f"===== Debug-Protokoll eingeschaltet, Version {__version__} =====")


def init_from_settings() -> None:
    try:
        from app.settings import Settings
        enable(bool(getattr(Settings.load(), "debug_protokoll", False)))
    except Exception:
        pass


def _thread() -> str:
    t = threading.current_thread()
    return "HAUPT" if t is threading.main_thread() else (t.name or "thread")[:16]


def log(text: str, **ctx) -> None:
    if not _enabled:
        return
    stamp = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
    extra = "".join(f" {k}={v}" for k, v in ctx.items())
    try:
        _logger.debug(f"{stamp} [{_thread():<16}] {text}{extra}")
    except Exception:
        pass


@contextmanager
def timed(label: str, **ctx):
    """Schritt mit Dauer aufzeichnen (nur wenn eingeschaltet; kostet sonst nichts)."""
    if not _enabled:
        yield
        return
    t0 = time.perf_counter()
    log(f"▶ {label}", **ctx)
    err = ""
    try:
        yield
    except Exception as e:
        err = f" FEHLER {type(e).__name__}: {e}"
        raise
    finally:
        dt = time.perf_counter() - t0
        main = threading.current_thread() is threading.main_thread()
        slow = "!! LANGSAM " if (main and dt >= SLOW_MAIN) or dt >= SLOW_ANY else ""
        log(f"{slow}✔ {label} {dt:.3f} s{err}", **ctx)
