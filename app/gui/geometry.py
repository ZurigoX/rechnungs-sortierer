"""Groesse und Position von Fenstern merken (fenster.json im Datenordner, Abschnitt 'dialoge').

    remember_geometry(dialog, "listen")    # im __init__ des Dialogs, nach resize()

Beim Oeffnen wird die letzte Groesse/Position wiederhergestellt, beim Schliessen (Speichern, Abbrechen oder
Kreuz) gemerkt. Liegt das Fenster danach ausserhalb aller Bildschirme (z. B. zweiter Bildschirm abgesteckt),
wird es auf dem Hauptbildschirm zentriert.
"""
from __future__ import annotations

import json

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QGuiApplication


def _path():
    from app.settings import data_dir
    return data_dir() / "fenster.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_geometry(widget, key: str) -> None:
    data = _load()
    data.setdefault("dialoge", {})[key] = bytes(widget.saveGeometry().toBase64()).decode("ascii")
    try:
        _path().write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def restore_geometry(widget, key: str) -> bool:
    raw = (_load().get("dialoge") or {}).get(key)
    if not raw:
        return False
    ok = widget.restoreGeometry(QByteArray.fromBase64(raw.encode("ascii")))
    screens = [s.availableGeometry() for s in QGuiApplication.screens()]
    if screens and not any(s.intersects(widget.frameGeometry()) for s in screens):
        g = widget.frameGeometry()
        g.moveCenter(screens[0].center())
        widget.move(g.topLeft())
    return ok


def remember_geometry(widget, key: str) -> None:
    """Wiederherstellen und beim Schliessen merken (QDialog: Signal finished)."""
    restore_geometry(widget, key)
    if hasattr(widget, "finished"):
        widget.finished.connect(lambda *_: save_geometry(widget, key))
