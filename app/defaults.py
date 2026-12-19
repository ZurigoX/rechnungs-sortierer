"""Download-Version: Standard-Einstellungen beim allerersten Start.

Liegt neben dem Programm eine `standard_einstellungen.json` (nur in der Download-Version von GitHub) und gibt es
noch keine settings.json, werden daraus die Einstellungen angelegt: ein Profil 'Standard' mit Ordnern unter
`%USERPROFILE%\\Documents\\Rechnungs-Sortierer` und das KI-Modell (qwen3.5:4b fuer Text und Bild). Die Ordner
werden angelegt. Vorhandene Einstellungen werden nie veraendert.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

NAME = "standard_einstellungen.json"


def template_path() -> Path:
    from app.settings import program_dir
    return program_dir() / NAME


def _expand(value):
    if isinstance(value, str):
        return re.sub(r"%(\w+)%", lambda m: os.environ.get(m.group(1), os.environ.get(m.group(1).upper(), m.group(0))),
                      value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def _folders(profile: dict) -> list[str]:
    out = [profile.get(k, "") for k in ("eingang", "archiv", "unbekannt", "steuer_ordner")]
    for r in profile.get("empfaenger") or []:
        if isinstance(r, dict):
            out += [r.get("ablage", ""), r.get("unbekannt", "")]
    return [f for f in out if f]


def apply_first_start(template: Path | None = None) -> str:
    """Standard-Einstellungen anlegen, wenn noch keine da sind. Liefert eine Meldung ('' = nichts getan)."""
    from dataclasses import fields
    from app.settings import Settings
    template = template or template_path()
    if Settings.path().exists() or not template.is_file():
        return ""
    try:
        raw = _expand(json.loads(template.read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        return f"Standard-Einstellungen nicht lesbar: {e}"
    st = Settings.load()
    known = {f.name for f in fields(Settings)}
    for k, v in raw.items():
        if k in known:
            setattr(st, k, v)
    Settings.path().parent.mkdir(parents=True, exist_ok=True)
    st.save()
    made = []
    for prof in (raw.get("profile") or {}).values():
        for f in _folders(prof if isinstance(prof, dict) else {}):
            try:
                Path(f).mkdir(parents=True, exist_ok=True)
                made.append(f)
            except OSError:
                pass
    names = ", ".join((raw.get("profile") or {}).keys()) or "-"
    model = raw.get("ollama_model", "")
    return (f"Erster Start: Profil {names} eingerichtet" + (f" (Ordner unter {Path(made[0]).parent})" if made else "")
            + (f", KI-Modell {model}" if model else "") + ". Anpassen: Datei › Profile verwalten.")
