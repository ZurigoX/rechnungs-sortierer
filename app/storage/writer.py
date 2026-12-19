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
import os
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
    def __init__(self, root: str | Path | None = None, local=None, settings=None, words_for=None,
                 ocr: bool = True):
        self.root = Path(root) if root else None   # Standard-Ablage; file(root=...) fuer andere
        self.local = local                         # Datei -> lokale Kopie (Netzlaufwerk), siehe localcache
        # Durchsuchbar machen (settings.ocr_textebene): Schriften reparieren, Texterkennung als Textebene.
        # words_for(quelle, seite) -> schon erkannte Woerter (Sitzung) oder None (dann hier erkennen, wenn ocr)
        self.settings, self.words_for, self.ocr = settings, words_for, ocr
        self.release = None                        # (datei) -> eigene offene Dateien freigeben (Vorschau)
        self.postprocess = None                    # fn(pymupdf.Document) vor dem Speichern (Bezahlt-Stempel)
        self.pages_path = None                     # fn(Quelle) -> PDF mit den Seiten (gedreht); sonst read_path
        self.searchable: dict = {"schriften": 0, "seiten": 0}
        # mit Mikrosekunden: zwei Ablagen in derselben Sekunde bekommen je ein eigenes Protokoll
        # (sonst nimmt 'Rueckgaengig' beide zusammen zurueck)
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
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
                        if row.get("Aktion") in ("abgelegt", "teil"):
                            done[key] = row.get("Ziel", "")
                        elif row.get("Aktion") == "rueckgaengig":
                            done.pop(key, None)
            except (OSError, csv.Error):
                continue
        return done

    def _sha_of(self, source: Path) -> str:
        if source not in self._source_sha:
            self._source_sha[source] = file_sha256(self.read_path(source))
        return self._source_sha[source]

    def page_path(self, source: Path) -> Path:
        """Datei, aus der die Seiten kommen (quer gescannte Seiten: gedrehte Kopie)."""
        return Path(self.pages_path(Path(source))) if self.pages_path else self.read_path(source)

    def read_path(self, source: Path) -> Path:
        """Zum Lesen: lokale Kopie (Netzlaufwerk), sonst das Original. Protokolliert wird das Original."""
        return self.local(Path(source)) if self.local else Path(source)

    # ------------------------------------------------------------ ablegen
    def file(self, source: Path, page_from: int, page_to: int, folder: list[str], filename: str,
             root: str | Path | None = None) -> WriteResult:
        """Seiten page_from..page_to (1-basiert) von source nach root/folder/filename schreiben.

        root: Ablage dieses Dokuments (z. B. des Empfaengers); fehlt er, gilt die Standard-Ablage.
        Fehlende Ordner (auch die Ablage selbst) werden angelegt.
        """
        from app.formats import keeps_original
        if keeps_original(source):
            return self.file_original(Path(source), folder, filename, root)
        base = Path(root) if root else self.root
        if base is None:
            return WriteResult("Fehler", None, "keine Ablage fuer dieses Dokument eingestellt")
        src_sha = self._sha_of(source)
        pages = f"{page_from}-{page_to}"
        prev = self._done.get((src_sha, pages))
        if prev and Path(prev).exists():
            return WriteResult("bereits abgelegt", Path(prev), "gleiche Seiten dieser Datei schon abgelegt")
        target_dir = base.joinpath(*folder)
        dup = find_duplicate(self.read_path(source), page_from, page_to, target_dir, filename)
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
            src = pymupdf.open(str(self.page_path(source)))
            try:
                out = pymupdf.open()
                out.insert_pdf(src, from_page=page_from - 1, to_page=page_to - 1)
                self._make_searchable(out, [(Path(source), n) for n in range(page_from, page_to + 1)])
                if self.postprocess:
                    self.postprocess(out)          # vor dem Speichern: Pruefsumme im Protokoll stimmt
                out.save(str(target), garbage=3, deflate=True)
                out.close()
            finally:
                src.close()
        except Exception as e:  # Schreibfehler, gesperrte Datei, ...
            return WriteResult("Fehler", None, f"{type(e).__name__}: {e}")
        self._log("abgelegt", source, src_sha, pages, target, _sha(target))
        self._done[(src_sha, pages)] = str(target)
        return WriteResult("abgelegt", target)

    def file_parts(self, parts: list[tuple[Path, int, int]], folder: list[str], filename: str,
                   root: str | Path | None = None) -> WriteResult:
        """Ein Dokument aus mehreren Teilen (auch aus verschiedenen Scan-Dateien) zusammensetzen.

        parts: [(Datei, von, bis), ...] in der gewuenschten Reihenfolge.
        Protokoll: erster Teil als "abgelegt", weitere als "teil" mit demselben Ziel.
        """
        if len(parts) == 1:
            src, a, b = parts[0]
            return self.file(Path(src), a, b, folder, filename, root)
        from app.formats import keeps_original
        if any(keeps_original(p[0]) for p in parts):
            return WriteResult("Fehler", None, "Originale (Mail, Office, Bild) lassen sich nicht zusammensetzen")
        base = Path(root) if root else self.root
        if base is None:
            return WriteResult("Fehler", None, "keine Ablage fuer dieses Dokument eingestellt")
        keys = [(self._sha_of(Path(src)), f"{a}-{b}") for src, a, b in parts]
        prev = {self._done.get(k) for k in keys}
        if len(prev) == 1 and None not in prev and Path(next(iter(prev))).exists():
            return WriteResult("bereits abgelegt", Path(next(iter(prev))), "alle Teile schon abgelegt")
        target_dir = base.joinpath(*folder)
        first_src, first_sha = Path(parts[0][0]), keys[0][0]
        chain = [base] + [base.joinpath(*folder[:i + 1]) for i in range(len(folder))]
        created = [d for d in chain if not d.exists()]
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            for d in created:
                self._log("ordner angelegt", first_src, first_sha, keys[0][1], d, "")
            target = _free_name(target_dir / filename)
            out = pymupdf.open()
            for src, a, b in parts:
                with pymupdf.open(str(self.page_path(Path(src)))) as doc:
                    out.insert_pdf(doc, from_page=a - 1, to_page=b - 1)
            self._make_searchable(out, [(Path(src), n) for src, a, b in parts for n in range(a, b + 1)])
            if self.postprocess:
                self.postprocess(out)
            out.save(str(target), garbage=3, deflate=True)
            out.close()
        except Exception as e:
            return WriteResult("Fehler", None, f"{type(e).__name__}: {e}")
        tsha = _sha(target)
        for i, ((src, a, b), key) in enumerate(zip(parts, keys)):
            self._log("abgelegt" if i == 0 else "teil", Path(src), key[0], key[1], target, tsha)
            self._done[key] = str(target)
        return WriteResult("abgelegt", target)

    def file_original(self, source: Path, folder: list[str], filename: str,
                      root: str | Path | None = None) -> WriteResult:
        """Ganze Datei unveraendert (Mail, Office, Text, Bild) unter dem neuen Namen ablegen."""
        base = Path(root) if root else self.root
        if base is None:
            return WriteResult("Fehler", None, "keine Ablage fuer dieses Dokument eingestellt")
        src_sha = self._sha_of(source)
        pages = "datei"
        prev = self._done.get((src_sha, pages))
        if prev and Path(prev).exists():
            return WriteResult("bereits abgelegt", Path(prev), "diese Datei wurde schon abgelegt")
        target_dir = base.joinpath(*folder)
        if target_dir.is_dir():                       # gleicher Inhalt unter gleichem Namen schon da?
            stem = re.sub(r"_\d+$", "", Path(filename).stem).lower()
            for p in target_dir.glob("*" + Path(filename).suffix):
                if re.sub(r"_\d+$", "", p.stem).lower() == stem and _sha(p) == src_sha:
                    self._log("duplikat", source, src_sha, pages, p, "")
                    return WriteResult("Duplikat", p, "gleiche Datei liegt schon in der Ablage")
        chain = [base] + [base.joinpath(*folder[:i + 1]) for i in range(len(folder))]
        created = [d for d in chain if not d.exists()]
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            for d in created:
                self._log("ordner angelegt", source, src_sha, pages, d, "")
            target = _free_name(target_dir / filename)
            shutil.copy2(str(self.read_path(source)), str(target))
        except Exception as e:
            return WriteResult("Fehler", None, f"{type(e).__name__}: {e}")
        self._log("abgelegt", source, src_sha, pages, target, _sha(target))
        self._done[(src_sha, pages)] = str(target)
        return WriteResult("abgelegt", target)

    def _make_searchable(self, out, pages: list[tuple[Path, int]]) -> None:
        """Ausgabedatei mit lesbarem Text: kaputte Schrift-Tabellen und OCR-Text (unsichtbar) ergaenzen."""
        if self.settings is None or not getattr(self.settings, "ocr_textebene", True):
            return
        from app.pdf.textlayer import make_searchable

        def words(i):
            if not self.words_for or i >= len(pages):
                return None
            try:
                return self.words_for(*pages[i])
            except Exception:
                return None
        try:
            r = make_searchable(out, self.settings, words, ocr=self.ocr)
        except Exception:                   # Ablegen nie wegen der Textebene scheitern lassen
            return
        for k in self.searchable:
            self.searchable[k] += r.get(k, 0)

    def copy_tax(self, filed: Path, target_dir: Path, source: Path, pages: str, action: str = "steuerkopie",
                 label: str = "Steuerordner") -> WriteResult:
        """Abgelegtes Dokument zusaetzlich in den Steuerordner (bzw. an den zweiten Ort: action='kopie')
        kopieren (protokolliert: Rueckgaengig loescht es).

        Liegt dort schon dieselbe Datei (gleicher Inhalt), wird nichts kopiert."""
        try:
            src_sha = self._sha_of(source)
            fsha = _sha(filed)
            same = target_dir / filed.name
            if same.exists() and _sha(same) == fsha:
                return WriteResult("bereits abgelegt", same, f"liegt schon im {label}" if label == "Steuerordner"
                                   else f"liegt schon am {label}")
            chain = [target_dir, *target_dir.parents]
            created = [d for d in reversed(chain) if not d.exists()]
            target_dir.mkdir(parents=True, exist_ok=True)
            for d in created:
                self._log("ordner angelegt", source, src_sha, pages, d, "")
            target = _free_name(target_dir / filed.name)
            shutil.copy2(str(filed), str(target))
        except Exception as e:
            return WriteResult("Fehler", None, f"{label}: {type(e).__name__}: {e}")
        self._log(action, source, src_sha, pages, target, _sha(target))
        return WriteResult("abgelegt", target)

    def write_metadata(self, pdf: Path, source: Path, pages: str, **kw) -> Path | None:
        """XML mit den Angaben neben das abgelegte PDF schreiben und protokollieren (Rueckgaengig loescht sie)."""
        from app.storage.metadata import write_xml
        try:
            path = write_xml(pdf, **kw)
        except OSError:
            return None
        self._log("metadaten", source, self._sha_of(source), pages, path, _sha(path))
        return path

    # ------------------------------------------------------------ Original archivieren
    RETRY_DELAYS = (0.3, 1.0, 2.0)

    def _move_retry(self, source: Path, target: Path) -> None:
        """Verschieben; ist die Datei kurz gesperrt (eigene Vorschau, Virenscanner, Windows-Suche), die
        eigenen Dateien freigeben und nach kurzer Pause nochmals versuchen."""
        import gc
        import time
        for delay in (0.0, *self.RETRY_DELAYS):
            if delay:
                if self.release:
                    try:
                        self.release(source)
                    except Exception:
                        pass
                gc.collect()
                time.sleep(delay)
            try:
                shutil.move(str(source), str(target))
                return
            except OSError as e:
                if not _is_locked(e) or delay == self.RETRY_DELAYS[-1]:
                    raise
    def archive(self, source: Path, archive_root: Path) -> WriteResult:
        """Original nach archive_root/<Jahr-Monat>/ verschieben (nie ueberschreiben)."""
        try:
            src_sha = self._sha_of(source)
            target_dir = Path(archive_root) / datetime.now().strftime("%Y-%m")
            target_dir.mkdir(parents=True, exist_ok=True)
            target = _free_name(target_dir / source.name)
            self._move_retry(source, target)
        except OSError as e:
            if _is_locked(e):
                return WriteResult("Fehler", None, "Original ist in einem anderen Programm geoeffnet - "
                                                   "bleibt im Eingang (schliessen und spaeter nochmals ablegen)")
            return WriteResult("Fehler", None, f"Archivieren: {type(e).__name__}: {e}")
        except Exception as e:
            return WriteResult("Fehler", None, f"Archivieren: {type(e).__name__}: {e}")
        self._log("archiviert", source, src_sha, "", target, src_sha)
        return WriteResult("archiviert", target)

    def remove_pages(self, archived: Path, pages: list[int], ref: str) -> WriteResult:
        """Geloeschte Seiten (1-basiert) aus dem archivierten Original nehmen und daneben als eigene PDF
        '<Name>__geloescht_S3+5__zu_<Dokument>.pdf' ablegen (mit Vermerk, zu welchem Dokument sie gehoerten).
        Rueckgaengig (undo) setzt die Seiten wieder an ihre alte Stelle."""
        import pymupdf as fitz
        archived = Path(archived)
        try:
            src = fitz.open(archived)
        except Exception as e:
            return WriteResult("Fehler", None, f"Seiten loeschen: {type(e).__name__}: {e}")
        try:
            n = len(src)
            pages = sorted({p for p in pages if 1 <= p <= n})
            if not pages or len(pages) >= n:
                return WriteResult("uebersprungen", None, "keine (oder alle) Seiten zu loeschen")
            nums = "+".join(str(p) for p in pages)
            safe_ref = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", ref or "")[:80].strip(" ._") or "Dokument"
            out_path = _free_name(archived.with_name(f"{archived.stem}__geloescht_S{nums}__zu_{safe_ref}.pdf"))
            gone = fitz.open()
            for p in pages:
                gone.insert_pdf(src, from_page=p - 1, to_page=p - 1)
            gone.set_metadata({"title": f"Gelöschte Seiten {', '.join(map(str, pages))} aus {archived.name}",
                               "subject": f"Gehörten zu Dokument: {ref}",
                               "keywords": f"geloescht; original={archived.name}; seiten={nums}; dokument={ref}",
                               "creator": "Rechnungs-Sortierer"})
            gone.save(out_path, garbage=3, deflate=True)
            gone.close()
            keep = [i for i in range(n) if i + 1 not in pages]
            src.select(keep)
            tmp = archived.with_name(archived.name + ".tmp")
            src.save(tmp, garbage=3, deflate=True)
        except Exception as e:
            return WriteResult("Fehler", None, f"Seiten loeschen: {type(e).__name__}: {e}")
        finally:
            src.close()
        os.replace(tmp, archived)
        self._log("seiten geloescht", archived, "", nums, out_path, _sha(out_path))
        return WriteResult("abgelegt", out_path, f"Seiten {nums} gelöscht (archiviert als {out_path.name})")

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
    from app.pdf.reader import decode_pua
    text = decode_pua(" ".join(doc[i].get_text() for i in range(first, last + 1)))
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
            # Scan ohne Text: gleicher Name und gleiche Seitenzahl genuegen (die Ablage hat evtl. eine Textebene)
            if not new_text or fuzz.ratio(new_text, old_text) >= min_ratio:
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


def _is_locked(e: OSError) -> bool:
    """Datei in einem anderen Programm geoeffnet (Windows: WinError 32/33)."""
    return isinstance(e, PermissionError) or getattr(e, "winerror", None) in (32, 33)


def _attempt(op, path: Path, ask, msgs: list[str]) -> bool:
    """op() ausfuehren; ist die Datei geoeffnet, fragen: nochmals versuchen oder ueberspringen."""
    while True:
        try:
            op()
            return True
        except OSError as e:
            if not _is_locked(e):
                msgs.append(f"FEHLER bei {path}: {type(e).__name__}: {e}")
                return False
            if ask and ask("gesperrt", path) == "w":
                continue
            msgs.append(f"UEBERSPRUNGEN (in einem anderen Programm geoeffnet): {path}")
            return False


def _reinsert_pages(archived: Path, gone: Path, pages: list[int]) -> None:
    """Gegenstueck zu Writer.remove_pages: Seiten aus 'gone' an ihre alten Nummern zurueck."""
    import pymupdf as fitz
    with fitz.open(archived) as rest, fitz.open(gone) as g:
        total = len(rest) + len(g)
        out = fitz.open()
        r = k = 0
        for no in range(1, total + 1):
            if no in pages and k < len(g):
                out.insert_pdf(g, from_page=k, to_page=k)
                k += 1
            else:
                out.insert_pdf(rest, from_page=r, to_page=r)
                r += 1
        tmp = archived.with_name(archived.name + ".tmp")
        out.save(tmp, garbage=3, deflate=True)
        out.close()
    os.replace(tmp, archived)


def undo(protocol: Path, ask=None) -> list[str]:
    """Einen Ablage-Lauf rueckgaengig machen. Liefert Meldungen.

    ask(art, pfad) -> Antwort, fuer Rueckfragen:
      art "gesperrt":   Datei ist geoeffnet -> "w" = nochmals versuchen, sonst ueberspringen
      art "veraendert": Datei seit dem Ablegen geaendert -> "j" = trotzdem loeschen, sonst behalten
    Ohne ask: geoeffnete Dateien ueberspringen, veraenderte behalten.
    Jeder erledigte Schritt wird sofort ins Protokoll geschrieben; ein zweiter Aufruf macht den Rest.
    """
    msgs: list[str] = []
    with open(protocol, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    done = {(r["Quelle"], r["Ziel"], r["Seiten"]) for r in rows if r["Aktion"] == "rueckgaengig"}
    rows = [r for r in rows if r["Aktion"] != "rueckgaengig"]

    def mark(row: dict) -> None:
        with open(protocol, "a", encoding="utf-8", newline="") as fh:
            csv.DictWriter(fh, fieldnames=PROTOCOL_COLUMNS, delimiter=";").writerow(
                {**row, "Zeit": datetime.now().isoformat(timespec="seconds"), "Aktion": "rueckgaengig"})
        done.add((row["Quelle"], row["Ziel"], row["Seiten"]))

    def pending(row: dict) -> bool:
        return (row["Quelle"], row["Ziel"], row["Seiten"]) not in done

    skipped = 0
    for row in reversed(rows):                       # geloeschte Seiten wieder ins archivierte Original
        if row["Aktion"] != "seiten geloescht" or not pending(row):
            continue
        arch, gone = Path(row["Quelle"]), Path(row["Ziel"])
        try:
            _reinsert_pages(arch, gone, [int(x) for x in row["Seiten"].split("+") if x])
            gone.unlink()
            msgs.append(f"Seiten {row['Seiten']} wieder in {arch.name}")
            mark(row)
        except Exception as e:
            msgs.append(f"Seiten {row['Seiten']} nicht zurückgesetzt ({type(e).__name__}: {e}); liegen in {gone}")
    for row in reversed(rows):                       # Originale zuerst zurueckholen
        if row["Aktion"] != "archiviert" or not pending(row):
            continue
        arch, orig = Path(row["Ziel"]), Path(row["Quelle"])
        if orig.exists():
            msgs.append(f"Original liegt schon wieder am alten Ort: {orig}")
        elif not arch.exists():
            msgs.append(f"archiviertes Original fehlt: {arch}")
        else:
            orig.parent.mkdir(parents=True, exist_ok=True)
            if _attempt(lambda: shutil.move(str(arch), str(orig)), arch, ask, msgs):
                msgs.append(f"Original zurueck: {orig}")
                mark(row)
            else:
                skipped += 1
    folders = []
    for row in rows:
        if row["Aktion"] == "ordner angelegt":
            folders.append(Path(row["Ziel"]))
        elif row["Aktion"] in ("abgelegt", "metadaten", "steuerkopie", "kopie") and pending(row):
            t = Path(row["Ziel"])
            if not t.exists():
                msgs.append(f"fehlt bereits: {t}")
                continue
            try:
                changed = _sha(t) != row["Ziel SHA256"]
            except OSError as e:
                if not _is_locked(e):
                    raise
                changed = False                      # Lesen gesperrt: beim Loeschen nochmals fragen
            if changed and not (ask and ask("veraendert", t) == "j"):
                msgs.append(f"NICHT geloescht (seither veraendert): {t}")
                continue
            if _attempt(t.unlink, t, ask, msgs):
                msgs.append(f"geloescht: {t}")
                mark(row)
                for part in rows:            # weitere Teile desselben zusammengesetzten Dokuments
                    if part["Aktion"] == "teil" and part["Ziel"] == row["Ziel"] and pending(part):
                        mark(part)
            else:
                skipped += 1
    for d in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()                  # nur, wenn leer
            msgs.append(f"Ordner entfernt: {d}")
        except OSError:
            pass
    if skipped:
        msgs.append(f"UNVOLLSTAENDIG: {skipped} Datei(en) uebersprungen. Programme schliessen und denselben "
                    f"Befehl nochmals ausfuehren - der Rest wird dann nachgeholt.")
    return msgs


def target_path(root: Path, folder: list[str], filename: str) -> Path:
    return root.joinpath(*folder, *PureWindowsPath(filename).parts)
