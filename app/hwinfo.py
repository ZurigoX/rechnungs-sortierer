"""PC-Ausstattung fuer lokale KI (KI > PC-Ausstattung fuer KI...).

Sammelt, was fuer den Betrieb eines KI-Modells mit Ollama zaehlt (Betriebssystem, Prozessor, Arbeitsspeicher,
Grafikkarte mit Grafikspeicher, freier Platz fuer Modelle, Ollama und installierte Modelle) und baut daraus
einen Text fuer Google (KI-Modus), der 8 passende Modelle vorschlagen laesst: 2 schnelle, 2 schnelle und gute,
2 langsamere und bessere, 2 nur auf Qualitaet.

Nur lesen, nichts installieren; ohne psutil/WMI (Registry bzw. /proc, nvidia-smi wenn vorhanden).
"""
from __future__ import annotations

import os
import platform
import shutil
import re
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

GPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
IGNORE_GPU = ("microsoft basic", "remote display", "virtual", "parsec", "citrix", "dameware", "meta virtual")


@dataclass
class Gpu:
    name: str
    vram_gb: float | None = None          # eigener Grafikspeicher (None = unbekannt)
    shared: bool = False                  # Onboard-Grafik: teilt den Arbeitsspeicher


@dataclass
class HwInfo:
    os: str = ""
    cpu: str = ""
    cores: int | None = None
    threads: int | None = None
    ram_gb: float | None = None
    ram_free_gb: float | None = None
    gpus: list[Gpu] = field(default_factory=list)
    disk_free_gb: float | None = None
    disk_where: str = ""
    ollama: str = ""                      # Version oder Hinweis
    models: list[str] = field(default_factory=list)
    text_model: str = ""
    vision_model: str = ""
    notes: list[str] = field(default_factory=list)


def _run(cmd: list[str], timeout: int = 10) -> str:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def _gb(n_bytes) -> float:
    return round(float(n_bytes) / 1024 ** 3, 1)


# ---------------------------------------------------------------- Teile
def os_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
                name = winreg.QueryValueEx(k, "ProductName")[0]
                build = int(winreg.QueryValueEx(k, "CurrentBuildNumber")[0])
                disp = ""
                try:
                    disp = winreg.QueryValueEx(k, "DisplayVersion")[0]
                except OSError:
                    pass
            if build >= 22000:
                name = name.replace("Windows 10", "Windows 11")   # Registry meldet auch bei 11 'Windows 10'
            return f"{name} {disp} (Build {build}, {platform.machine()})".replace("  ", " ")
        except (OSError, ValueError, ImportError):
            pass
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return " ".join(str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).split())
        except (OSError, ImportError):
            pass
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return " ".join(line.split(":", 1)[1].split())
    except OSError:
        pass
    return platform.processor() or "unbekannt"


def physical_cores() -> int | None:
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum"])
        try:
            return int(out.strip()) or None
        except ValueError:
            return None
    try:
        seen = set()
        phys = core = None
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines() + [""]:
            if line.startswith("physical id"):
                phys = line.split(":")[1].strip()
            elif line.startswith("core id"):
                core = line.split(":")[1].strip()
            elif not line.strip() and core is not None:
                seen.add((phys, core))
                phys = core = None
        return len(seen) or None
    except OSError:
        return None


def memory() -> tuple[float | None, float | None]:
    """(gesamt, frei) in GB."""
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMSTAT()
            st.dwLength = ctypes.sizeof(MEMSTAT)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return _gb(st.ullTotalPhys), _gb(st.ullAvailPhys)
        except Exception:
            pass
        return None, None
    try:
        vals = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            vals[k] = int(v.split()[0]) * 1024
        return _gb(vals["MemTotal"]), _gb(vals.get("MemAvailable", vals.get("MemFree", 0)))
    except (OSError, KeyError, ValueError, IndexError):
        return None, None


def nvidia_gpus() -> list[Gpu]:
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        cand = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
        exe = str(cand) if cand.exists() else None
    if not exe:
        return []
    out = _run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    gpus = []
    for line in out.splitlines():
        name, _, mib = line.rpartition(",")
        try:
            gpus.append(Gpu(name.strip(), round(float(mib) / 1024, 1)))
        except ValueError:
            continue
    return gpus


def windows_gpus() -> list[Gpu]:
    """Grafikkarten aus der Registry (HardwareInformation.qwMemorySize ist auch ueber 4 GB richtig)."""
    try:
        import winreg
    except ImportError:
        return []
    gpus = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, GPU_CLASS) as cls:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(cls, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        name = str(winreg.QueryValueEx(k, "DriverDesc")[0])
                        vram = None
                        for val in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                            try:
                                raw = winreg.QueryValueEx(k, val)[0]
                                if isinstance(raw, bytes):
                                    raw = int.from_bytes(raw[:8], "little")
                                vram = _gb(int(raw)) or None
                                break
                            except (OSError, ValueError, TypeError):
                                continue
                except OSError:
                    continue
                if any(x in name.lower() for x in IGNORE_GPU):
                    continue
                gpus.append(Gpu(name, vram, shared=_is_onboard(name)))
    except OSError:
        return []
    seen, out = set(), []
    for g in gpus:
        if g.name not in seen:
            seen.add(g.name)
            out.append(g)
    return out


# AMD mit eigenem Grafikspeicher: RX/Pro/VII, mobile Karten ohne Endung M (Radeon 520-640, z. B. «Radeon 530
# Series» im Laptop mit 2 GB), R5/R7/R9 mit Modellnummer (R7 M265, R9 380), HD 1234. Onboard (APU) sind dagegen
# «Radeon Graphics», «Radeon Vega 8 Graphics», «Radeon 780M», «Radeon R7 Graphics».
_AMD_DEDICATED = re.compile(r"\b(?:rx|pro|vii)\b|radeon(?:\(tm\))?\s+(?:[5-6]\d0x?\b(?!m)|r[5-9]\s+m?\d{3}|hd\s*\d{4})")


def _is_onboard(name: str) -> bool:
    n = name.lower()
    if "intel" in n:
        # Arc A/B mit Nummer: eigene Karte («Arc(TM) A770»); «Arc(TM) Graphics» (Core Ultra) ist onboard
        return not re.search(r"\barc\b.*\b[ab]\d{3}", n)
    if "radeon" in n:
        return not _AMD_DEDICATED.search(n)
    return "graphics" == n.strip()


def linux_gpus() -> list[Gpu]:
    out = _run(["lspci"])
    return [Gpu(line.split(":", 2)[-1].strip(), None, shared=_is_onboard(line))
            for line in out.splitlines() if " VGA " in line or "3D controller" in line]


def gpus() -> list[Gpu]:
    nv = nvidia_gpus()
    others = windows_gpus() if sys.platform == "win32" else linux_gpus()
    if nv:                                       # NVIDIA: genaue Werte von nvidia-smi, die uebrigen aus der Registry
        return nv + [g for g in others if "nvidia" not in g.name.lower()]
    return others


def has_dedicated_gpu(found: list[Gpu]) -> bool:
    """Eigene Grafikkarte, die Ollama nutzen kann: NVIDIA/AMD mit eigenem Grafikspeicher (ab 2 GB).
    Onboard-Grafik (teilt den Arbeitsspeicher) zaehlt nicht - Ollama rechnet dann auf dem Prozessor."""
    return any(not g.shared and (g.vram_gb or 0) >= 2 for g in found)


def models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def disk_free(path: Path) -> tuple[float | None, str]:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return _gb(shutil.disk_usage(p).free), str(path)
    except OSError:
        return None, str(path)


def ollama_version(settings) -> str:
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(settings.ollama_url.rstrip("/") + "/api/version", timeout=3) as r:
            return "Ollama " + str(json.loads(r.read().decode("utf-8")).get("version", "?"))
    except Exception:
        try:                          # auch unter %LOCALAPPDATA%\Programs\Ollama (direkt nach der Installation
            from app.llm.modelpack import find_ollama     # steht es oft noch nicht im PATH dieses Prozesses)
            found = find_ollama()
        except Exception:
            found = shutil.which("ollama")
        return "Ollama nicht erreichbar" if found else "Ollama nicht installiert"


# ---------------------------------------------------------------- Gesamt
def collect(settings=None) -> HwInfo:
    from app.settings import Settings
    st = settings or Settings.load()
    info = HwInfo(os=os_name(), cpu=cpu_name(), threads=os.cpu_count())
    info.cores = physical_cores()
    info.ram_gb, info.ram_free_gb = memory()
    info.gpus = gpus()
    info.disk_free_gb, info.disk_where = disk_free(models_dir())
    info.ollama = ollama_version(st)
    if info.ollama.startswith("Ollama ") and "nicht" not in info.ollama:
        try:
            from app.llm import ollama
            info.models = ollama.list_models(st)
        except Exception:
            pass
    info.text_model, info.vision_model = st.ollama_model or "", getattr(st, "ollama_vision_model", "") or ""
    if not has_dedicated_gpu(info.gpus):
        info.notes.append("keine eigene Grafikkarte mit bekanntem Grafikspeicher - Modelle laufen auf dem Prozessor "
                          "bzw. im Arbeitsspeicher (langsamer; die App passt Zeitlimit, Kontext und Seitenbild an)")
    if info.ram_gb and info.ram_gb < 8:
        info.notes.append(f"nur {info.ram_gb:g} GB Arbeitsspeicher - für lokale KI zu wenig (mind. 8 GB, "
                          "besser 16 GB); die App funktioniert ohne KI")
    return info


def summary(info: HwInfo) -> str:
    """Lesbare Uebersicht (fuer das Fenster und zum Kopieren)."""
    lines = [f"Betriebssystem: {info.os}",
             f"Prozessor: {info.cpu}" + (f" ({info.cores} Kerne / {info.threads} Threads)" if info.cores else
                                         f" ({info.threads} Threads)" if info.threads else ""),
             "Arbeitsspeicher: " + ((f"{info.ram_gb:g} GB" + (f" (frei {info.ram_free_gb:g} GB)"
                                                               if info.ram_free_gb is not None else ""))
                                    if info.ram_gb else "unbekannt")]
    if info.gpus:
        for g in info.gpus:
            mem = (f"{g.vram_gb:g} GB Grafikspeicher" if g.vram_gb else "Grafikspeicher unbekannt")
            lines.append(f"Grafikkarte: {g.name} ({'Onboard, teilt den Arbeitsspeicher' if g.shared else mem})")
    else:
        lines.append("Grafikkarte: keine erkannt")
    if info.disk_free_gb is not None:
        lines.append(f"Freier Platz für Modelle: {info.disk_free_gb:g} GB ({info.disk_where})")
    lines.append(f"KI-Laufzeit: {info.ollama}")
    if info.models:
        lines.append("Installierte Modelle: " + ", ".join(info.models))
    if info.text_model or info.vision_model:
        lines.append(f"Eingestellt: Text {info.text_model or '-'}, Bild {info.vision_model or '-'}")
    lines += [f"Hinweis: {n}" for n in info.notes]
    return "\n".join(lines)


def google_prompt(info: HwInfo) -> str:
    """Frage fuer Google (KI-Modus), die 8 Ollama-Modelle in 4 Gruppen vorschlagen laesst."""
    gpu = "; ".join(
        f"{g.name} ({'Onboard-Grafik ohne eigenen Speicher' if g.shared else (f'{g.vram_gb:g} GB VRAM' if g.vram_gb else 'VRAM unbekannt')})"
        for g in info.gpus) or "keine dedizierte Grafikkarte"
    cpu = info.cpu + (f", {info.cores} Kerne/{info.threads} Threads" if info.cores else
                      f", {info.threads} Threads" if info.threads else "")
    ram = f"{info.ram_gb:g} GB RAM" if info.ram_gb else "RAM unbekannt"
    disk = f", {info.disk_free_gb:g} GB frei für Modelle" if info.disk_free_gb is not None else ""
    have = f" Bereits installiert: {', '.join(info.models)}." if info.models else ""
    return (
        f"Ich will lokal mit Ollama Rechnungen und Belege auswerten (deutsch/schweizerisch, PDF-Text und "
        f"gescannte Bilder; Felder wie Lieferant, Datum, Betrag, Rechnungsnummer als JSON). Mein PC: {info.os}; "
        f"Prozessor {cpu}; {ram}; Grafik: {gpu}{disk}.{have} "
        "Schlage mir genau 8 aktuelle Modelle vor, die auf diesem PC laufen, mit dem genauen Namen für "
        "'ollama pull' (inkl. Grösse/Quantisierung), Download-Grösse, benötigtem Speicher, ob es Bilder lesen kann "
        "(Vision) und geschätzter Dauer pro Seite: 2 schnelle, 2 schnelle und gute, 2 langsamere aber bessere und "
        "2, die nur auf Qualität setzen. Bevorzuge Modelle, die ganz in den Grafikspeicher passen, und sag, welche "
        "teilweise auf den Prozessor ausweichen. Als Tabelle.")


def google_url(prompt: str) -> str:
    """Google im KI-Modus (udm=50); wo es den nicht gibt, zeigt Google die normale Suche."""
    return "https://www.google.com/search?udm=50&q=" + urllib.parse.quote_plus(prompt)
