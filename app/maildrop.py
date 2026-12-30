"""Belege direkt aus dem Mailprogramm auf die Liste ziehen (Issue #7).

Outlook liefert beim Ziehen keine Datei, sondern eine "virtuelle Datei": FileGroupDescriptorW (Namen) und
FileContents (Inhalt). Qt reicht davon nur den Inhalt der ERSTEN Datei durch. Darum:

1. beim Loslassen: Namen lesen, den Inhalt der ersten Datei speichern (geht ohne Outlook-Schnittstelle),
2. kurz danach (Outlook ist dann nicht mehr mit dem Ziehen beschaeftigt): die uebrigen ueber Outlook selbst
   holen - gezogene Mails aus der Auswahl als .msg, Anhaenge aus der offenen bzw. markierten Mail.

Gespeichert wird direkt in den Eingang: so sind es gewoehnliche Eingangsdateien - sie bleiben nach einem
Neustart und bei 'Erkennen' in der Liste und werden beim Ablegen wie gewohnt archiviert, auch wenn die Mail in
Outlook inzwischen geloescht ist. Ohne Eingang: Datenordner\\Aus Mail.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

DESCRIPTOR_W = "FileGroupDescriptorW"
DESCRIPTOR_A = "FileGroupDescriptor"
CONTENTS = "FileContents"
_SIZE_W, _SIZE_A = 592, 332          # FILEDESCRIPTORW / FILEDESCRIPTORA
_NAME_AT = 72                        # dwFlags, clsid, sizel, pointl, Attribute, 3 Zeiten, Groesse


def qt_format(name: str) -> str:
    """So nennt Qt unter Windows ein Format, das es selbst nicht kennt."""
    return f'application/x-qt-windows-mime;value="{name}"'


def _formats(mime) -> list[str]:
    try:
        return list(mime.formats())
    except Exception:
        return []


def is_mail_drop(mime) -> bool:
    """Kommt das Gezogene aus einem Mailprogramm (virtuelle Dateien statt Dateipfaden)?"""
    return any(DESCRIPTOR_A in f for f in _formats(mime))


def parse_descriptor(data: bytes, wide: bool = True) -> list[str]:
    """Dateinamen aus FILEGROUPDESCRIPTOR(W)."""
    if len(data) < 4:
        return []
    n = struct.unpack_from("<I", data, 0)[0]
    size = _SIZE_W if wide else _SIZE_A
    names = []
    for k in range(min(n, 1000)):
        start = 4 + k * size + _NAME_AT
        raw = data[start:start + (520 if wide else 260)]
        if len(raw) < (520 if wide else 260):
            break
        if wide:
            name = raw.decode("utf-16-le", "replace")
        else:
            name = raw.split(b"\x00", 1)[0].decode("mbcs" if sys.platform == "win32" else "latin-1", "replace")
        name = name.split("\x00", 1)[0].strip()
        if name:
            names.append(name)
    return names


def names(mime) -> list[str]:
    """Namen der gezogenen Dateien (Mails 'Betreff.msg', Anhaenge 'Rechnung.pdf')."""
    for fmt, wide in ((DESCRIPTOR_W, True), (DESCRIPTOR_A, False)):
        try:
            data = bytes(mime.data(qt_format(fmt)))
        except Exception:
            data = b""
        if data:
            got = parse_descriptor(data, wide)
            if got:
                return got
    return []


_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(name: str) -> str:
    """Als Dateiname brauchbar (Betreff 'RE: Rechnung 12/2026' -> 'RE_ Rechnung 12_2026')."""
    name = _BAD.sub("_", name).strip(" ")
    suffix = Path(name).suffix or (name if name.startswith(".") and len(name) <= 6 else "")   # '.pdf'
    stem = (name[:-len(suffix)] if suffix else name).strip(" .")[:150] or "Beleg"
    suffix = suffix[:10]
    return stem + suffix


def unique_path(folder: Path, name: str) -> Path:
    base = Path(safe_name(name))
    p, k = folder / base.name, 2
    while p.exists():
        p = folder / f"{base.stem} ({k}){base.suffix}"
        k += 1
    return p


def keep_once(p: Path) -> Path:
    """Gleiche Datei schon im Ordner (derselbe Anhang zweimal gezogen)? Dann die neue wieder loeschen und die
    vorhandene nehmen - sonst laege derselbe Beleg doppelt im Eingang (und in der Liste)."""
    try:
        data = p.read_bytes()
        stem = re.sub(r" \(\d+\)$", "", p.stem)
        for q in p.parent.glob(f"{glob_escape(stem)}*{glob_escape(p.suffix)}"):
            if q != p and q.is_file() and q.stat().st_size == len(data) and q.read_bytes() == data:
                p.unlink()
                return q
    except OSError:
        pass
    return p


def glob_escape(text: str) -> str:
    import glob
    return glob.escape(text)


def target_dir(input_dir: str | Path | None) -> Path:
    """Wohin die Dateien aus Mails kommen: in den Eingang (sonst Datenordner\\Aus Mail)."""
    if input_dir:
        d = Path(input_dir)
        if d.is_dir():
            return d
    from app.settings import data_dir
    d = data_dir() / "Aus Mail"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_first(mime, folder: Path, wanted: list[str]) -> list[Path]:
    """Inhalt der ersten virtuellen Datei speichern (mehr gibt Qt nicht her). [] wenn nichts kam."""
    if not wanted:
        return []
    try:
        data = bytes(mime.data(qt_format(CONTENTS)))
    except Exception:
        data = b""
    if not data:
        return []
    p = unique_path(folder, wanted[0])
    p.write_bytes(data)
    return [keep_once(p)]


# ------------------------------------------------------------ uebrige ueber Outlook
def _outlook():
    """Laufendes Outlook (klassisch) oder None - startet es nicht."""
    try:
        import win32com.client
        return win32com.client.GetActiveObject("Outlook.Application")
    except Exception:
        return None


def _items(seq) -> list:
    out = []
    try:
        for k in range(1, int(seq.Count) + 1):
            out.append(seq.Item(k))
    except Exception:
        pass
    return out


def _mail_name(item) -> str:
    try:
        subj = str(item.Subject or "").strip()
    except Exception:
        subj = ""
    return safe_name((subj or "Mail") + ".msg")


def save_from_outlook(wanted: list[str], folder: Path, outlook=None) -> tuple[list[Path], list[str]]:
    """Gezogene Mails/Anhaenge ueber Outlook speichern. Liefert (gespeichert, nicht gefunden).

    Mails ('.msg'): die in Outlook markierten Mails (so viele, wie gezogen wurden) als .msg. Anhaenge: aus der
    geoeffneten Mail und den markierten Mails, gleicher Dateiname."""
    outlook = outlook or _outlook()
    if outlook is None or not wanted:
        return [], list(wanted)
    saved: list[Path] = []
    left = list(wanted)
    mails = [n for n in left if n.lower().endswith(".msg")]
    files = [n for n in left if not n.lower().endswith(".msg")]
    selection, current = [], []
    try:
        selection = _items(outlook.ActiveExplorer().Selection)
    except Exception:
        selection = []
    try:
        insp = outlook.ActiveInspector()
        if insp is not None:
            current = [insp.CurrentItem]
    except Exception:
        current = []
    if mails:
        pool = [it for it in selection if hasattr(it, "SaveAs")]
        for name in list(mails):
            # zuerst die Mail mit passendem Betreff, sonst die naechste markierte
            hit = next((it for it in pool if _mail_name(it).lower() == safe_name(name).lower()), None) or \
                (pool[0] if pool else None)
            if hit is None:
                continue
            pool.remove(hit)
            p = unique_path(folder, name)
            try:
                hit.SaveAs(str(p), 3)                     # olMSG
                saved.append(keep_once(p))
                left.remove(name)
            except Exception:
                pass
    if files:
        atts = []
        for it in current + selection:
            try:
                atts += _items(it.Attachments)
            except Exception:
                pass
        for name in list(files):
            att = next((a for a in atts if str(getattr(a, "FileName", "")).lower() == name.lower()), None)
            if att is None:
                continue
            atts.remove(att)
            p = unique_path(folder, name)
            try:
                att.SaveAsFile(str(p))
                saved.append(keep_once(p))
                left.remove(name)
            except Exception:
                pass
    return saved, left
