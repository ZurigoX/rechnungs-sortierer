"""Protokolle klein halten (Hilfe > Protokolle…; beim Start hoechstens einmal am Tag still im Hintergrund).

- debug.log: wird bei `protokoll_max_mb` (Standard 5 MB) gewechselt, `protokoll_anzahl` (3) alte bleiben
  (debug.log.1 ...). fehler.log und haenger.log ebenso, aber schon bei 1 MB.
- Alte Dateien (debug.log.1, fehler.log.2 ...) werden nach `protokoll_tage` (30) Tagen geloescht. Die aktuelle
  Datei bleibt immer.
- Ablage-Protokolle (protokolle\\ablage_<Zeitstempel>.csv, eines je Ablegen) werden NIE geloescht - die App
  erkennt daran schon Abgelegtes (Duplikate). Aelter als `ablage_protokoll_monate` (3) Monate werden sie in eine
  Datei je Jahr zusammengefuehrt (ablage_2025.csv); es geht keine Zeile verloren.
- Das Log-Fenster unten in der App behaelt die letzten 5000 Zeilen (LOG_LINES) und ist nach einem Neustart leer.
"""
from __future__ import annotations

import csv
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

LOG_LINES = 5000                 # Zeilen im Log-Fenster der App
SMALL_MB = 1                     # fehler.log, haenger.log
ROTATED = ("debug.log", "fehler.log", "haenger.log")
STAMPED = re.compile(r"^ablage_(\d{4})(\d{2})(\d{2})_\d{6}(?:_\d+)?\.csv$", re.I)
YEARLY = re.compile(r"^ablage_(\d{4})\.csv$", re.I)


def _settings(settings=None):
    if settings is not None:
        return settings
    from app.settings import Settings
    return Settings.load()


def limits(settings=None) -> tuple[int, int, int, int]:
    """(max. MB debug.log, Anzahl alte Dateien, Tage fuer alte Dateien, Monate bis zum Zusammenfuehren)."""
    st = _settings(settings)

    def num(name, default, lo):
        try:
            return max(lo, int(getattr(st, name, default)))
        except (TypeError, ValueError):
            return default
    return (num("protokoll_max_mb", 5, 1), num("protokoll_anzahl", 3, 0), num("protokoll_tage", 30, 1),
            num("ablage_protokoll_monate", 3, 1))


# ---------------------------------------------------------------- kleine Logdateien mit Wechsel
def rotate(path: Path, keep: int) -> None:
    """path -> path.1 -> path.2 ... (aelteste ueber keep faellt weg)."""
    path = Path(path)
    if keep <= 0:
        path.unlink(missing_ok=True)
        return
    old = path.with_name(f"{path.name}.{keep}")
    old.unlink(missing_ok=True)
    for n in range(keep - 1, 0, -1):
        src = path.with_name(f"{path.name}.{n}")
        if src.exists():
            src.replace(path.with_name(f"{path.name}.{n + 1}"))
    if path.exists():
        path.replace(path.with_name(f"{path.name}.1"))


def append(path: Path, text: str, max_mb: float = SMALL_MB, keep: int | None = None) -> None:
    """Text anhaengen; wird die Datei groesser als max_mb, vorher wechseln (fehler.log, haenger.log)."""
    path = Path(path)
    if keep is None:
        keep = limits()[1]
    try:
        if path.exists() and path.stat().st_size + len(text.encode("utf-8")) > max_mb * 1024 * 1024:
            rotate(path, keep)
    except OSError:
        pass
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(text)


def open_append(path: Path, max_mb: float = SMALL_MB, keep: int | None = None):
    """Wie append, aber als offene Datei (fuer faulthandler im Haenger-Waechter)."""
    path = Path(path)
    if keep is None:
        try:
            keep = limits()[1]
        except Exception:
            keep = 3
    try:
        if path.exists() and path.stat().st_size > max_mb * 1024 * 1024:
            rotate(path, keep)
    except OSError:
        pass
    return open(path, "a", encoding="utf-8")


# ---------------------------------------------------------------- Aufraeumen
def old_rotated(folder: Path, days: int, now: float | None = None) -> list[Path]:
    """Alte, gewechselte Dateien (debug.log.1 ...), aelter als days Tage."""
    limit = (now or time.time()) - days * 86400
    out = []
    for name in ROTATED:
        for p in folder.glob(name + ".*"):
            if p.suffix.lstrip(".").isdigit():
                try:
                    if p.stat().st_mtime < limit:
                        out.append(p)
                except OSError:
                    pass
    return sorted(out)


def merge_protocols(folder: Path, months: int, today: datetime | None = None) -> tuple[int, list[Path]]:
    """Ablage-Protokolle aelter als months Monate in ablage_<Jahr>.csv zusammenfuehren.
    Liefert (Anzahl zusammengefuehrte Dateien, geschriebene Jahresdateien)."""
    from app.storage.writer import PROTOCOL_COLUMNS
    today = today or datetime.now()
    cutoff = today - timedelta(days=round(months * 30.44))
    by_year: dict[str, list[Path]] = {}
    for p in sorted(Path(folder).glob("ablage_*.csv")):
        m = STAMPED.match(p.name)
        if not m:
            continue
        try:
            when = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if when < cutoff:
            by_year.setdefault(m.group(1), []).append(p)
    merged, written = 0, []
    for year, files in sorted(by_year.items()):
        target = Path(folder) / f"ablage_{year}.csv"
        rows: list[dict] = []
        for f in files:
            try:
                with open(f, encoding="utf-8-sig", newline="") as fh:
                    rows += [dict(r) for r in csv.DictReader(fh, delimiter=";")]
            except (OSError, csv.Error, UnicodeDecodeError):
                files = [x for x in files if x != f]           # unlesbar: liegen lassen
        cols = list(PROTOCOL_COLUMNS) + sorted({k for r in rows for k in r if k and k not in PROTOCOL_COLUMNS})
        new = not target.exists()
        tmp = target.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8-sig", newline="") as out:
            w = csv.DictWriter(out, fieldnames=cols, delimiter=";", extrasaction="ignore")
            w.writeheader()
            if not new:
                with open(target, encoding="utf-8-sig", newline="") as fh:
                    for r in csv.DictReader(fh, delimiter=";"):
                        w.writerow(r)
            for r in rows:
                w.writerow(r)
        from app.fsutil import replace
        replace(tmp, target)
        for f in files:
            f.unlink(missing_ok=True)
        merged += len(files)
        written.append(target)
    return merged, written


def cleanup(settings=None, now: float | None = None) -> dict:
    """Alte Logdateien loeschen, alte Ablage-Protokolle zusammenfuehren. Liefert, was geschah."""
    from app.settings import data_dir
    from app.storage.writer import protocols_dir
    _, _, days, months = limits(settings)
    base = data_dir()
    res = {"geloescht": 0, "frei_mb": 0.0, "zusammengefuehrt": 0, "jahresdateien": []}
    for p in old_rotated(base, days, now):
        try:
            size = p.stat().st_size
            p.unlink()
            res["geloescht"] += 1
            res["frei_mb"] += size / 1024 / 1024
        except OSError:
            pass
    today = datetime.fromtimestamp(now) if now else None
    n, written = merge_protocols(protocols_dir(), months, today)
    res["zusammengefuehrt"], res["jahresdateien"] = n, [p.name for p in written]
    res["frei_mb"] = round(res["frei_mb"], 1)
    from app import debuglog
    debuglog.log("Protokolle aufgeraeumt", **{k: v for k, v in res.items() if k != "jahresdateien"})
    return res


def overview(settings=None) -> list[tuple[str, int, float]]:
    """[(Bezeichnung, Dateien, MB)] fuer das Fenster Hilfe > Protokolle."""
    from app.settings import data_dir
    from app.storage.writer import protocols_dir
    base = data_dir()
    rows = []
    for name in ROTATED:
        files = [p for p in [base / name, *base.glob(name + ".*")] if p.exists() and not p.name.endswith(".tmp")]
        rows.append((name, len(files), round(sum(p.stat().st_size for p in files) / 1024 / 1024, 2)))
    prot = list(protocols_dir().glob("ablage_*.csv"))
    rows.append(("Ablage-Protokolle (protokolle\\)", len(prot),
                 round(sum(p.stat().st_size for p in prot) / 1024 / 1024, 2)))
    return rows


def text(settings=None) -> str:
    mb, keep, days, months = limits(settings)
    lines = [f"{name}: {n} Datei(en), {size:g} MB" for name, n, size in overview(settings)]
    lines += ["", f"Grenzen: debug.log {mb} MB, fehler.log/haenger.log {SMALL_MB} MB, je {keep} alte Dateien, "
              f"alte Dateien nach {days} Tagen löschen; Ablage-Protokolle nach {months} Monaten je Jahr "
              f"zusammenführen (nie löschen). Log-Fenster: letzte {LOG_LINES} Zeilen."]
    return "\n".join(lines)
