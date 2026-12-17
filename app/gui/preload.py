"""Vorladen im Hintergrund: Seitenbilder (und Woerter fuer Positionen/Markieren) der aktuellen und der
naechsten Dokumente, damit der Wechsel auch bei grossen Dateien sofort geht.

- Bilder werden als QImage in einem eigenen Thread erzeugt (QPixmap nur im Hauptthread).
- Zwischenspeicher mit Obergrenze (zuletzt benutzte Seiten bleiben).
- Jede neue Auswahl ersetzt die Warteschlange: zuerst das aktuelle Dokument, dann die naechsten.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import pymupdf
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from app.gui.pageview import SCALE


class ImageCache:
    """Seitenbilder, zuletzt benutzte zuerst behalten. Thread-sicher."""

    def __init__(self, max_pages: int = 60):
        self.max_pages = max_pages
        self._d: OrderedDict[tuple[Path, int], QImage] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key) -> QImage | None:
        with self._lock:
            img = self._d.get(key)
            if img is not None:
                self._d.move_to_end(key)
            return img

    def put(self, key, img: QImage) -> None:
        with self._lock:
            self._d[key] = img
            self._d.move_to_end(key)
            while len(self._d) > self.max_pages:
                self._d.popitem(last=False)

    def __contains__(self, key) -> bool:
        with self._lock:
            return key in self._d


class DocCache:
    """Offene PDF-Dateien wiederverwenden (das Oeffnen grosser Dateien kostet Zeit). Je Thread eine.

    Die Dateien werden in den Speicher gelesen und von dort geoeffnet: so haelt die Vorschau keine Datei
    offen, und Windows kann das Original beim Archivieren verschieben (sonst "in einem anderen Programm
    geoeffnet").
    """

    def __init__(self, max_docs: int = 6):
        self.max_docs = max_docs
        self._d: OrderedDict[Path, pymupdf.Document] = OrderedDict()

    def get(self, pdf: Path) -> pymupdf.Document:
        doc = self._d.get(pdf)
        if doc is None or doc.is_closed:
            doc = pymupdf.open(stream=Path(pdf).read_bytes(), filetype="pdf")
            self._d[pdf] = doc
        self._d.move_to_end(pdf)
        while len(self._d) > self.max_docs:
            _, old = self._d.popitem(last=False)
            old.close()
        return doc

    def close(self) -> None:
        for d in self._d.values():
            d.close()
        self._d.clear()


def render_image(doc: pymupdf.Document, page_no: int) -> QImage:
    pix = doc[page_no - 1].get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), alpha=False)
    return QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()


class Preloader(QThread):
    """Arbeitet eine Warteschlange von (Art, Datei, Seite) ab; Art = 'bild' oder 'woerter'."""

    done = Signal(str, object, int)          # Art, Datei, Seite

    def __init__(self, cache: ImageCache, words_for=None, path_mapper=None):
        super().__init__()
        self.cache, self.words_for = cache, words_for
        self.path_mapper = path_mapper            # pdf -> lokale Kopie (Netzlaufwerk)
        self._queue: list[tuple[str, Path, int]] = []
        self._cv = threading.Condition()
        self._stop = False
        self._docs = DocCache()
        import atexit
        atexit.register(self._shutdown)          # Programmende ohne haengenden Hintergrund-Thread

    def _shutdown(self) -> None:
        try:
            self.stop()
            self.wait(3000)
        except RuntimeError:                     # Qt-Objekt schon geloescht
            pass

    def schedule(self, tasks: list[tuple[str, Path, int]]) -> None:
        """Warteschlange ersetzen (neue Auswahl = neue Reihenfolge)."""
        with self._cv:
            self._queue = list(tasks)
            self._cv.notify()

    def pending(self) -> int:
        with self._cv:
            return len(self._queue)

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()

    def run(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._stop:
                    self._cv.wait()
                if self._stop:
                    break
                kind, pdf, no = self._queue.pop(0)
            try:
                if kind == "bild":
                    if (pdf, no) in self.cache:
                        continue
                    src = self.path_mapper(pdf) if self.path_mapper else pdf
                    self.cache.put((pdf, no), render_image(self._docs.get(src), no))
                elif kind == "woerter" and self.words_for:
                    self.words_for(pdf, no)
                self.done.emit(kind, pdf, no)
            except Exception:
                continue                     # Vorladen darf nie stoeren; beim Anzeigen wird neu versucht
        self._docs.close()
