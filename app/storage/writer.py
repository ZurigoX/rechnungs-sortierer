"""Dokumente wirklich ablegen: Seitenbereich als eigene PDF in den Zielordner schreiben.

Sicherheitsregeln:
  - Das Original wird nie veraendert oder verschoben (Kopie-Modus).
  - Bestehende Dateien werden nie ueberschrieben (sonst _2, _3, ...).
  - Jede Ablage wird in einem Protokoll festgehalten (data_dir/protokolle/ablage_*.csv).
  - Ein Lauf laesst sich mit undo(protokoll) rueckgaengig machen: es werden nur Dateien geloescht,
    die seither nicht veraendert wurden, und nur leere Ordner, die der Lauf angelegt hat.
  - Wurde derselbe Seitenbereich derselben Quelldatei schon abgelegt (laut frueheren Protokollen,
    Ziel existiert noch), wird er uebersprungen.
"""
from __future__ import annotations

import csv
import re
import hashlib
from dataclasses import dataclass
from datetime import datetime
import shutil
from pathlib import Path, PureWindowsPath

import pymupdf

from app.pdf.reader import file_sha256

PROTOCOL_COLUMNS = ["Zeit", "Aktion", "Quelle", "Quelle SHA256", "Seiten", "Ziel", "Ziel SHA256"]


def protocols_dir() -> Path:
    from app.settings import data_dir
    d = data_dir() / "protokolle"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class WriteResult:
    status: str          # "abgelegt", "bereits abgelegt", "Duplikat", "Fehler"
    path: Path | None
    message: str = ""


class Writer:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root else None   # Standard-Ablage; file(root=...) fuer andere
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.protocol = protocols_dir() / f"ablage_{self.stamp}.csv"
        self._done = self._already_filed()
        self._source_sha: dict[Path, str] = {}
        self._rows: list[dict] = []

    # ------------------------------------------------------------ frueher abgelegt?
    @staticmethod
    def _already_filed() -> dict[tuple[str, str], str]:
        done: dict[tuple[str, str], str] = {}
        for f in sorted(protocols_dir().glob("ablage_*.csv")):
            try:
                with open(f, encoding="utf-8-sig", newline="") as fh:
                    for row in csv.DictReader(fh, delimiter=";"):
                        key = (row.get("Quelle SHA256", ""), row.get("Seiten", ""))
                        if row.get("Aktion") == "abgelegt":
                            done[key] = row.get("Ziel", "")
                        elif row.get("Aktion") == "rueckgaengig":
                            done.pop(key, None)
            except (OSError, csv.Error):
                continue
        return done

    def _sha_of(self, source: Path) -> str:
        if source not in self._source_sha:
            self._source_sha[source] = file_sha256(source)
        return self._source_sha[source]

    # ------------------------------------------------------------ ablegen
    def file(self, source: Path, page_from: int, page_to: int, folder: list[str], filename: str,
             root: str | Path | None = None) -> WriteResult:
        """Seiten page_from..page_to (1-basiert) von source nach root/folder/filename schreiben.

        root: Ablage dieses Dokuments (z. B. des Empfaengers); fehlt er, gilt die Standard-Ablage.
        Fehlende Ordner (auch die Ablage selbst) werden angelegt.
        """
        base = Path(root) if root else self.root
        if base is None:
            return WriteResult("Fehler", None, "keine Ablage fuer dieses Dokument eingestellt")
        src_sha = self._sha_of(source)
        pages = f"{page_from}-{page_to}"
        prev = self._done.get((src_sha, pages))
        if prev and Path(prev).exists():
            return WriteResult("bereits abgelegt", Path(prev), "gleiche Seiten dieser Datei schon abgelegt")
        target_dir = base.joinpath(*folder)
        dup = find_duplicate(source, page_from, page_to, target_dir, filename)
        if dup:
            self._log("duplikat", source, src_sha, pages, dup, "")
            return WriteResult("Duplikat", dup, "gleiches Dokument liegt schon in der Ablage")
        chain = [base] + [base.joinpath(*folder[:i + 1]) for i in range(len(folder))]
        created = [d for d in chain if not d.exists()]
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            for d in created:
                self._log("ordner angelegt", source, src_sha, pages, d, "")
            target = _free_name(target_dir / filename)
            src = pymupdf.open(str(source))
            try:
                out = pymupdf.open()
                out.insert_pdf(src, from_page=page_from - 1, to_page=page_to - 1)
                out.save(str(target), garbage=3, deflate=True)
                out.close()
            finally:
                src.close()
        except Exception as e:  # Schreibfehler, gesperrte Datei, ...
            return WriteResult("Fehler", None, f"{type(e).__name__}: {e}")
        self._log("abgelegt", source, src_sha, pages, target, _sha(target))
        self._done[(src_sha, pages)] = str(target)
        return WriteResult("abgelegt", target)

    # ------------------------------------------------------------ Original archivieren
    def archive(self, source: Path, archive_root: Path) -> WriteResult:
        """Original nach archive_root/<Jahr-Monat>/ verschieben (nie ueberschreiben)."""
        try:
            src_sha = self._sha_of(source)
            target_dir = Path(archive_root) / datetime.now().strftime("%Y-%m")
            target_dir.mkdir(parents=True, exist_ok=True)
            target = _free_name(target_dir / source.name)
            shutil.move(str(source), str(target))
        except Exception as e:
            return WriteResult("Fehler", None, f"Archivieren: {type(e).__name__}: {e}")
        self._log("archiviert", source, src_sha, "", target, src_sha)
        return WriteResult("archiviert", target)

    def _log(self, action: str, source: Path, src_sha: str, pages: str, target: Path, target_sha: str) -> None:
        new = not self.protocol.exists()
        with open(self.protocol, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=PROTOCOL_COLUMNS, delimiter=";")
            if new:
                w.writeheader()
            w.writerow({"Zeit": datetime.now().isoformat(timespec="seconds"), "Aktion": action,
                        "Quelle": str(source), "Quelle SHA256": src_sha, "Seiten": pages,
                        "Ziel": str(target), "Ziel SHA256": target_sha})


def _plain_text(doc, first: int, last: int) -> str:
    text = " ".join(doc[i].get_text() for i in range(first, last + 1))
    return re.sub(r"\s+", " ", text.lower()).strip()[:4000]


def find_duplicate(source: Path, page_from: int, page_to: int, target_dir: Path, filename: str,
                   min_ratio: float = 90.0) -> Path | None:
    """Liegt dasselbe Dokument (gleicher Name ohne _2/_3, gleiche Seitenzahl, fast gleicher Text) schon da?

    Fängt z. B. denselben Brief aus zwei Scan-Versionen ab.
    """
    from rapidfuzz import fuzz
    if not target_dir.is_dir():
        return None
    base = re.sub(r"_\d+$", "", Path(filename).stem).lower()
    same = [p for p in target_dir.glob("*.pdf") if re.sub(r"_\d+$", "", p.stem).lower() == base]
    if not same:
        return None
    n_pages = page_to - page_from + 1
    try:
        with pymupdf.open(str(source)) as src:
            new_text = _plain_text(src, page_from - 1, page_to - 1)
        for p in same:
            with pymupdf.open(str(p)) as old:
                if old.page_count != n_pages:
                    continue
                old_text = _plain_text(old, 0, n_pages - 1)
            if (not new_text and not old_text) or (new_text and fuzz.ratio(new_text, old_text) >= min_ratio):
                return p
    except Exception:
        return None
    return None


def _free_name(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        p = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not p.exists():
            return p
        n += 1


def undo(protocol: Path) -> list[str]:
    """Einen Ablage-Lauf rueckgaengig machen. Liefert Meldungen."""
    msgs: list[str] = []
    with open(protocol, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    folders = []
    undone = []
    for row in reversed(rows):                       # Originale zuerst zurueckholen
        if row["Aktion"] != "archiviert":
            continue
        arch, orig = Path(row["Ziel"]), Path(row["Quelle"])
        if orig.exists():
            msgs.append(f"Original liegt schon wieder am alten Ort: {orig}")
        elif not arch.exists():
            msgs.append(f"archiviertes Original fehlt: {arch}")
        else:
            orig.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(arch), str(orig))
            msgs.append(f"Original zurueck: {orig}")
            undone.append(row)
    for row in rows:
        if row["Aktion"] == "ordner angelegt":
            folders.append(Path(row["Ziel"]))
        elif row["Aktion"] == "abgelegt":
            t = Path(row["Ziel"])
            if not t.exists():
                msgs.append(f"fehlt bereits: {t}")
            elif _sha(t) != row["Ziel SHA256"]:
                msgs.append(f"NICHT geloescht (seither veraendert): {t}")
            else:
                t.unlink()
                msgs.append(f"geloescht: {t}")
                undone.append(row)
    for d in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()                  # nur, wenn leer
            msgs.append(f"Ordner entfernt: {d}")
        except OSError:
            pass
    if undone:
        with open(protocol, "a", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=PROTOCOL_COLUMNS, delimiter=";")
            for row in undone:
                w.writerow({**row, "Zeit": datetime.now().isoformat(timespec="seconds"), "Aktion": "rueckgaengig"})
    return msgs


def target_path(root: Path, folder: list[str], filename: str) -> Path:
    return root.joinpath(*folder, *PureWindowsPath(filename).parts)
