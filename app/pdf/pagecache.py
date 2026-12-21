"""Gelesene Seiten (Text, bei Scans das Ergebnis der Texterkennung) zwischenspeichern.

Die Texterkennung ist der langsamste Schritt. Ihr Ergebnis wird je Datei gespeichert
(%APPDATA%\\rechnungs-sortierer\\seitencache) und wiederverwendet, solange die Datei unveraendert ist
(gleicher Pfad, gleiche Groesse, gleiche Aenderungszeit) und die Einstellungen der Texterkennung gleich sind.
Gespeichert werden auch die Woerter mit Lage von Scan-Seiten (fuer Positionen und die Textebene beim Ablegen).
Eintraege, die 90 Tage nicht gebraucht wurden, werden geloescht.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

VERSION = 3  # +1: Lage-Erkennung auch fuer Seiten mit Textebene (1.2.0)
MAX_AGE_DAYS = 90


def cache_dir() -> Path:
    from app.settings import data_dir
    d = data_dir() / "seitencache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_stamp(pdf: Path) -> tuple[int, int] | None:
    """(Groesse, Aenderungszeit in ns) oder None, wenn die Datei fehlt."""
    from app import fscache
    try:
        st = fscache.stat(pdf)                # Netzlaufwerk: nicht bei jedem Zugriff den Server fragen
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _key(pdf: Path, settings, use_ocr: bool) -> str | None:
    stamp = file_stamp(pdf)
    if stamp is None:
        return None
    from app import formats
    pv = formats.PREVIEW_VERSION if formats.keeps_original(pdf) else 0   # neue Vorschau -> neu lesen
    from app.fscache import norm
    parts = [VERSION, pv, norm(pdf), *stamp, bool(use_ocr),
             getattr(settings, "ocr_dpi", 300), getattr(settings, "ocr_languages", ""),
             getattr(settings, "min_text_chars", 30)]
    return hashlib.sha1(json.dumps(parts).encode("utf-8")).hexdigest()


def _path(key: str) -> Path:
    return cache_dir() / f"{key}.json"


def _read(key: str | None) -> dict | None:
    if not key:
        return None
    p = _path(key)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        os.utime(p)                      # zuletzt gebraucht (fuer das Aufraeumen)
        return data
    except (OSError, ValueError):
        return None


def _write(key: str | None, data: dict) -> None:
    if not key:
        return
    p = _path(key)
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        from app.fsutil import replace
        replace(tmp, p)
    except OSError:
        pass


def load_pages(pdf: Path, settings, use_ocr: bool):
    """Gespeicherte Seiten (list[PageContent]) oder None."""
    from app.pdf.reader import PageContent
    data = _read(_key(pdf, settings, use_ocr))
    if not data or "pages" not in data:
        return None
    try:
        return [PageContent(int(r[0]), r[1], r[2], rotate=int(r[3]) if len(r) > 3 else 0) for r in data["pages"]]
    except (TypeError, ValueError):
        return None


def save_pages(pdf: Path, settings, use_ocr: bool, pages) -> None:
    """Seiten speichern - nicht, wenn die Texterkennung fehlte (dann beim naechsten Mal neu versuchen)."""
    if not pages or any(p.method == "ocr_failed" for p in pages):
        return                                    # keine Seiten (halb geschriebene Datei): nicht merken
    key = _key(pdf, settings, use_ocr)
    data = _read(key) or {}
    data["pages"] = [[p.number, p.text, p.method] + ([p.rotate] if getattr(p, "rotate", 0) else []) for p in pages]
    data.setdefault("words", {})
    _write(key, data)


def load_words(pdf: Path, page_no: int, settings, use_ocr: bool):
    """Gespeicherte Woerter einer Seite (list[Word]) oder None."""
    from app.pdf.tables import Word
    data = _read(_key(pdf, settings, use_ocr))
    raw = (data or {}).get("words", {}).get(str(page_no))
    if raw is None:
        return None
    return [Word(*w) for w in raw]


def save_words(pdf: Path, page_no: int, settings, use_ocr: bool, words) -> None:
    key = _key(pdf, settings, use_ocr)
    data = _read(key)
    if data is None:
        return                           # nur zu gespeicherten Seiten dazu
    data.setdefault("words", {})[str(page_no)] = [[w.x0, w.y0, w.x1, w.y1, w.text] for w in words]
    _write(key, data)


def cleanup(max_age_days: int = MAX_AGE_DAYS) -> int:
    limit = time.time() - max_age_days * 86400
    n = 0
    for p in cache_dir().glob("*.json"):
        try:
            if p.stat().st_mtime < limit:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n
