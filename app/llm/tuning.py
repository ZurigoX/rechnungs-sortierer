"""KI auf Rechnern ohne Grafikkarte: angepasste Werte fuer Zeitlimit, Kontext, Seitenbild und Ladezeit.

Ollama rechnet ohne Grafikkarte (oder mit Onboard-Grafik) auf dem Prozessor. Das geht, ist aber 5-10x langsamer
und das erste Laden eines Modells dauert lange. Gemessen mit qwen3.5:4b auf einem schnellen Notebook-Prozessor
(24 Kerne): Text 11 s, Text+Bild 12 s, erste Anfrage mit Bild 47 s - ein Buero-PC mit 4-6 Kernen braucht ein
Mehrfaches. Darum im CPU-Betrieb:
- Zeitlimit mindestens CPU_TIMEOUT (die 120 s reichen fuer die erste Anfrage oft nicht),
- Kontextlaenge hoechstens CPU_CONTEXT (spart Arbeitsspeicher; Rechnungen brauchen selten mehr),
- kleineres Seitenbild (CPU_IMAGE_PX statt 1400 Pixel: weniger Bild-Tokens),
- Modell CPU_KEEP_ALIVE im Speicher halten (Ollama entlaedt sonst nach 5 Minuten; Neuladen kostet 15-60 s),
- Seitenbild beim Erkennen nur bei Dokumenten ohne brauchbaren Text (Scan, Foto) - siehe cli._apply_ki.

Ob CPU-Betrieb gilt: Einstellung ki_rechner ('cpu' / 'gpu' / 'auto'). Bei 'auto' zaehlt zuerst, was Ollama nach
der ersten Antwort meldet (/api/ps: Anteil im Grafikspeicher), vorher die Hardware (app.hwinfo: eigene
Grafikkarte mit Grafikspeicher).
"""
from __future__ import annotations

import threading

CPU_TIMEOUT = 600          # Sekunden pro Anfrage (mindestens)
CPU_CONTEXT = 8192         # num_ctx (hoechstens)
GPU_IMAGE_PX = 1400        # laengste Seite des Seitenbilds
CPU_IMAGE_PX = 896
CPU_KEEP_ALIVE = "30m"
TIMEOUTS_OFF = 2           # so viele Zeitlimits hintereinander -> KI fuer den Lauf abschalten

MODES = ("auto", "cpu", "gpu")

_lock = threading.Lock()
_hw_gpu: bool | None = None      # Hardware: eigene Grafikkarte vorhanden? (einmal je Programmstart ermittelt)
_seen_cpu: bool | None = None    # laut Ollama nach einer Antwort: True = Modell lief nur auf dem Prozessor


def hardware_gpu() -> bool:
    """Hat der Rechner eine eigene Grafikkarte (mit eigenem Grafikspeicher)? Ergebnis wird gemerkt."""
    global _hw_gpu
    with _lock:
        if _hw_gpu is None:
            try:
                from app import hwinfo
                _hw_gpu = hwinfo.has_dedicated_gpu(hwinfo.gpus())
            except Exception:
                _hw_gpu = True           # unbekannt: wie bisher (keine Anpassung)
        return _hw_gpu


def detect_in_background() -> None:
    """Hardware schon beim Start ermitteln (nvidia-smi, Registry) - ohne das Fenster aufzuhalten."""
    if _hw_gpu is None:
        threading.Thread(target=hardware_gpu, daemon=True, name="ki-hardware").start()


def note_share(share: float | None) -> None:
    """Anteil des Modells im Grafikspeicher (aus /api/ps) merken: 0 = nur Prozessor."""
    global _seen_cpu
    if share is None:
        return
    if share <= 0.01:
        _seen_cpu = True
    elif share >= 0.5:
        _seen_cpu = False


def seen_by_ollama() -> bool | None:
    return _seen_cpu


def reset() -> None:
    """Gemerkte Erkennung vergessen (z. B. nach Aendern der Einstellung, in Tests)."""
    global _hw_gpu, _seen_cpu
    _hw_gpu = _seen_cpu = None


def mode(settings) -> str:
    m = str(getattr(settings, "ki_rechner", "auto") or "auto").casefold()
    return m if m in MODES else "auto"


def cpu_only(settings, detect: bool = True) -> bool:
    """Laeuft die KI (vermutlich) nur auf dem Prozessor? detect=False: Hardware nicht jetzt ermitteln (Menue im
    Fenster-Thread) - solange unbekannt, gilt 'Grafikkarte'."""
    m = mode(settings)
    if m != "auto":
        return m == "cpu"
    if _seen_cpu is not None:
        return _seen_cpu
    if not detect and _hw_gpu is None:
        return False
    return not hardware_gpu()


def timeout(settings) -> int:
    t = int(getattr(settings, "ollama_timeout", 120) or 120)
    return max(t, CPU_TIMEOUT) if cpu_only(settings) else t


def context(settings) -> int:
    n = int(getattr(settings, "ollama_kontext", 16384) or 16384)
    return min(n, CPU_CONTEXT) if cpu_only(settings) else n


def image_px(settings) -> int:
    return CPU_IMAGE_PX if cpu_only(settings) else GPU_IMAGE_PX


def keep_alive(settings) -> str | None:
    """Wie lange Ollama das Modell nach einer Anfrage im Speicher haelt (None = Ollama-Standard, 5 Minuten)."""
    return CPU_KEEP_ALIVE if cpu_only(settings) else None


def describe(settings) -> str:
    """Kurzer Text fuer Menue und Meldungen."""
    m = mode(settings)
    if m == "cpu":
        how = "nur Prozessor (eingestellt)"
    elif m == "gpu":
        how = "Grafikkarte (eingestellt)"
    elif _seen_cpu is not None:
        how = "nur Prozessor (laut Ollama)" if _seen_cpu else "Grafikkarte (laut Ollama)"
    else:
        how = "Grafikkarte erkannt" if hardware_gpu() else "keine Grafikkarte erkannt – Prozessor"
    if cpu_only(settings):
        how += (f": Zeitlimit mind. {CPU_TIMEOUT} s, Kontext höchstens {CPU_CONTEXT}, kleineres Seitenbild, "
                "Seitenbild beim Erkennen nur bei Scans")
    return how
