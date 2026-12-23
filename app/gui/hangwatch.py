"""Haenger aufzeichnen: reagiert die Oberflaeche laenger als LIMIT Sekunden nicht, wird festgehalten, wo das
Programm gerade steht (alle Threads), in <Datenordner>\\haenger.log.

Ein Waechter-Thread prueft einen 'Herzschlag', den ein Zeitgeber der Oberflaeche jede halbe Sekunde setzt.
Laeuft schon der Start (vor dem ersten Fenster) zu lange, wird das ebenso erfasst. Danach meldet die App im
Logfenster, wie lange sie hing und wo die Aufzeichnung liegt.

Ab 1.2.5 steht zu jedem Haenger auch die Lage des PCs dabei: Rechenlast des ganzen PCs und dieser App, ob der
Haupt-Thread selbst rechnet oder wartet, freier Arbeitsspeicher, weitere laufende Instanzen der App und die
Prozesse mit der meisten Rechenzeit. So laesst sich unterscheiden, ob der PC von aussen ausgelastet war oder die
App selbst haengt.
"""
from __future__ import annotations

import faulthandler
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

LIMIT = 15.0
REPEAT = 15.0          # laenger haengend: alle 15 s erneut aufzeichnen
MAX_DUMPS = 8          # je Haenger hoechstens so viele Aufzeichnungen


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
        self.samples: deque = deque(maxlen=12)   # (Zeit, PC leer, PC gesamt, App, Haupt-Thread) - Last der letzten s
        self._main_id = threading.main_thread().native_id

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
            try:
                self.samples.append(sample(self._main_id))
            except Exception:
                pass
            stale = time.monotonic() - self.beat
            if stale < self.limit:
                continue
            if self.hang_started is None:                # neuer Haenger
                self.hang_started = self.beat
                self._next_dump, self._dumps = 0.0, 0
            # bei langen Haengern alle REPEAT s erneut aufzeichnen (zeigt den Verlauf), hoechstens MAX_DUMPS
            if stale >= self._next_dump and self._dumps < MAX_DUMPS:
                self._dump(stale, self._dumps + 1)
                self._dumps += 1
                self._next_dump = stale + REPEAT

    def _dump(self, stale: float, n: int = 1) -> None:
        try:
            from app import logs
            p = log_path()
            with logs.open_append(p) as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}: Oberflaeche reagiert seit {stale:.0f} s "
                        f"nicht" + (f" (Aufzeichnung {n})" if n > 1 else "") + " =====\n")
                try:
                    from app import __version__
                    f.write(f"Version {__version__}\n")
                except Exception:
                    pass
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
                f.write(situation(list(self.samples), first=n == 1))
        except Exception:
            pass


# ------------------------------------------------------------ Lage des PCs (nur Windows; sonst leer)
def _ft(ft) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def sample(main_id: int | None) -> tuple:
    """Momentaufnahme: (Zeit, PC leer, PC gesamt, CPU-Zeit der App, CPU-Zeit des Haupt-Threads) in Sekunden."""
    t = time.monotonic()
    app_cpu = time.process_time()
    idle = total = main = None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        i, kk, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if k32.GetSystemTimes(ctypes.byref(i), ctypes.byref(kk), ctypes.byref(u)):
            idle, total = _ft(i) / 1e7, (_ft(kk) + _ft(u)) / 1e7          # Kernel-Zeit enthaelt die Leerlaufzeit
        if main_id:
            h = k32.OpenThread(0x0800, False, main_id)                     # THREAD_QUERY_LIMITED_INFORMATION
            if h:
                try:
                    c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
                    if k32.GetThreadTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                        main = (_ft(kt) + _ft(ut)) / 1e7
                finally:
                    k32.CloseHandle(h)
    return t, idle, total, app_cpu, main


def _memory() -> str:
    if sys.platform != "win32":
        return ""
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return ""
    return f"Arbeitsspeicher: {m.ullAvailPhys / 2**30:.1f} GB frei von {m.ullTotalPhys / 2**30:.1f} GB"


def load_text(samples: list) -> str:
    """Rechenlast ueber die letzten Sekunden aus den Momentaufnahmen."""
    if len(samples) < 2:
        return ""
    a, b = samples[max(0, len(samples) - 6)], samples[-1]
    dt = b[0] - a[0]
    if dt <= 0:
        return ""
    cpus = os.cpu_count() or 1
    parts = []
    if a[1] is not None and b[1] is not None and b[2] > a[2]:
        parts.append(f"PC gesamt {100 * (1 - (b[1] - a[1]) / (b[2] - a[2])):.0f} %")
    parts.append(f"diese App {100 * (b[3] - a[3]) / dt / cpus:.0f} %")
    if a[4] is not None and b[4] is not None:
        m = 100 * (b[4] - a[4]) / dt
        parts.append(f"Haupt-Thread {m:.0f} % eines Kerns ("
                     + ("rechnet selbst" if m >= 50 else "wartet - z. B. auf Datei, Netz, anderes Programm") + ")")
    return f"Last (letzte {dt:.0f} s, {cpus} Threads): " + ", ".join(parts)


def _run_quiet(cmd: list[str], timeout: float = 8) -> str:
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0                # ohne Konsolenfenster
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                              errors="replace").stdout
    except Exception:
        return ""


def other_instances() -> str:
    """Weitere laufende Instanzen der App (nur die gebaute App; beim Entwickeln laeuft python.exe)."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return ""
    exe = Path(sys.executable).name
    out = _run_quiet(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"])
    pids = []
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) > 1 and cols[1].isdigit() and int(cols[1]) != os.getpid():
            pids.append(cols[1])
    return f"Weitere Instanzen der App: {len(pids)}" + (f" (PID {', '.join(pids)})" if pids else "")


def _process_times() -> dict:
    """{PID: (Name, CPU-Sekunden)} aller Prozesse (die man lesen darf)."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)                          # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return {}
    out = {}
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(e))
        while ok:
            pid = e.th32ProcessID
            h = k32.OpenProcess(0x1000, False, pid) if pid else None      # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                try:
                    c, x, kt, ut = (wintypes.FILETIME() for _ in range(4))
                    if k32.GetProcessTimes(wintypes.HANDLE(h), ctypes.byref(c), ctypes.byref(x), ctypes.byref(kt),
                                           ctypes.byref(ut)):
                        out[pid] = (e.szExeFile, (_ft(kt) + _ft(ut)) / 1e7)
                finally:
                    k32.CloseHandle(wintypes.HANDLE(h))
            ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(wintypes.HANDLE(snap))
    return out


def top_processes(n: int = 6, window: float = 1.0) -> str:
    """Prozesse mit der meisten Rechenzeit gerade jetzt (zwei Messungen im Abstand von window Sekunden)."""
    if sys.platform != "win32":
        return ""
    a = _process_times()
    time.sleep(window)
    b = _process_times()
    use = sorted(((cpu - a[pid][1], name, pid) for pid, (name, cpu) in b.items() if pid in a), reverse=True)
    items = [f"{name} (PID {pid}) {100 * d / window:.0f} %" for d, name, pid in use[:n] if d > 0.005]
    return ("Meiste Rechenzeit (% eines Kerns): " + ", ".join(items)) if items else ""


def situation(samples: list, first: bool = True) -> str:
    """Lage des PCs fuer haenger.log. first: bei der ersten Aufzeichnung eines Haengers auch Instanzen und
    Prozesse (dauert 1-2 s; der Waechter-Thread darf das)."""
    lines = []
    for fn in (lambda: load_text(samples), _memory) + ((other_instances, top_processes) if first else ()):
        try:
            t = fn()
        except Exception:
            t = ""
        if t:
            lines.append(t)
    return ("--- Lage des PCs ---\n" + "\n".join(lines) + "\n") if lines else ""
