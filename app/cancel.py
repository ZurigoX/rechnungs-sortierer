"""Abbrechen laufender Arbeit (Esc, 'Abbrechen', Profilwechsel, App schliessen).

Ein CancelToken gehoert zu einem Arbeitsgang (z. B. einem Erkennen-Lauf). Wer laenger wartet, meldet sich an:
KI-Anfragen ihre Verbindung zu Ollama, die Texterkennung ihre tesseract.exe-Prozesse. cancel() trennt bzw. beendet
alles sofort - nicht erst nach der aktuellen Seite oder Anfrage. Wer danach weiterarbeiten wollte, bekommt
Cancelled; das ist kein Fehler (keine Fehlermeldung je Datei, kein Zeitlimit, die KI bleibt an).

Der Token des laufenden Threads steht in current() (gesetzt mit active(token)); Hilfs-Threads (z. B. die
gleichzeitig erkannten Scan-Seiten) bekommen ihn ausdruecklich mit.
"""
from __future__ import annotations

import contextlib
import threading


class Cancelled(Exception):
    """Arbeit abgebrochen - kein Fehler."""


class CancelToken:
    def __init__(self):
        self.cancelled = False
        self._socks: set = set()
        self._procs: set = set()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        import socket
        with self._lock:
            self.cancelled = True
            socks, procs = list(self._socks), list(self._procs)
        for sk in socks:                     # KI: Verbindung trennen - Ollama hoert dann auf zu rechnen
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for p in procs:                      # Texterkennung: tesseract.exe beenden
            try:
                p.kill()
            except OSError:
                pass

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled()

    # angemeldete Verbindungen / Prozesse
    def add_socket(self, sk) -> None:
        with self._lock:
            self._socks.add(sk)
        if self.cancelled:
            self.cancel()

    def discard_socket(self, sk) -> None:
        with self._lock:
            self._socks.discard(sk)

    def add_process(self, p) -> None:
        with self._lock:
            self._procs.add(p)
        if self.cancelled:                   # gerade abgebrochen: gar nicht erst rechnen lassen
            self.cancel()

    def discard_process(self, p) -> None:
        with self._lock:
            self._procs.discard(p)


_TLS = threading.local()


def current() -> CancelToken | None:
    """Token des laufenden Threads (None = nicht abbrechbar)."""
    return getattr(_TLS, "token", None)


@contextlib.contextmanager
def active(token: CancelToken | None):
    """Arbeit dieses Threads ueber token abbrechbar machen."""
    old = getattr(_TLS, "token", None)
    _TLS.token = token
    try:
        yield token
    finally:
        _TLS.token = old
