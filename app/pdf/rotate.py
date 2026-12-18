"""Quer oder kopfueber eingescannte Seiten aufrecht zeigen und ablegen.

Das Original bleibt unveraendert. Fuer Vorschau, Woerter und Ablegen wird eine Kopie mit gedrehten Seiten
(nur die Angabe /Rotate - der Inhalt bleibt, verlustfrei) im Datenordner 'gedreht' benutzt.
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

MAX_AGE_DAYS = 30


def cache_dir() -> Path:
    from app.settings import data_dir
    d = data_dir() / "gedreht"
    d.mkdir(parents=True, exist_ok=True)
    return d


def rotated_copy(path: str | Path, rotations: dict[int, int]) -> Path:
    """Kopie, in der Seite n um rotations[n] Grad (Uhrzeigersinn) weiter gedreht ist. Zwischengespeichert."""
    import pymupdf
    from app import fscache
    path = Path(path)
    rots = {int(k): int(v) % 360 for k, v in rotations.items() if int(v) % 360}
    if not rots:
        return path
    st = fscache.stat(path)
    key = hashlib.sha1(repr((fscache.norm(path), st.st_size, st.st_mtime_ns, sorted(rots.items())))
                       .encode("utf-8")).hexdigest()[:20]
    out = cache_dir() / f"{path.stem[:40]}_{key}.pdf"
    if out.exists():
        return out
    with pymupdf.open(str(path)) as doc:
        for no, deg in rots.items():
            if 1 <= no <= doc.page_count:
                page = doc[no - 1]
                page.set_rotation((page.rotation + deg) % 360)
        tmp = out.with_suffix(".tmp")
        doc.save(str(tmp), garbage=1, deflate=True)
    os.replace(tmp, out)
    cleanup()
    return out


def cleanup() -> None:
    limit = time.time() - MAX_AGE_DAYS * 86400
    for p in cache_dir().glob("*.pdf"):
        try:
            if p.stat().st_mtime < limit:
                p.unlink()
        except OSError:
            pass
