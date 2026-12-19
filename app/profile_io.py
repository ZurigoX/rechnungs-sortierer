"""Profile exportieren und importieren (Datei > Profile exportieren/importieren…).

Datei: JSON mit den gewaehlten Profilen (Eingang, Archiv, Unbekannt, Steuerordner, Empfaenger mit Ablage,
weiteren Namen und Adressen, Namensvorlagen). Enthaelt Namen und Adressen - wie persoenliche Daten behandeln.
Beim Import: gleichnamige Profile ersetzen, umbenennen ('Name (2)') oder ueberspringen; Pfade lassen sich
anpassen (z. B. 'N:\\' -> 'M:\\', anderer Server), danach meldet die App fehlende Ordner.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path, PureWindowsPath

FORMAT = "rechnungs-sortierer-profile"
VERSION = 1
PATH_KEYS = ("eingang", "archiv", "unbekannt", "steuer_ordner")
RECIPIENT_PATH_KEYS = ("ablage", "unbekannt")
MODES = ("ersetzen", "umbenennen", "ueberspringen")


def export_profiles(target: Path, names: list[str] | None = None, settings=None) -> tuple[Path, list[str]]:
    from app import __version__
    from app.settings import Settings
    st = settings or Settings.load()
    all_ = dict(st.profile or {})
    names = [n for n in (names or list(all_)) if n in all_]
    if not names:
        raise ValueError("keine Profile zum Exportieren")
    data = {"format": FORMAT, "version": VERSION, "app": __version__, "erstellt": time.strftime("%Y.%m.%d %H:%M"),
            "hinweis": "Profile des Rechnungs-Sortierers - enthaelt Namen und Adressen der Empfaenger.",
            "profile": {n: all_[n] for n in names}}
    target = Path(target)
    if target.suffix.lower() != ".json":
        target = target.with_suffix(".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return target, names


def read_file(path: Path) -> dict:
    """{Name: Profil-JSON}; ValueError bei falscher Datei."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ValueError(f"Datei nicht lesbar: {e}") from e
    if not isinstance(raw, dict) or raw.get("format") != FORMAT or not isinstance(raw.get("profile"), dict):
        raise ValueError("keine Profil-Datei des Rechnungs-Sortierers")
    return {str(k): v for k, v in raw["profile"].items() if isinstance(v, dict)}


def _paths(prof: dict) -> list[str]:
    out = [prof.get(k, "") for k in PATH_KEYS]
    for r in prof.get("empfaenger") or []:
        if isinstance(r, dict):
            out += [r.get(k, "") for k in RECIPIENT_PATH_KEYS]
    return [p for p in out if isinstance(p, str) and p.strip()]


def roots(profiles: dict) -> list[str]:
    """Laufwerke bzw. Freigaben der Pfade ('N:\\', '\\\\server\\share\\') - zum Anpassen beim Import."""
    out = []
    for prof in profiles.values():
        for p in _paths(prof):
            anchor = PureWindowsPath(p).anchor or (p.split("/")[0] + "/" if p.startswith("/") else "")
            if anchor and anchor not in out:
                out.append(anchor)
    return out


def _norm(p: str) -> str:
    return p.replace("/", "\\").casefold()


def replace_prefix(path: str, mapping: list[tuple[str, str]]) -> str:
    for old, new in mapping:
        if old and new and old != new and _norm(path).startswith(_norm(old)):
            return new + path[len(old):]
    return path


def _adapt(prof: dict, mapping: list[tuple[str, str]]) -> dict:
    prof = json.loads(json.dumps(prof))
    for k in PATH_KEYS:
        if isinstance(prof.get(k), str):
            prof[k] = replace_prefix(prof[k], mapping)
    for r in prof.get("empfaenger") or []:
        if isinstance(r, dict):
            for k in RECIPIENT_PATH_KEYS:
                if isinstance(r.get(k), str):
                    r[k] = replace_prefix(r[k], mapping)
    return prof


def free_name(name: str, taken) -> str:
    k = 2
    base = re.sub(r" \(\d+\)$", "", name)
    while f"{base} ({k})" in taken:
        k += 1
    return f"{base} ({k})"


def import_profiles(profiles: dict, names: list[str] | None = None, mode: str = "umbenennen",
                    mapping: list[tuple[str, str]] | None = None, settings=None) -> dict:
    """Gewaehlte Profile uebernehmen. Liefert {'neu': [...], 'ersetzt': [...], 'umbenannt': {alt: neu},
    'uebersprungen': [...], 'fehlende_ordner': {Profil: [Pfade]}}."""
    from app.settings import Settings
    if mode not in MODES:
        raise ValueError(mode)
    st = settings or Settings.load()
    have = dict(st.profile or {})
    rep = {"neu": [], "ersetzt": [], "umbenannt": {}, "uebersprungen": [], "fehlende_ordner": {}}
    for name in names if names is not None else list(profiles):
        if name not in profiles:
            continue
        prof = _adapt(profiles[name], mapping or [])
        target = name
        if name in have:
            if mode == "ueberspringen":
                rep["uebersprungen"].append(name)
                continue
            if mode == "umbenennen":
                target = free_name(name, have)
                rep["umbenannt"][name] = target
            else:
                rep["ersetzt"].append(name)
        else:
            rep["neu"].append(name)
        have[target] = prof
        missing = []
        for p in _paths(prof):
            try:
                if not Path(p).is_dir():
                    missing.append(p)
            except (OSError, ValueError):
                missing.append(p)
        if missing:
            rep["fehlende_ordner"][target] = missing
    st.profile = have
    if not getattr(st, "aktives_profil", "") and have:
        st.aktives_profil = next(iter(have))
    st.save()
    return rep


def describe(rep: dict) -> str:
    lines = []
    if rep["neu"]:
        lines.append("Neu: " + ", ".join(rep["neu"]))
    if rep["ersetzt"]:
        lines.append("Ersetzt: " + ", ".join(rep["ersetzt"]))
    if rep["umbenannt"]:
        lines.append("Umbenannt: " + ", ".join(f"{a} → {b}" for a, b in rep["umbenannt"].items()))
    if rep["uebersprungen"]:
        lines.append("Übersprungen (gibt es schon): " + ", ".join(rep["uebersprungen"]))
    for prof, miss in rep["fehlende_ordner"].items():
        lines.append(f"Profil {prof}: Ordner gibt es auf diesem Rechner nicht: " + "; ".join(miss[:6])
                     + (" …" if len(miss) > 6 else ""))
    return "\n".join(lines) or "Nichts importiert."
