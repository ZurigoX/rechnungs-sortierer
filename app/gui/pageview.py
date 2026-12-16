"""Seitenvorschau mit Zoom; im Positionen-Modus Tabellenbereich aufziehen und Spaltengrenzen setzen."""
from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsLineItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

SCALE = 2.0          # Bildpunkte je PDF-Punkt (144 dpi): scharf genug, Koordinaten = PDF-Punkte * SCALE
GRAB = 6             # Bildschirm-Pixel, in denen eine Spaltenlinie gefasst wird


def render_page(pdf: Path, page_no: int) -> QPixmap:
    with pymupdf.open(str(pdf)) as doc:
        pix = doc[page_no - 1].get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(img)


class PageView(QGraphicsView):
    """Zeigt eine Seite. mode: 'none' | 'area' (Rechteck ziehen) | 'columns' (Linien setzen/ziehen)."""

    areaChanged = Signal(tuple)      # (x0, y0, x1, y1) in PDF-Punkten
    picked = Signal(tuple)           # Modus 'pick': markierter Bereich fuer einen Feldwert
    boundsChanged = Signal(list)     # [x, ...] in PDF-Punkten

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QColor("#7a7f87"))
        self._pix = None
        self._fit = True
        self.mode = "none"
        self.area: tuple | None = None
        self.bounds: list[float] = []
        self.show_table = False
        self._overlay: list = []
        self._drag_start: QPointF | None = None
        self._drag_line: int | None = None
        self._pick_item = None
        self.image_provider = None       # (pdf, seite) -> QImage, z. B. aus dem Vorlade-Speicher

    # ------------------------------------------------------------ Seite
    def set_page(self, pdf: Path | None, page_no: int = 1) -> None:
        self.scene().clear()
        self._overlay = []
        self._pick_item = None
        self._pix = None
        if pdf is None:
            return
        img = self.image_provider(pdf, page_no) if self.image_provider else None
        pix = QPixmap.fromImage(img) if img is not None else render_page(pdf, page_no)
        self._pix = self.scene().addPixmap(pix)
        self.scene().setSceneRect(self._pix.boundingRect())
        if self._fit:
            self.fit_width()
        self._draw_overlay()

    def fit_width(self) -> None:
        if not self._pix:
            return
        self._fit = True
        w = self._pix.boundingRect().width()
        avail = max(self.viewport().width() - 4, 50)
        self.resetTransform()
        self.scale(avail / w, avail / w)

    def zoom(self, factor: float) -> None:
        self._fit = False
        self.scale(factor, factor)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._fit:
            self.fit_width()

    def wheelEvent(self, e) -> None:
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)

    # ------------------------------------------------------------ Tabelle
    def set_table(self, area: tuple | None, bounds: list[float], visible: bool = True) -> None:
        self.area, self.bounds, self.show_table = area, sorted(bounds), visible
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
        if not (self.show_table and self.area and self._pix):
            return
        x0, y0, x1, y1 = (v * SCALE for v in self.area)
        rect = QGraphicsRectItem(QRectF(x0, y0, x1 - x0, y1 - y0))
        pen = QPen(QColor(30, 100, 220), 2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        rect.setPen(pen)
        rect.setBrush(QColor(30, 100, 220, 25))
        self.scene().addItem(rect)
        self._overlay.append(rect)
        lpen = QPen(QColor(220, 40, 40), 2)
        lpen.setCosmetic(True)
        for b in self.bounds:
            line = QGraphicsLineItem(b * SCALE, y0, b * SCALE, y1)
            line.setPen(lpen)
            self.scene().addItem(line)
            self._overlay.append(line)

    def _pt(self, e) -> QPointF:
        p = self.mapToScene(e.position().toPoint())
        return QPointF(p.x() / SCALE, p.y() / SCALE)

    def _line_at(self, e) -> int | None:
        if not self.area:
            return None
        x = e.position().x()
        for k, b in enumerate(self.bounds):
            vx = self.mapFromScene(QPointF(b * SCALE, 0)).x()
            if abs(vx - x) <= GRAB:
                return k
        return None

    def _pick_rect(self, a: QPointF, b: QPointF) -> None:
        r = QRectF(min(a.x(), b.x()) * SCALE, min(a.y(), b.y()) * SCALE,
                   abs(a.x() - b.x()) * SCALE, abs(a.y() - b.y()) * SCALE)
        if self._pick_item is None or not self._pick_item.scene():
            self._pick_item = QGraphicsRectItem()
            pen = QPen(QColor(230, 150, 0), 2)
            pen.setCosmetic(True)
            self._pick_item.setPen(pen)
            self._pick_item.setBrush(QColor(255, 200, 0, 60))
            self.scene().addItem(self._pick_item)
        self._pick_item.setRect(r)

    def mousePressEvent(self, e) -> None:
        if self.mode == "pick" and e.button() == Qt.MouseButton.LeftButton:
            self._drag_start = self._pt(e)
            return
        if self.mode == "area" and e.button() == Qt.MouseButton.LeftButton:
            self._drag_start = self._pt(e)
            return
        if self.mode == "columns" and self.area:
            k = self._line_at(e)
            if e.button() == Qt.MouseButton.RightButton and k is not None:
                del self.bounds[k]
                self._draw_overlay()
                self.boundsChanged.emit(list(self.bounds))
                return
            if e.button() == Qt.MouseButton.LeftButton:
                if k is not None:
                    self._drag_line = k
                else:
                    p = self._pt(e)
                    if self.area[0] < p.x() < self.area[2]:
                        self.bounds = sorted(self.bounds + [round(p.x(), 1)])
                        self._draw_overlay()
                        self.boundsChanged.emit(list(self.bounds))
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self.mode == "pick" and self._drag_start is not None:
            self._pick_rect(self._drag_start, self._pt(e))
            return
        if self.mode == "area" and self._drag_start is not None:
            p = self._pt(e)
            s = self._drag_start
            self.area = (min(s.x(), p.x()), min(s.y(), p.y()), max(s.x(), p.x()), max(s.y(), p.y()))
            self.show_table = True
            self._draw_overlay()
            return
        if self.mode == "columns" and self._drag_line is not None and self.area:
            x = min(max(self._pt(e).x(), self.area[0] + 1), self.area[2] - 1)
            self.bounds[self._drag_line] = round(x, 1)
            self._draw_overlay()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self.mode == "pick" and self._drag_start is not None:
            a, b = self._drag_start, self._pt(e)
            self._drag_start = None
            self.picked.emit((min(a.x(), b.x()), min(a.y(), b.y()), max(a.x(), b.x()), max(a.y(), b.y())))
            return
        if self.mode == "area" and self._drag_start is not None:
            self._drag_start = None
            if self.area and self.area[2] - self.area[0] > 10 and self.area[3] - self.area[1] > 5:
                self.areaChanged.emit(tuple(round(v, 1) for v in self.area))
            return
        if self.mode == "columns" and self._drag_line is not None:
            self._drag_line = None
            self.bounds.sort()
            self.boundsChanged.emit(list(self.bounds))
            return
        super().mouseReleaseEvent(e)
