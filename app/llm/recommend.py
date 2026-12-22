"""KI einrichten: passende Ollama-Modelle fuer diesen PC vorschlagen (Setup und KI > KI einrichten...).

Grundlage ist die Ausstattung aus app.hwinfo (Grafikkarte mit Grafikspeicher, Arbeitsspeicher, Prozessor-Threads)
und eine kleine Liste bewaehrter Modelle, die Text UND Bild verstehen (eines reicht als Text- und Bildmodell).
Je Modell: passt es in den Grafikspeicher, teilweise oder nur in den Arbeitsspeicher, und wie lange dauert eine
Seite ungefaehr. Die Zeiten sind Schaetzungen aus einer Messung (qwen3.5:4b, Text+Bild, Modell geladen):
Grafikkarte 1.7 s, nur Prozessor mit 32 Threads 12 s - skaliert mit der Modellgroesse und der Zahl der Threads.
Die erste Anfrage dauert laenger (Modell laden).

Nur rechnen, nichts installieren. Grossen aktuell halten: fetch_sizes() fragt die Ollama-Registry (ohne
Angaben zum PC); ohne Internet gelten die Werte aus CATALOG.
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, field

REGISTRY = "https://registry.ollama.ai/v2/library/{name}/manifests/{tag}"


@dataclass(frozen=True)
class Model:
    name: str
    size_gb: float          # Download-Groesse (etwa der Speicherbedarf des geladenen Modells)
    quality: float          # 1 (einfach) .. 5 (sehr gut) - fuer Rechnungen/Belege auf Deutsch, grob
    note: str
    vision: bool = True


# Reihenfolge = Vorzug bei gleicher Qualitaet
CATALOG: list[Model] = [
    Model("qwen3.5:0.8b", 1.32, 1.0, "sehr klein – nur für schwache PCs, oft ungenau"),
    Model("qwen3.5:2b", 2.68, 2.0, "klein und schnell, für einfache Rechnungen"),
    Model("gemma3:4b", 3.35, 2.6, "Alternative von Google"),
    Model("qwen3-vl:4b-instruct", 3.34, 3.0, "liest Scans und Fotos genau"),
    Model("qwen3.5:4b", 3.32, 3.2, "Standard: Text und Bild, gutes Deutsch"),
    Model("qwen2.5vl:7b", 5.97, 3.8, "bewährt für Dokumente und Logos"),
    Model("qwen3-vl:8b-instruct", 6.19, 4.0, "genauer bei Scans"),
    Model("gemma3:12b", 8.16, 4.1, "gross, gutes Allgemeinwissen"),
    Model("qwen3.5:9b", 6.55, 4.2, "genauer als 4b, gutes Deutsch"),
    Model("qwen3.5:27b", 17.48, 5.0, "sehr genau, braucht viel Speicher"),
]

MIN_RAM_GB = 8              # darunter keine KI empfehlen
OS_RESERVE_GB = 4           # Windows, die App selbst und Office brauchen auch Arbeitsspeicher
GPU_USABLE = 0.75           # nutzbarer Anteil des Grafikspeichers (gemessen: 8 GB -> Ollama legt 5.6 GB darauf)
CONTEXT_GB = 0.4            # Kontext (num_ctx 8192) und Laufzeit (gemessen: qwen3.5:9b 6.55 GB -> geladen 6.39 GB)
GPU_SEC_PER_GB = 1.7 / 3.32 * 1.5       # gemessen 1.7 s fuer 3.32 GB; mittlere Grafikkarten etwas langsamer
CPU_SEC_PER_GB = 12 / 3.32              # gemessen mit 32 Threads
CPU_REF_THREADS = 32
GOOD_SECONDS = 30           # so lange darf eine Seite dauern (KI arbeitet im Hintergrund)
MAX_SECONDS = 90            # langsamer: nur noch als 'genauer (langsam)' anbieten


@dataclass
class Choice:
    model: Model
    fits: bool
    where: str = ""         # "Grafikkarte" | "teilweise Grafikkarte" | "Prozessor"
    seconds: float = 0.0    # geschaetzt je Seite (Text+Bild, Modell geladen)
    need_gb: float = 0.0
    reason: str = ""        # warum es nicht passt
    role: str = ""          # "empfohlen" | "schneller" | "genauer" | ""
    installed: bool = False

    @property
    def stars(self) -> str:
        n = max(1, min(5, round(self.model.quality)))
        return "★" * n + "☆" * (5 - n)

    @property
    def speed(self) -> str:
        if not self.fits:
            return "–"
        s = self.seconds
        return f"ca. {s:.0f} s" if s < 90 else f"ca. {s / 60:.0f} Min."


@dataclass
class Plan:
    choices: list[Choice] = field(default_factory=list)
    recommended: Choice | None = None
    summary: str = ""       # ein Satz fuer oben im Fenster
    enough_ram: bool = True


def _gpu_vram(info) -> float:
    """Groesster eigener Grafikspeicher (GB); 0 = keine eigene Grafikkarte."""
    best = 0.0
    for g in getattr(info, "gpus", []) or []:
        if not g.shared and (g.vram_gb or 0) >= 2:
            best = max(best, float(g.vram_gb))
    return best


def estimate(model: Model, vram: float, ram: float, threads: int) -> Choice:
    """Passt das Modell, wo laeuft es und wie lange dauert eine Seite (geschaetzt)?

    Teilweise auf der Grafikkarte: Zeit anteilig aus Grafikkarte und Prozessor (gemessen: qwen3.5:9b mit 88 % im
    Grafikspeicher 3.3 s - viel schneller als nur Prozessor)."""
    need = round(model.size_gb + CONTEXT_GB, 1)
    threads = max(1, threads or 4)
    cpu_sec = model.size_gb * CPU_SEC_PER_GB * (CPU_REF_THREADS / threads) ** 0.7
    gpu_sec = model.size_gb * GPU_SEC_PER_GB
    usable = round(vram * GPU_USABLE, 1) if vram else 0.0
    free_ram = max(0.0, (ram or 0) - OS_RESERVE_GB)
    c = Choice(model, False, need_gb=need)
    if usable and need <= usable:
        c.fits, c.where, c.seconds = True, "Grafikkarte", gpu_sec
    elif ram and need <= free_ram + usable:
        if usable:
            share = usable / need
            c.fits, c.where, c.seconds = True, "teilweise Grafikkarte", gpu_sec * share + cpu_sec * (1 - share)
        else:
            c.fits, c.where, c.seconds = True, "Prozessor", cpu_sec
    else:
        c.reason = (f"braucht ca. {need:g} GB, frei für KI ca. {free_ram + usable:g} GB" if ram else
                    "Arbeitsspeicher unbekannt")
    return c


def plan(info, installed: list[str] | None = None, catalog: list[Model] | None = None) -> Plan:
    """Modelle fuer diesen PC bewerten und eines empfehlen."""
    installed = list(installed or getattr(info, "models", []) or [])
    vram, ram = _gpu_vram(info), float(getattr(info, "ram_gb", 0) or 0)
    threads = int(getattr(info, "threads", 0) or 0)
    choices = [estimate(m, vram, ram, threads) for m in (catalog or CATALOG)]
    for c in choices:
        c.installed = c.model.name in installed
    out = Plan(choices)
    out.enough_ram = not ram or ram >= MIN_RAM_GB - 0.6       # 8-GB-PC meldet z. B. 7.7 GB (Reserve)
    fitting = [c for c in choices if c.fits]
    if not out.enough_ram or not fitting:
        out.summary = (f"Dieser PC hat {ram:g} GB Arbeitsspeicher – für lokale KI zu wenig (mind. {MIN_RAM_GB} GB). "
                       "Die App funktioniert auch ohne KI." if ram else
                       "Kein Modell passt sicher auf diesen PC. Die App funktioniert auch ohne KI.")
        if not out.enough_ram:
            for c in choices:
                c.role = ""
        return out
    good = [c for c in fitting if c.seconds <= GOOD_SECONDS and c.model.quality >= 2]
    ok = [c for c in fitting if c.seconds <= MAX_SECONDS and c.model.quality >= 2]
    pool = good or ok or sorted(fitting, key=lambda c: c.seconds)[:1]
    rec = max(pool, key=lambda c: (c.model.quality, c.where == "Grafikkarte", -c.seconds))
    rec.role, out.recommended = "empfohlen", rec
    faster = [c for c in ok if c.seconds < rec.seconds * 0.7 and c is not rec]
    if faster:
        max(faster, key=lambda c: (c.model.quality, -c.seconds)).role = "schneller"
    better = [c for c in fitting if c.model.quality > rec.model.quality and c.seconds <= MAX_SECONDS * 2]
    if better:
        min(better, key=lambda c: (c.model.quality, c.seconds)).role = "genauer"
    on = ("auf der Grafikkarte" if rec.where == "Grafikkarte" else
          "teilweise auf der Grafikkarte" if rec.where.startswith("teilweise") else "auf dem Prozessor (keine Grafikkarte)")
    out.summary = (f"Empfohlen: {rec.model.name} – läuft {on}, {rec.speed} pro Seite, "
                   f"Download {rec.model.size_gb:g} GB.")
    order = {"empfohlen": 0, "schneller": 1, "genauer": 2, "": 3}
    out.choices.sort(key=lambda c: (not c.fits, order[c.role], -c.model.quality))
    return out


def fetch_sizes(names: list[str], timeout: float = 5) -> dict[str, float]:
    """Aktuelle Download-Groessen (GB) aus der Ollama-Registry; fehlende/Fehler werden weggelassen."""
    from concurrent.futures import ThreadPoolExecutor

    def one(name: str):
        base, _, tag = name.partition(":")
        req = urllib.request.Request(REGISTRY.format(name=base, tag=tag or "latest"),
                                     headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            return name, round(sum(int(layer["size"]) for layer in data["layers"]) / 1e9, 2)
        except Exception:
            return name, None
    with ThreadPoolExecutor(max_workers=6) as ex:
        return {n: s for n, s in ex.map(one, names) if s}


def with_sizes(sizes: dict[str, float], catalog: list[Model] | None = None) -> list[Model]:
    """Katalog mit aktuellen Groessen."""
    from dataclasses import replace
    return [replace(m, size_gb=sizes.get(m.name, m.size_gb)) for m in (catalog or CATALOG)]
