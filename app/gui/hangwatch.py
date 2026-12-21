"""Haenger aufzeichnen: reagiert die Oberflaeche laenger als LIMIT Sekunden nicht, wird festgehalten, wo das
Programm gerade steht (alle Threads), in <Datenordner>\\haenger.log.

Ein Waechter-Thread prueft einen 'Herzschlag', den ein Zeitgeber der Oberflaeche jede halbe Sekunde setzt.
Laeuft schon der Start (vor dem ersten Fenster) zu lange, wird das ebenso erfasst. Danach meldet die App im
Logfenster, wie lange sie hing und wo die Aufzeichnung liegt.
"""
from __future__ import annotations

import faulthandler
import threading
import time
from pathlib import Path

LIMIT = 15.0


def log_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "haenger.log"


class HangWatch:
    def __init__(self, limit: float = LIMIT, check_every: float = 1.0):
        self.limit, self.check_every = limit, check_every
        self.beat = time.monotonic()
        self.hang_started: float | None = None
        self.recorded: list[float] = []          # Dauer der erkannten Haenger (fuer die Meldung danach)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="haenger-waechter")
        self.timer = None

    def start(self) -> "HangWatch":
        self._thread.start()
        return self

    def attach_timer(self, parent=None) -> None:
        """Herzschlag aus der Oberflaeche (QTimer im Haupt-Thread)."""
        from PySide6.QtCore import QTimer
        self.timer = QTimer(parent)
        self.timer.timeout.connect(self.heartbeat)
        self.timer.start(500)

    def heartbeat(self) -> None:
        now = time.monotonic()
        if self.hang_started is not None:
            self.recorded.append(now - self.hang_started)
            self.hang_started = None
        self.beat = now

    def take_report(self) -> str:
        """Meldung fuer das Logfenster nach einem Haenger ('' = keiner)."""
        if not self.recorded:
            return ""
        secs, self.recorded = max(self.recorded), []
        return f"⚠ Die App reagierte {secs:.0f} s nicht – aufgezeichnet in {log_path()}"

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.check_every):
            stale = time.monotonic() - self.beat
            if stale >= self.limit and self.hang_started is None:
                self.hang_started = self.beat
                self._dump(stale)

    def _dump(self, stale: float) -> None:
        try:
            from app import logs
            p = log_path()
            with logs.open_append(p) as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}: Oberflaeche reagiert seit {stale:.0f} s "
                        f"nicht =====\n")
                try:
                    from app import __version__
                    f.write(f"Version {__version__}\n")
                except Exception:
                    pass
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
        except Exception:
            pass
