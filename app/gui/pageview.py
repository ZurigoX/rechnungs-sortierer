"""Seitenvorschau: alle Seiten untereinander, mit dem Mausrad scrollbar - auch ueber das Ende eines
Dokuments hinaus ins naechste (Balken mit Dokument-Nummer und Datei dazwischen). So sieht man, ob die
letzte Seite eines Scans und die erste des naechsten zusammengehoeren.

- Strg + Mausrad zoomt, 'Breite' passt an die Fensterbreite an.
- Hoch- und Querformat gemischt: alle Seiten erscheinen gleich breit (Querformat wird verkleinert,
  kleinere Seiten wie A5 werden mittig gezeigt) - so springt die Breite beim Blaettern nicht.
- Seiten werden erst gezeichnet, wenn sie in die Naehe des sichtbaren Bereichs kommen (grosse Scans).
- Aktuelle Seite = die Seite in der Mitte des sichtbaren Bereichs (Signal currentPageChanged).
- Modi: 'none' (scrollen/ziehen), 'area' (Tabellenbereich aufziehen), 'columns' (Spaltengrenzen),
  'pick' (Bereich fuer einen Feldwert markieren).
- Spaltenlinien (rot) lassen sich immer direkt bearbeiten, wenn die Positionen angezeigt werden:
  Linie ziehen = verschieben (rastet in die Luecke zwischen Woertern ein, Umschalt = frei),
  Doppelklick in den Bereich = neue Linie, Linie aus dem Bereich ziehen oder Rechtsklick = loeschen. Koordinaten nach aussen immer in PDF-Punkten der
  jeweiligen Seite.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QGraphicsLineItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView, QMenu, QToolTip)

SCALE = 2.0          # Bildpunkte je PDF-Punkt (144 dpi)
GRAB = 6             # Bildschirm-Pixel, in denen eine Spaltenlinie gefasst wird
GAP = 16             # Abstand zwischen den Seiten (Szenen-Punkte)
BANNER = 120         # Hoehe des Balkens vor jedem Dokument


def render_page(pdf: Path, page_no: int) -> QPixmap:
    with pymupdf.open(str(pdf)) as doc:
        pix = doc[page_no - 1].get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(img)


_SIZES: dict[tuple[Path, int], tuple[float, float]] = {}


def page_size(pdf: Path, page_no: int) -> tuple[float, float]:
    """Seitengroesse in PDF-Punkten (zwischengespeichert; eine Datei wird nur einmal geoeffnet)."""
    key = (pdf, page_no)
    if key not in _SIZES:
        with pymupdf.open(str(pdf)) as doc:
            for i, page in enumerate(doc, 1):
                _SIZES[(pdf, i)] = (page.rect.width, page.rect.height)
    return _SIZES.get(key, (595.0, 842.0))


class PageView(QGraphicsView):
    areaChanged = Signal(int, tuple)      # Seite (0-basiert im Dokument), (x0, y0, x1, y1)
    boundsChanged = Signal(list)          # [x, ...] der Tabellen-Seite
    picked = Signal(int, tuple)           # Seite, Bereich fuer einen Feldwert
    tableClicked = Signal(int)            # Klick in eine andere Tabelle der Seite (Index)
    currentPageChanged = Signal(int)
    contextRequested = Signal(str, int, object)   # 'seite' (Seite) oder 'balken' (Dokument), Index, Bildschirmpunkt

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QColor("#7a7f87"))
        self.image_provider = None        # (pdf, seite) -> QImage
        self.path_mapper = None           # pdf -> lokale Kopie (Netzlaufwerk)
        self.pages: list[tuple[Path, int]] = []
        self._offs: list[float] = []      # y-Anfang jeder Seite in der Szene
        self._sizes: list[tuple[float, float]] = []
        self._x: list[float] = []         # linker Rand jeder Seite in der Szene
        self._f: list[float] = []         # Verkleinerung je Seite (Querformat)
        self._items: list = []            # Pixmap-Item je Seite (oder None = noch nicht gezeichnet)
        self.groups: list[tuple[int, str, str]] = []   # (erste Seite, Text, Farbe) je Dokument
        self._banner_y: list[tuple[float, int]] = []  # (y, Dokument) der Balken
        self._fit = True
        self.current = 0
        self.mode = "none"
        self.area: tuple | None = None
        self.bounds: list[float] = []
        self.table_page = 0
        self.show_table = False
        self._overlay: list = []
        self._drag_start: QPointF | None = None
        self._drag_page = 0
        self._drag_line: int | None = None
        self._drag_out = False
        self._pick_item = None
        self._drag_moved = False
        self.snap = None                  # (x, Bereich) -> x in einer Wortluecke (Spaltenlinien einrasten)
        self.viewport().setMouseTracking(True)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

    # ------------------------------------------------------------ Seiten
    def set_pages(self, pages: list[tuple[Path, int]], start: int = 0,
                  groups: list[tuple[int, str, str]] | None = None) -> None:
        """Seiten anzeigen. groups: je Dokument (erste Seite, Balkentext, Farbe) - Balken vor dem Dokument."""
        self.scene().clear()
        self._overlay, self._items, self._pick_item = [], [], None
        self.pages = list(pages)
        self.groups = list(groups or [])
        starts = {g[0]: g for g in self.groups}
        self._offs, self._sizes, self._banner_y = [], [], []
        self._x, self._f = [], []          # je Seite: linker Rand in der Szene, Verkleinerung (Querformat)
        sizes = [page_size(self.path_mapper(pdf) if self.path_mapper else pdf, no) for pdf, no in self.pages]
        portrait = [w for w, h in sizes if w <= h * 1.05]
        target = max(portrait) if portrait else max((w for w, _ in sizes), default=595.0)
        wmax = target * SCALE
        y = 0.0
        for k, (w, h) in enumerate(sizes):
            f = min(1.0, target / w) if w else 1.0        # breiter als Hochformat: verkleinern
            sw, sh = w * SCALE * f, h * SCALE * f
            x = (wmax - sw) / 2                            # schmalere Seiten mittig
            if k in starts:
                self._banner_y.append((y, self.groups.index(starts[k])))
                y += BANNER
            self._offs.append(y)
            self._x.append(x)
            self._f.append(f)
            self._sizes.append((sw, sh))
            bg = self.scene().addRect(QRectF(x, y, sw, sh), QPen(Qt.PenStyle.NoPen), QColor("white"))
            bg.setZValue(-1)
            self._items.append(None)
            y += sh + GAP
        font = QFont()
        font.setPointSize(40)
        font.setBold(True)
        for by, gi in self._banner_y:
            _, text, color = self.groups[gi]
            bar = self.scene().addRect(QRectF(0, by + 10, wmax, BANNER - 24), QPen(Qt.PenStyle.NoPen),
                                       QColor(color))
            bar.setZValue(-1)
            from PySide6.QtGui import QFontMetricsF
            text = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideMiddle, wmax - 48)
            t = QGraphicsSimpleTextItem(text)          # zu lang: in der Mitte gekuerzt, nicht abgeschnitten
            t.setToolTip(self.groups[gi][1])
            t.setFont(font)
            t.setBrush(QColor("#ffffff"))
            t.setPos(24, by + 10 + (BANNER - 24 - t.boundingRect().height()) / 2)
            self.scene().addItem(t)
        self.scene().setSceneRect(QRectF(-GAP, -GAP, wmax + 2 * GAP, max(y, 1) + GAP))
        self.current = -1
        if self._fit:
            self.fit_width()
        self.goto(start)
        self._draw_overlay()

    def set_page(self, pdf: Path | None, page_no: int = 1) -> None:
        """Eine einzelne Seite (bzw. nichts) anzeigen."""
        self.set_pages([] if pdf is None else [(pdf, page_no)])

    def _render(self, k: int) -> None:
        if k < 0 or k >= len(self.pages) or self._items[k] is not None:
            return
        pdf, no = self.pages[k]
        img = self.image_provider(pdf, no) if self.image_provider else None
        if img is not None:
            pix = QPixmap.fromImage(img)
        else:
            pix = render_page(self.path_mapper(pdf) if self.path_mapper else pdf, no)
        it = self.scene().addPixmap(pix)
        it.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        if pix.width():
            it.setScale(self._sizes[k][0] / pix.width())   # Querformat verkleinert, gleiche Breite
        it.setPos(self._x[k], self._offs[k])
        it.setZValue(0)
        self._items[k] = it

    def _visible_pages(self) -> list[int]:
        r = self.mapToScene(self.viewport().rect()).boundingRect()
        return [k for k in range(len(self.pages))
                if self._offs[k] < r.bottom() and self._offs[k] + self._sizes[k][1] > r.top()]

    def _scrolled(self, *_):
        if not self.pages:
            return
        vis = self._visible_pages()
        for k in set(vis) | {min(vis, default=0) - 1, max(vis, default=0) + 1}:
            self._render(k)                    # sichtbare Seiten plus je eine davor/danach
        center = self.mapToScene(self.viewport().rect().center()).y()
        cur = max((k for k in range(len(self.pages)) if self._offs[k] <= center), default=0)
        if cur != self.current:
            self.current = cur
            self.currentPageChanged.emit(cur)

    def goto(self, k: int, banner: bool = False) -> None:
        """Zur Seite k scrollen (oberer Rand sichtbar; banner=True: Dokument-Balken davor auch)."""
        if not self.pages:
            self.current = 0
            return
        k = max(0, min(k, len(self.pages) - 1))
        self._render(k)
        top = self.mapToScene(0, 0).y()
        target = self._offs[k] - 4 - (BANNER if banner and any(g[0] == k for g in self.groups) else 0)
        bar = self.verticalScrollBar()
        scale = self.transform().m22()
        bar.setValue(int(bar.value() + (target - top) * scale))
        self._scrolled()
        if self.current != k:                  # kurze letzte Seite: Mitte liegt noch auf der vorherigen
            self.current = k
            self.currentPageChanged.emit(k)

    def fit_width(self) -> None:
        if not self.pages:
            return
        self._fit = True
        cur = self.current if self.current >= 0 else 0
        wmax = max(w for w, _ in self._sizes) + 2 * GAP
        avail = max(self.viewport().width() - 4, 50)
        self.resetTransform()
        self.scale(avail / wmax, avail / wmax)
        self.goto(cur)

    def zoom(self, factor: float) -> None:
        self._fit = False
        self.scale(factor, factor)
        self._scrolled()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._fit:
            self.fit_width()
        else:
            self._scrolled()

    def wheelEvent(self, e) -> None:
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)              # normales Scrollen durch alle Seiten

    # ------------------------------------------------------------ Koordinaten
    def _page_at(self, scene_y: float) -> int:
        return max((k for k in range(len(self.pages)) if self._offs[k] <= scene_y), default=0)

    def _to_page(self, e, page: int | None = None) -> tuple[int, QPointF]:
        p = self.mapToScene(e.position().toPoint())
        k = self._page_at(p.y()) if page is None else page
        off = self._offs[k] if self._offs else 0
        s = self._scale(k)
        x0 = self._x[k] if self._x else 0
        return k, QPointF((p.x() - x0) / s, (p.y() - off) / s)

    def _scale(self, k: int) -> float:
        """Szenen-Einheiten je PDF-Punkt der Seite k."""
        return SCALE * (self._f[k] if 0 <= k < len(self._f) else 1.0)

    def to_scene(self, k: int, x: float, y: float) -> QPointF:
        """PDF-Punkt der Seite k -> Szene."""
        s = self._scale(k)
        return QPointF((self._x[k] if k < len(self._x) else 0) + x * s,
                       (self._offs[k] if k < len(self._offs) else 0) + y * s)

    # ------------------------------------------------------------ Tabelle
    def set_table(self, area: tuple | None, bounds: list[float], visible: bool = True, page: int | None = None,
                  others: list | None = None) -> None:
        """Gewaehlte Tabelle (bearbeitbar) und die uebrigen der Seite (grau, Klick = waehlen)."""
        self.area, self.bounds, self.show_table = area, sorted(bounds), visible
        self.others = list(others or [])
        if page is not None:
            self.table_page = page
        self._draw_overlay()

    def set_mode(self, mode: str) -> None:
        if self._pick_item is not None and self._pick_item.scene():
            self.scene().removeItem(self._pick_item)
        self._pick_item = None
        self.mode = mode
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag if mode == "none"
                         else QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if mode in ("area", "pick") else
                                  Qt.CursorShape.SplitHCursor if mode == "columns" else Qt.CursorShape.OpenHandCursor)

    def _draw_overlay(self) -> None:
        for it in self._overlay:
            if it.scene():
                self.scene().removeItem(it)
        self._overlay = []
        if not (self.show_table and self.pages and self.table_page < len(self.pages)):
            return
        tp = self.table_page
        for i, oa in getattr(self, "others", []):        # weitere Tabellen der Seite: grau gestrichelt
            a, b = self.to_scene(tp, oa[0], oa[1]), self.to_scene(tp, oa[2], oa[3])
            r = QGraphicsRectItem(QRectF(a, b))
            pen = QPen(QColor(110, 110, 110), 2, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            r.setPen(pen)
            r.setBrush(QColor(120, 120, 120, 25))
            r.setZValue(1)
            r.setToolTip(f"Tabelle {i + 1} – klicken zum Bearbeiten")
            self.scene().addItem(r)
            self._overlay.append(r)
            lab = QGraphicsSimpleTextItem(f"Tabelle {i + 1}")
            lab.setBrush(QColor(90, 90, 90))
            lab.setPos(a.x() + 4, a.y() - 28)
            lab.setScale(1.6)
            lab.setZValue(1)
            self.scene().addItem(lab)
            self._overlay.append(lab)
        if not self.area:
            return
        a, b = self.to_scene(tp, self.area[0], self.area[1]), self.to_scene(tp, self.area[2], self.area[3])
        off = 0.0
        x0, y0, x1, y1 = a.x(), a.y(), b.x(), b.y()
        rect = QGraphicsRectItem(QRectF(x0, y0, x1 - x0, y1 - y0))
        pen = QPen(QColor(30, 100, 220), 2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        rect.setPen(pen)
        rect.setBrush(QColor(30, 100, 220, 25))
        rect.setZValue(2)
        self.scene().addItem(rect)
        self._overlay.append(rect)
        lpen = QPen(QColor(220, 40, 40), 2)
        lpen.setCosmetic(True)
        for k, b in enumerate(self.bounds):
            bx = self.to_scene(tp, b, 0).x()
            line = QGraphicsLineItem(bx, y0 + off, bx, y1 + off)
            if k == self._drag_line:                    # gerade gezogene Linie hervorheben
                hpen = QPen(QColor(255, 140, 0), 3)
                hpen.setCosmetic(True)
                line.setPen(hpen)
            else:
                line.setPen(lpen)
            line.setZValue(3)
            self.scene().addItem(line)
            self._overlay.append(line)
            for yy in (y0 + off, y1 + off):            # Griffe oben und unten: man sieht, dass man ziehen kann
                g = QGraphicsRectItem(QRectF(bx - 5, yy - 5, 10, 10))
                g.setPen(QPen(Qt.PenStyle.NoPen))
                g.setBrush(QColor(220, 40, 40))
                g.setZValue(3)
                self.scene().addItem(g)
                self._overlay.append(g)

    def _table_editable(self) -> bool:
        return bool(self.show_table and self.area and self.pages and self.table_page < len(self.pages)
                    and self.mode in ("none", "columns"))

    def _in_table(self, e, margin: float = 8) -> bool:
        """Liegt der Mauszeiger im Tabellenbereich (Seite der Tabelle, kleiner Rand)?"""
        if not self._table_editable():
            return False
        page, p = self._to_page(e, self.table_page)
        x0, y0, x1, y1 = self.area
        m = margin / max(self.transform().m11() * self._scale(self.table_page), 0.01)
        return x0 - m <= p.x() <= x1 + m and y0 - m <= p.y() <= y1 + m

    def _line_at(self, e) -> int | None:
        if not self.area or not self._in_table(e):
            return None
        x = e.position().x()
        best, dist = None, GRAB + 1
        for k, b in enumerate(self.bounds):
            d = abs(self.mapFromScene(self.to_scene(self.table_page, b, 0)).x() - x)
            if d <= GRAB and d < dist:
                best, dist = k, d
        return best

    def _snapped(self, x: float, free: bool = False) -> float:
        if self.snap and not free and self.area:
            try:
                x = self.snap(x, self.area)
            except Exception:
                pass
        return round(min(max(x, self.area[0] + 1), self.area[2] - 1), 1)

    def add_bound(self, x: float, free: bool = False) -> None:
        if not self.area or not (self.area[0] < x < self.area[2]):
            return
        x = self._snapped(x, free)
        if all(abs(x - b) > 2 for b in self.bounds):
            self.bounds = sorted(self.bounds + [x])
            self._draw_overlay()
            self.boundsChanged.emit(list(self.bounds))

    def remove_bound(self, k: int) -> None:
        if 0 <= k < len(self.bounds):
            del self.bounds[k]
            self._draw_overlay()
            self.boundsChanged.emit(list(self.bounds))

    def _table_menu(self, e) -> bool:
        """Rechtsklick in der Tabelle: Linie loeschen oder hier eine neue setzen."""
        if not self._in_table(e):
            return False
        k = self._line_at(e)
        _, p = self._to_page(e, self.table_page)
        m = QMenu(self)
        if k is not None:
            m.addAction("Spaltenlinie löschen", lambda: self.remove_bound(k))
        else:
            m.addAction("Hier Spalte trennen (neue Linie)", lambda: self.add_bound(p.x()))
        m.addSeparator()
        info = m.addAction("Linie ziehen: verschieben · Doppelklick: neue Linie · aus dem Bereich ziehen: löschen")
        info.setEnabled(False)
        m.popup(e.globalPosition().toPoint() if hasattr(e, "globalPosition") else e.globalPos())
        self._last_menu = m
        return True

    def _pick_rect(self, page: int, a: QPointF, b: QPointF) -> None:
        p0 = self.to_scene(page, min(a.x(), b.x()), min(a.y(), b.y()))
        p1 = self.to_scene(page, max(a.x(), b.x()), max(a.y(), b.y()))
        r = QRectF(p0, p1)
        if self._pick_item is None or not self._pick_item.scene():
            self._pick_item = QGraphicsRectItem()
            pen = QPen(QColor(230, 150, 0), 2)
            pen.setCosmetic(True)
            self._pick_item.setPen(pen)
            self._pick_item.setBrush(QColor(255, 200, 0, 60))
            self._pick_item.setZValue(4)
            self.scene().addItem(self._pick_item)
        self._pick_item.setRect(r)

    def _in_table_pos(self, pos) -> bool:
        if not self._table_editable():
            return False
        p = self.mapToScene(pos)
        a = self.to_scene(self.table_page, self.area[0], self.area[1])
        b = self.to_scene(self.table_page, self.area[2], self.area[3])
        return a.x() <= p.x() <= b.x() and a.y() <= p.y() <= b.y()

    def banner_at(self, scene_y: float) -> int | None:
        for by, gi in self._banner_y:
            if by <= scene_y < by + BANNER:
                return gi
        return None

    def contextMenuEvent(self, e) -> None:
        if not self.pages:
            return
        if self._table_editable() and self._in_table_pos(e.pos()):
            return                                      # in mousePressEvent behandelt
        if self.mode != "none":
            return
        p = self.mapToScene(e.pos())
        gi = self.banner_at(p.y())
        if gi is not None:
            self.contextRequested.emit("balken", gi, e.globalPos())
        else:
            self.contextRequested.emit("seite", self._page_at(p.y()), e.globalPos())

    # ------------------------------------------------------------ Maus
    def mousePressEvent(self, e) -> None:
        if not self.pages:
            return super().mousePressEvent(e)
        if self.mode in ("pick", "area") and e.button() == Qt.MouseButton.LeftButton:
            self._drag_page, self._drag_start = self._to_page(e)
            return
        if e.button() == Qt.MouseButton.LeftButton and self.mode == "none" and getattr(self, "others", None) \
                and self.show_table and not self._in_table(e, 0):
            page, p = self._to_page(e)
            if page == self.table_page:
                for i, oa in self.others:              # Klick in eine andere Tabelle: diese bearbeiten
                    if oa[0] <= p.x() <= oa[2] and oa[1] <= p.y() <= oa[3]:
                        self.tableClicked.emit(i)
                        return
        if self._table_editable():
            k = self._line_at(e)
            if e.button() == Qt.MouseButton.RightButton and self._table_menu(e):
                return
            if e.button() == Qt.MouseButton.LeftButton and k is not None:
                self._drag_line, self._drag_moved = k, False     # Linie fassen (auch ohne 'Spalten'-Knopf)
                self._draw_overlay()
                return
            if e.button() == Qt.MouseButton.LeftButton and self.mode == "columns" and self._in_table(e, 0):
                _, p = self._to_page(e, self.table_page)        # Modus 'Spalten': einfacher Klick = neue Linie
                self.add_bound(p.x(), bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if self._table_editable() and e.button() == Qt.MouseButton.LeftButton and self._in_table(e, 0) \
                and self._line_at(e) is None:
            _, p = self._to_page(e, self.table_page)
            self.add_bound(p.x(), bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self.mode in ("pick", "area") and self._drag_start is not None:
            _, p = self._to_page(e, self._drag_page)
            s = self._drag_start
            if self.mode == "pick":
                self._pick_rect(self._drag_page, s, p)
            else:
                self.area = (min(s.x(), p.x()), min(s.y(), p.y()), max(s.x(), p.x()), max(s.y(), p.y()))
                self.table_page, self.show_table = self._drag_page, True
                self._draw_overlay()
            return
        if self._drag_line is not None and self.area:
            _, p = self._to_page(e, self.table_page)
            self._drag_moved = True
            outside = p.x() < self.area[0] - 15 or p.x() > self.area[2] + 15
            self._drag_out = outside
            self.bounds[self._drag_line] = round(min(max(p.x(), self.area[0] - 20), self.area[2] + 20), 1)
            self._draw_overlay()
            self.viewport().setCursor(Qt.CursorShape.ForbiddenCursor if outside else Qt.CursorShape.SplitHCursor)
            return
        if not e.buttons() and self._table_editable():
            on_line = self._line_at(e) is not None
            if on_line:
                self.viewport().setCursor(Qt.CursorShape.SplitHCursor)
                QToolTip.showText(e.globalPosition().toPoint(), "Ziehen = verschieben · aus dem Bereich ziehen "
                                  "oder Rechtsklick = löschen", self)
            else:
                self.viewport().setCursor(Qt.CursorShape.SplitHCursor if self.mode == "columns" else
                                          Qt.CursorShape.OpenHandCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self.mode in ("pick", "area") and self._drag_start is not None:
            _, b = self._to_page(e, self._drag_page)
            a, self._drag_start = self._drag_start, None
            rect = (round(min(a.x(), b.x()), 1), round(min(a.y(), b.y()), 1),
                    round(max(a.x(), b.x()), 1), round(max(a.y(), b.y()), 1))
            if self.mode == "pick":
                self.picked.emit(self._drag_page, rect)
            elif rect[2] - rect[0] > 10 and rect[3] - rect[1] > 5:
                self.areaChanged.emit(self._drag_page, rect)
            return
        if self._drag_line is not None:
            k, self._drag_line = self._drag_line, None
            if getattr(self, "_drag_out", False):
                del self.bounds[k]                      # aus dem Bereich gezogen = loeschen
            elif self._drag_moved:
                free = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.bounds[k] = self._snapped(self.bounds[k], free)
            self._drag_out = False
            self.bounds.sort()
            self._draw_overlay()
            if self._drag_moved:
                self.boundsChanged.emit(list(self.bounds))
            return
        super().mouseReleaseEvent(e)
