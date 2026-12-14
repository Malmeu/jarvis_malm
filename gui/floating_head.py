"""gui/floating_head.py — Tête holographique détachée de JARVIS (Always-On-Top).

Fenêtre sans bordure et à fond 100 % transparent qui flotte par-dessus toutes
vos autres fenêtres (Chrome, Ringover, VS Code, etc.) :
- Dessine le même HoloAvatar 3D que le HUD principal (lip-sync, clignements,
  suivi du regard webcam, pulsation vocale).
- Déplaçable à la souris partout sur l'écran.
- Molette pour agrandir / rétrécir.
- Double-clic (ou bouton ↩ au survol) pour rattacher la tête à l'interface principale.
"""
from __future__ import annotations

import time
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QPushButton, QWidget

from gui.style import px_font
from gui.theme import C


class FloatingHeadWindow(QWidget):
    """Tête holographique détachée flottante par-dessus toutes les fenêtres."""

    reattach_requested = pyqtSignal()

    def __init__(self, hud_source, parent=None):
        super().__init__(parent)
        self._hud = hud_source
        self._drag_pos: QPoint | None = None
        self._hovered = False
        self._last_t = time.monotonic()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.resize(230, 250)

        # Petit bouton discret pour rattacher à l'interface (visible au survol)
        self._dock_btn = QPushButton("↩", self)
        self._dock_btn.setFixedSize(26, 26)
        self._dock_btn.setFont(px_font(12))
        self._dock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._dock_btn.setToolTip("Rattacher JARVIS à l'interface principale (ou double-clic)")
        self._dock_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(4, 14, 24, 190); color: {C.PRI}; "
            f"border: 1px solid {C.PRI}; border-radius: 13px; }}"
            f"QPushButton:hover {{ background: {C.PRI}; color: #000; }}"
        )
        self._dock_btn.clicked.connect(self.reattach_requested.emit)
        self._dock_btn.hide()

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 FPS
        self._timer.timeout.connect(self._tick)

    def show_floating(self) -> None:
        self._last_t = time.monotonic()
        self._place_dock_btn()
        self.show()
        self.raise_()
        self._timer.start()

    def hide_floating(self) -> None:
        self._timer.stop()
        self.hide()

    def _place_dock_btn(self) -> None:
        self._dock_btn.move(self.width() - 34, 8)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place_dock_btn()

    def enterEvent(self, e) -> None:
        self._hovered = True
        self._dock_btn.show()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hovered = False
        self._dock_btn.hide()
        super().leaveEvent(e)

    def _tick(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        dt = max(0.005, min(0.08, now - self._last_t))
        self._last_t = now
        # Faire vivre l'avatar même si la fenêtre principale est cachée/minimisée
        av = getattr(self._hud, "_avatar", None)
        if av is not None and not self._hud.isVisible():
            try:
                amp = float(getattr(self._hud, "_amp", 0.0))
                speaking = bool(getattr(self._hud, "speaking", False))
                thinking = bool(getattr(self._hud, "thinking", False))
                asleep = bool(getattr(self._hud, "asleep", False))
                muted = bool(getattr(self._hud, "muted", False))
                v_open = v_wide = None
                vs = getattr(self._hud, "_viseme_sched", None)
                if vs is not None and speaking:
                    _, v_open, v_wide = vs.sample(time.time())
                av.step(dt, amp=amp, speaking=speaking, thinking=thinking,
                        asleep=asleep, muted=muted, v_open=v_open, v_wide=v_wide)
            except Exception:
                pass
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w * 0.5, h * 0.5
        rad = min(w, h) * 0.44

        # Halo holographique translucide derrière la tête
        grad = QRadialGradient(QPointF(cx, cy), rad * 1.1)
        c_in = QColor(C.PRI)
        c_in.setAlpha(42 if self._hovered else 24)
        c_mid = QColor(C.BG)
        c_mid.setAlpha(155)
        c_out = QColor(C.BG)
        c_out.setAlpha(0)
        grad.setColorAt(0.0, c_in)
        grad.setColorAt(0.75, c_mid)
        grad.setColorAt(1.0, c_out)
        p.setBrush(QBrush(grad))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), rad * 1.1, rad * 1.1)

        # Anneau discret au survol pour montrer qu'on peut déplacer la tête
        if self._hovered:
            ring = QColor(C.PRI)
            ring.setAlpha(120)
            p.setPen(QPen(ring, 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rad * 0.96, rad * 0.96)

        # Dessiner l'avatar 3D existant de JARVIS
        av = getattr(self._hud, "_avatar", None)
        if av is not None:
            try:
                av.paint(p, cx, cy - 4, rad * 0.92, QColor(C.PRI))
            except Exception:
                pass

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_pos is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, _e) -> None:
        self._drag_pos = None

    def mouseDoubleClickEvent(self, _e) -> None:
        self.reattach_requested.emit()

    def wheelEvent(self, e) -> None:
        delta = 18 if e.angleDelta().y() > 0 else -18
        nw = max(140, min(460, self.width() + delta))
        nh = int(nw * 1.08)
        self.resize(nw, nh)
