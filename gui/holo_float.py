"""gui/holo_float.py — floating windows inside the interface.

`HoloFloat` is a glass sheet that floats over the rest (a child of the central
widget, never a separate top-level window): translucent dark surface, round
corners, a hairline edge, a soft shadow. It is dragged by any non-interactive
part of it and resized from the bottom-right corner. Whatever goes inside is an
ordinary widget — the video surface, or the document viewer below.

`DocumentView` is the document reader that sits in one: an HTML / text /
Markdown page, or a stack of rendered page images (PDF, pictures), with a page
counter and a close button.

Qt thread only, like everything in gui/. Threads reach these through the
signals on MainWindow (gui/window.py) and the thin methods on JarvisUI (ui.py).
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

from gui.style import hud_font, mono_font, px_font, rounded, scroll_css, surface, with_alpha
from gui.theme import C, is_light

_SHADOW = 10       # room around the sheet for its shadow
_RADIUS = 16
_MARGIN = _SHADOW + 12   # edge → content
_GRIP = _SHADOW + 18         # resize corner


class HoloFloat(QWidget):
    """A draggable, resizable glass window around one content widget."""

    resized = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, parent: QWidget, content: QWidget, min_size=(320, 220)):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setMouseTracking(True)
        self._min = min_size
        self._drag = None          # (press global pos, start geometry, mode)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(_MARGIN, _MARGIN, _MARGIN, _MARGIN)
        lay.addWidget(content)
        self.content = content
        self.hide()

    # ── showing ──────────────────────────────────────────────────────────────
    def present(self, rect: QRect | None = None) -> None:
        """Show it — at `rect`, or where it was last, or centred."""
        if rect is not None:
            self.setGeometry(rect)
        elif not getattr(self, "_placed", False):
            self.setGeometry(self.default_rect())
        self._placed = True
        self._keep_inside()
        self.show()
        self.raise_()

    def default_rect(self) -> QRect:
        par = self.parentWidget()
        W, H = (par.width(), par.height()) if par else (1000, 700)
        w = int(min(max(self._min[0], W * 0.52), 980))
        h = int(min(max(self._min[1], w * 9 / 16 + 70), H * 0.78))
        return QRect((W - w) // 2, int((H - h) * 0.42), w, h)

    def _keep_inside(self) -> None:
        par = self.parentWidget()
        if not par:
            return
        g = self.geometry()
        w = min(g.width(), par.width())
        h = min(g.height(), par.height())
        x = max(0, min(g.x(), par.width() - w))
        y = max(0, min(g.y(), par.height() - h))
        self.setGeometry(x, y, w, h)

    # ── moving and resizing ─────────────────────────────────────────────────
    def _in_grip(self, pos) -> bool:
        return pos.x() > self.width() - _GRIP and pos.y() > self.height() - _GRIP

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            mode = "resize" if self._in_grip(e.position()) else "move"
            self._drag = (e.globalPosition().toPoint(), self.geometry(), mode)
            self.raise_()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is None:
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._in_grip(e.position())
                           else Qt.CursorShape.ArrowCursor)
            return
        start, g, mode = self._drag
        d = e.globalPosition().toPoint() - start
        if mode == "move":
            self.move(g.topLeft() + d)
        else:
            self.resize(max(self._min[0], g.width() + d.x()),
                        max(self._min[1], g.height() + d.y()))
        self._keep_inside()

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()

    # ── the sheet ───────────────────────────────────────────────────────────
    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.setPen(Qt.PenStyle.NoPen)
        base, step = (1, 0.7) if is_light() else (5, 3)
        for i in range(_SHADOW):                       # soft shadow, a little low
            p.setBrush(QBrush(QColor(0, 0, 0, int(base + step * i))))
            p.drawPolygon(rounded(QRectF(i, i + 2, W - 2 * i, H - 2 * i - 2), _RADIUS + _SHADOW - i))
        r = QRectF(_SHADOW + 0.5, _SHADOW + 0.5, W - 2 * _SHADOW - 1, H - 2 * _SHADOW - 1)
        p.setBrush(QBrush(with_alpha(C.PANEL, 0.94)))
        p.setPen(QPen(surface(0.22), 1))
        p.drawPolygon(rounded(r, _RADIUS))
        p.setPen(QPen(with_alpha(C.TEXT_DIM, 0.7), 1.4, cap=Qt.PenCapStyle.RoundCap))
        for i in (5, 9):                               # resize grip
            p.drawLine(QPointF(r.right() - 5 - i, r.bottom() - 6), QPointF(r.right() - 6, r.bottom() - 5 - i))
        p.end()


# ── the document reader ─────────────────────────────────────────────────────

def _hdr_btn(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setFont(px_font(12))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet(f"""
        QPushButton {{ color: {C.TEXT}; background: {C.PANEL2}; border: none;
            border-radius: 7px; padding: 4px 10px; }}
        QPushButton:hover {{ background: {C.BORDER}; color: {C.WHITE}; }}""")
    return b


class DocumentView(QWidget):
    """Header (title · page n/N · close) over an HTML page or page images."""

    close_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        hdr = QHBoxLayout()
        self.title = QLabel("Document")
        self.title.setFont(px_font(14, QFont.Weight.DemiBold))
        self.title.setStyleSheet(f"color: {C.WHITE}; background: transparent;")
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        hdr.addWidget(self.title, 1)
        self.pager = QLabel("")
        self.pager.setFont(px_font(12, mono=True))
        self.pager.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self.pager.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        hdr.addWidget(self.pager)
        self._prev = _hdr_btn("‹")
        self._next = _hdr_btn("›")
        self._prev.clicked.connect(lambda: self.go(-1, True))
        self._next.clicked.connect(lambda: self.go(1, True))
        hdr.addWidget(self._prev)
        hdr.addWidget(self._next)
        x = _hdr_btn("Close")
        x.clicked.connect(self.close_requested.emit)
        hdr.addWidget(x)
        v.addLayout(hdr)

        self.stack = QStackedWidget()
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setOpenLinks(False)
        self.browser.setFont(hud_font(11))
        self.browser.setStyleSheet(f"""
            QTextBrowser {{ background: {C.DARK}; color: {C.TEXT};
                border: none; border-radius: 10px; padding: 12px;
                selection-background-color: {C.PRI_GHO}; }}""" + scroll_css())
        self.stack.addWidget(self.browser)

        self.pages_area = QScrollArea()
        self.pages_area.setWidgetResizable(True)
        self.pages_area.setStyleSheet(
            f"QScrollArea {{ background: {C.DARK}; border: none; border-radius: 10px; }}"
            + scroll_css())
        self._pages_box = QWidget()
        self._pages_box.setStyleSheet("background: transparent;")
        self._pages_lay = QVBoxLayout(self._pages_box)
        self._pages_lay.setContentsMargins(10, 10, 10, 10)
        self._pages_lay.setSpacing(12)
        self.pages_area.setWidget(self._pages_box)
        self.pages_area.verticalScrollBar().valueChanged.connect(self._update_pager)
        self.stack.addWidget(self.pages_area)
        v.addWidget(self.stack, 1)

        self._images: list[QImage] = []
        self._labels: list[QLabel] = []
        self.kind = ""

    # -- content ---------------------------------------------------------------
    def load(self, title: str, kind: str, payload) -> None:
        self.title.setText(title[:60] if title else "Document")
        self.kind = kind
        self._clear_pages()
        if kind == "pages":
            for data in payload or []:
                img = QImage.fromData(data)
                if not img.isNull():
                    self._images.append(img)
            for _ in self._images:
                lab = QLabel()
                lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lab.setStyleSheet("background: transparent;")
                self._pages_lay.addWidget(lab)
                self._labels.append(lab)
            self._pages_lay.addStretch(1)
            self.stack.setCurrentIndex(1)
            self.relayout()
        else:
            if kind == "html":
                self.browser.setHtml(self._styled(payload or ""))
            elif kind == "markdown":
                self.browser.setMarkdown(payload or "")
            else:
                self.browser.setFont(mono_font(10) if kind == "code" else hud_font(11))
                self.browser.setPlainText(payload or "")
            self.browser.verticalScrollBar().setValue(0)
            self.stack.setCurrentIndex(0)
        self._prev.setVisible(kind == "pages" and len(self._images) > 1)
        self._next.setVisible(kind == "pages" and len(self._images) > 1)
        self._update_pager()

    def _styled(self, html: str) -> str:
        css = (f"<style>body{{color:{C.WHITE};}} h1,h2,h3{{color:{C.WHITE};}}"
               f"table{{border-collapse:collapse;}} td,th{{border:1px solid {C.BORDER_B};"
               f"padding:3px 6px;}} th{{color:{C.WHITE};}} a{{color:{C.PRI};}}</style>")
        return css + html

    def _clear_pages(self) -> None:
        while self._pages_lay.count():
            it = self._pages_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._images, self._labels = [], []

    def relayout(self) -> None:
        """Scale the page images to the width available."""
        if self.kind != "pages" or not self._images:
            return
        avail = max(100, self.pages_area.viewport().width() - 24)
        for img, lab in zip(self._images, self._labels):
            w = min(avail, int(img.width() * 1.0)) if img.width() < avail else avail
            lab.setPixmap(QPixmap.fromImage(img).scaledToWidth(
                w, Qt.TransformationMode.SmoothTransformation))
        self._update_pager()

    # -- navigation ------------------------------------------------------------
    def page_count(self) -> int:
        return len(self._images) if self.kind == "pages" else 0

    def current_page(self) -> int:
        if self.kind != "pages" or not self._labels:
            return 0
        y = self.pages_area.verticalScrollBar().value() + 20
        cur = 1
        for i, lab in enumerate(self._labels, 1):
            if lab.y() <= y:
                cur = i
        return cur

    def go(self, n: int, relative: bool = False) -> None:
        if self.kind == "pages" and self._labels:
            target = (self.current_page() + n) if relative else n
            target = max(1, min(len(self._labels), int(target)))
            self.pages_area.verticalScrollBar().setValue(self._labels[target - 1].y() - 10)
        else:
            sb = self.browser.verticalScrollBar()
            step = self.browser.viewport().height() - 40
            if relative:
                sb.setValue(sb.value() + int(n) * step)
            else:
                sb.setValue(int((max(1, n) - 1) * step))
        self._update_pager()

    def _update_pager(self, *_a) -> None:
        if self.kind == "pages" and self._labels:
            self.pager.setText(f"{self.current_page()} of {len(self._labels)}")
        else:
            sb = self.browser.verticalScrollBar()
            pct = 0 if sb.maximum() <= 0 else int(100 * sb.value() / sb.maximum())
            self.pager.setText(f"{pct}%")
