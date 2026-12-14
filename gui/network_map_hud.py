"""gui/network_map_hud.py — Carte réseau 3D transparente intégrée au HUD (à la place de JARVIS).

Rendu 3D temps réel avec QPainter :
- Grille et anneaux orbitaux 3D transparents, sphères effet verre, impulsions sur les liens.
- Rotation 3D à la souris (glisser), zoom à la molette, rotation automatique activable.
- Filtres par type de périphérique (PC, Mac, Imprimantes, Caméras, IoT) + légende.
- Inspecteur latéral avec flux caméra temps réel (RTSP / HTTP / Webcam via OpenCV).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gui.style import UIButton, btn_css, hud_font, px_font
from gui.theme import C

_ROLE_COLORS: dict[str, str] = {
    "routeur": "#ffb300",
    "jarvis": "#00e5ff",
    "pc": "#4fc3f7",
    "mac": "#c084fc",
    "imprimante": "#69f0ae",
    "camera": "#ff5252",
    "iot": "#ffd740",
    "autre": "#90a4ae",
}

_ROLE_LABELS: dict[str, str] = {
    "routeur": "Routeur / Passerelle",
    "jarvis": "Hôte JARVIS",
    "pc": "PC Windows / Linux",
    "mac": "Mac / Apple",
    "imprimante": "Imprimante réseau",
    "camera": "Caméra IP (Live)",
    "iot": "Objet connecté (IoT)",
    "autre": "Autre périphérique",
}

_ROLE_ICONS: dict[str, str] = {
    "routeur": "📡",
    "jarvis": "🤖",
    "pc": "🖥️",
    "mac": "💻",
    "imprimante": "🖨️",
    "camera": "📷",
    "iot": "💡",
    "autre": "📱",
}

_LAYER_Y: dict[str, float] = {
    "routeur": 0.0,
    "jarvis": -40.0,
    "pc": -70.0,
    "mac": -50.0,
    "imprimante": 55.0,
    "camera": -100.0,
    "iot": 80.0,
    "autre": 60.0,
}


def _is_camera_node(node: dict) -> bool:
    if node.get("role") == "camera" or node.get("stream_url"):
        return True
    for p in node.get("ports") or []:
        port_num = p.get("port") if isinstance(p, dict) else (p[0] if isinstance(p, (list, tuple)) else None)
        if port_num == 554:
            return True
    return False


class NetworkCanvas3D(QWidget):
    """Canvas 3D transparent holographique pour les périphériques du réseau."""

    node_selected = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 260)
        self.setMouseTracking(True)
        self._nodes: list[dict] = []
        self._projected: list[tuple[dict, float, float, float, float]] = []
        self._selected: Optional[dict] = None
        self._filter_role: str = "all"
        self._yaw: float = 0.45
        self._pitch: float = 0.34
        self._zoom: float = 1.0
        self._auto_rotate: bool = True
        self._drag_start = None
        self._moved: bool = False
        self._phase: float = 0.0

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._tick)
        self._tmr.start(33)

    def set_nodes(self, nodes: list[dict]) -> None:
        others = [n for n in nodes if n.get("role") != "routeur"]
        idx = 0
        for n in nodes:
            if n.get("role") == "routeur":
                n["_x3"], n["_y3"], n["_z3"] = 0.0, 0.0, 0.0
            else:
                angle = (idx / max(1, len(others))) * math.pi * 2.0
                radius = 175.0 + (idx % 3) * 58.0
                n["_x3"] = math.cos(angle) * radius
                n["_z3"] = math.sin(angle) * radius
                n["_y3"] = _LAYER_Y.get(n.get("role", "autre"), 0.0) + (16.0 if idx % 2 == 0 else -16.0)
                idx += 1
        self._nodes = nodes
        self._selected = next(
            (n for n in nodes if n.get("role") == "camera"),
            next((n for n in nodes if n.get("role") == "jarvis"), nodes[0] if nodes else None),
        )
        if self._selected:
            self.node_selected.emit(self._selected)
        self.update()

    def set_filter(self, role: str) -> None:
        self._filter_role = role or "all"
        self.update()

    def set_auto_rotate(self, enabled: bool) -> None:
        self._auto_rotate = bool(enabled)

    def _visible_nodes(self) -> list[dict]:
        if self._filter_role == "all":
            return self._nodes
        return [n for n in self._nodes if n.get("role") == "routeur" or n.get("role") == self._filter_role]

    def _project(self, x: float, y: float, z: float, w: int, h: int) -> tuple[float, float, float, float]:
        cy, sy = math.cos(self._yaw), math.sin(self._yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)
        x1 = x * cy - z * sy
        z1 = x * sy + z * cy
        y2 = y * cp - z1 * sp
        z2 = y * sp + z1 * cp
        fov = min(w, h) * 1.15 * self._zoom
        dist = 720.0 + z2
        s = fov / dist if dist > 60.0 else 0.05
        return (w / 2.0 + x1 * s, h / 2.0 + y2 * s, s, z2)

    def _tick(self) -> None:
        if self._auto_rotate and self._drag_start is None:
            self._yaw += 0.012
        self._phase = (self._phase + 0.015) % 1.0
        if self.isVisible():
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            self._drag_start = (pos.x(), pos.y(), self._yaw, self._pitch)
            self._moved = False

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None:
            pos = event.position()
            dx = pos.x() - self._drag_start[0]
            dy = pos.y() - self._drag_start[1]
            if math.hypot(dx, dy) > 4.0:
                self._moved = True
            self._yaw = self._drag_start[2] + dx * 0.006
            self._pitch = max(-1.2, min(1.2, self._drag_start[3] + dy * 0.006))
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_start is not None and not self._moved:
            pos = event.position()
            mx, my = pos.x(), pos.y()
            for node, sx, sy, s, _ in reversed(self._projected):
                if math.hypot(sx - mx, sy - my) <= max(18.0, 26.0 * s):
                    self._selected = node
                    self.node_selected.emit(node)
                    self.update()
                    break
        self._drag_start = None

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        self._zoom = max(0.55, min(2.2, self._zoom + delta * 0.001))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()

        # Fond dégradé holographique transparent
        bg = QRadialGradient(w * 0.5, h * 0.42, max(w, h) * 0.65)
        bg.setColorAt(0.0, QColor(0, 175, 225, 34))
        bg.setColorAt(0.65, QColor(4, 16, 28, 215))
        bg.setColorAt(1.0, QColor(2, 8, 14, 245))
        p.fillRect(0, 0, w, h, QBrush(bg))

        # Grille 3D au sol (y = 110)
        p.setPen(QPen(QColor(0, 229, 255, 18), 1.0))
        for g in range(-280, 281, 70):
            ax, ay, _, _ = self._project(g, 110.0, -280.0, w, h)
            bx, by, _, _ = self._project(g, 110.0, 280.0, w, h)
            p.drawLine(int(ax), int(ay), int(bx), int(by))
            cx, cy, _, _ = self._project(-280.0, 110.0, g, w, h)
            dx, dy, _, _ = self._project(280.0, 110.0, g, w, h)
            p.drawLine(int(cx), int(cy), int(dx), int(dy))

        # Anneaux orbitaux 3D translucides
        p.setPen(QPen(QColor(0, 229, 255, 30), 1.0))
        for r in (175.0, 233.0, 291.0):
            pts = []
            for i in range(49):
                a = (i / 48.0) * math.pi * 2.0
                px, py, _, _ = self._project(math.cos(a) * r, 0.0, math.sin(a) * r, w, h)
                pts.append((px, py))
            for i in range(len(pts) - 1):
                p.drawLine(int(pts[i][0]), int(pts[i][1]), int(pts[i + 1][0]), int(pts[i + 1][1]))

        vis = self._visible_nodes()
        router = next((n for n in self._nodes if n.get("role") == "routeur"), None)
        rx, ry, _, _ = self._project(
            router.get("_x3", 0.0) if router else 0.0,
            router.get("_y3", 0.0) if router else 0.0,
            router.get("_z3", 0.0) if router else 0.0,
            w, h,
        )

        projected = []
        for n in vis:
            sx, sy, s, z2 = self._project(n.get("_x3", 0.0), n.get("_y3", 0.0), n.get("_z3", 0.0), w, h)
            projected.append((n, sx, sy, s, z2))
        projected.sort(key=lambda item: item[4], reverse=True)
        self._projected = projected

        # Liens + impulsions lumineuses
        for n, sx, sy, s, _ in projected:
            if n.get("role") == "routeur":
                continue
            is_sel = n is self._selected
            col = QColor(_ROLE_COLORS.get(n.get("role", "autre"), "#90a4ae"))
            p.setPen(QPen(QColor(0, 229, 255, 210 if is_sel else 65), 2.0 if is_sel else 1.1))
            p.drawLine(int(rx), int(ry), int(sx), int(sy))

            px = rx + (sx - rx) * self._phase
            py = ry + (sy - ry) * self._phase
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(col))
            pr = max(2.0, 2.6 * s)
            p.drawEllipse(int(px - pr), int(py - pr), int(pr * 2), int(pr * 2))

        # Nœuds 3D transparents (sphères effet verre)
        for n, sx, sy, s, z2 in projected:
            role = n.get("role", "autre")
            col = QColor(_ROLE_COLORS.get(role, "#90a4ae"))
            is_sel = n is self._selected
            base_r = 23.0 if role in ("routeur", "jarvis") else 17.0
            rad = max(8.0, base_r * s)
            alpha_mul = max(0.4, min(1.0, 0.96 - z2 / 1200.0))

            # Halo externe
            halo = QColor(0, 229, 255, int((65 if is_sel else 20) * alpha_mul))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            hr = rad + (7 if is_sel else 3)
            p.drawEllipse(int(sx - hr), int(sy - hr), int(hr * 2), int(hr * 2))

            # Sphère translucide
            grad = QRadialGradient(sx - rad * 0.3, sy - rad * 0.3, rad)
            grad.setColorAt(0.0, QColor(255, 255, 255, int(85 * alpha_mul)))
            grad.setColorAt(0.55, QColor(8, 30, 48, int(130 * alpha_mul)))
            grad.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), int(70 * alpha_mul)))
            border = QColor(col)
            border.setAlpha(int(255 * alpha_mul))
            p.setPen(QPen(border, 2.6 if is_sel else 1.5))
            p.setBrush(QBrush(grad))
            p.drawEllipse(int(sx - rad), int(sy - rad), int(rad * 2), int(rad * 2))

            # Icône
            p.setPen(QPen(QColor(255, 255, 255, int(245 * alpha_mul))))
            p.setFont(QFont("Apple Color Emoji", max(10, int((17 if role == "routeur" else 13) * s))))
            p.drawText(int(sx - rad), int(sy - rad), int(rad * 2), int(rad * 2), Qt.AlignmentFlag.AlignCenter, _ROLE_ICONS.get(role, "📱"))

            # Label + Type • IP
            label = n.get("alias") or n.get("hostname") or n.get("ip", "")
            p.setPen(QPen(QColor(232, 251, 255, int(240 * alpha_mul))))
            p.setFont(px_font(max(9, int(11 * s))))
            p.drawText(int(sx - 90), int(sy + rad + 2), 180, 18, Qt.AlignmentFlag.AlignCenter, str(label))

            p.setPen(QPen(border))
            p.setFont(px_font(max(8, int(9.5 * s))))
            p.drawText(int(sx - 110), int(sy + rad + 17 * s), 220, 16, Qt.AlignmentFlag.AlignCenter, f"{role.upper()} • {n.get('ip', '')}")

            if _is_camera_node(n):
                p.setPen(QPen(QColor(255, 82, 82, int(255 * alpha_mul))))
                p.setFont(px_font(max(8, int(9.5 * s))))
                p.drawText(int(sx - 40), int(sy - rad - 18 * s), 80, 15, Qt.AlignmentFlag.AlignCenter, "● LIVE")


class NetworkMapHudWidget(QWidget):
    """Widget complet placé à la place de JARVIS sur le HUD."""

    close_requested = pyqtSignal()
    rescan_requested = pyqtSignal()
    _frame_sig = pyqtSignal(QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_node: Optional[dict] = None
        self._cam_stop = threading.Event()
        self._cam_thread: Optional[threading.Thread] = None
        self._filter_btns: dict[str, UIButton] = {}
        self._frame_sig.connect(self._on_cam_frame)
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(f"background: transparent; color: {C.TEXT};")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Barre supérieure transparente
        top = QFrame()
        top.setStyleSheet(
            f"QFrame {{ background: rgba(6, 22, 36, 0.55); border: 1px solid {C.PRI_DIM}; border-radius: 10px; }}"
        )
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(10, 6, 10, 6)
        top_lay.setSpacing(6)

        self._title_lbl = QLabel("MAP RÉSEAU 3D // WI-FI")
        self._title_lbl.setFont(hud_font(11))
        self._title_lbl.setStyleSheet(f"color: {C.PRI}; border: none; background: transparent;")
        top_lay.addWidget(self._title_lbl)
        top_lay.addStretch(1)

        for role, label in (
            ("all", "Tous"),
            ("pc", "PC"),
            ("mac", "Mac"),
            ("imprimante", "Imprimantes"),
            ("camera", "Caméras"),
            ("iot", "IoT"),
        ):
            b = UIButton(label)
            b.setFixedHeight(26)
            b.setFont(px_font(10))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(btn_css("pri" if role == "all" else "dim", align="center"))
            b.clicked.connect(lambda _=False, r=role: self._set_filter(r))
            self._filter_btns[role] = b
            top_lay.addWidget(b)

        self._auto_btn = UIButton("⟳ 3D")
        self._auto_btn.setFixedHeight(26)
        self._auto_btn.setFont(px_font(10))
        self._auto_btn.setStyleSheet(btn_css("pri", align="center"))
        self._auto_btn.clicked.connect(self._toggle_auto_rot)
        top_lay.addWidget(self._auto_btn)

        self._rescan_btn = UIButton("↻ Scan")
        self._rescan_btn.setFixedHeight(26)
        self._rescan_btn.setFont(px_font(10))
        self._rescan_btn.setStyleSheet(btn_css("dim", align="center"))
        self._rescan_btn.clicked.connect(self.rescan_requested.emit)
        top_lay.addWidget(self._rescan_btn)

        self._close_btn = UIButton("✕ JARVIS")
        self._close_btn.setFixedHeight(26)
        self._close_btn.setFont(px_font(10))
        self._close_btn.setStyleSheet(btn_css("dim", align="center"))
        self._close_btn.clicked.connect(self._on_close)
        top_lay.addWidget(self._close_btn)

        root.addWidget(top)

        # Zone principale : Canvas 3D à gauche + Inspecteur/Caméra à droite
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(6)

        self._canvas = NetworkCanvas3D()
        self._canvas.node_selected.connect(self._on_node_selected)
        split.addWidget(self._canvas)

        side = QFrame()
        side.setMinimumWidth(250)
        side.setMaximumWidth(340)
        side.setStyleSheet(
            f"QFrame {{ background: rgba(6, 22, 36, 0.58); border: 1px solid {C.PRI_DIM}; border-radius: 10px; }}"
        )
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(10, 10, 10, 10)
        side_lay.setSpacing(8)

        self._info_lbl = QLabel("Clique sur un appareil 3D.")
        self._info_lbl.setWordWrap(True)
        self._info_lbl.setFont(px_font(11))
        self._info_lbl.setStyleSheet(f"color: {C.TEXT}; border: none; background: transparent;")
        side_lay.addWidget(self._info_lbl)

        self._cam_lbl = QLabel("Aucun flux caméra actif")
        self._cam_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_lbl.setMinimumHeight(150)
        self._cam_lbl.setStyleSheet(
            f"background: rgba(2, 8, 14, 0.75); border: 1px solid {C.PRI_DIM}; border-radius: 8px; color: {C.TEXT_DIM};"
        )
        side_lay.addWidget(self._cam_lbl)

        cam_row = QHBoxLayout()
        self._cam_url_in = QLineEdit()
        self._cam_url_in.setPlaceholderText("rtsp://user:pass@ip:554/stream1")
        self._cam_url_in.setFont(px_font(10))
        self._cam_url_in.setStyleSheet(
            f"background: rgba(0,0,0,0.45); color: {C.TEXT}; border: 1px solid {C.PRI_DIM}; border-radius: 6px; padding: 4px 6px;"
        )
        cam_row.addWidget(self._cam_url_in, stretch=1)

        self._cam_go_btn = UIButton("Live")
        self._cam_go_btn.setFixedHeight(26)
        self._cam_go_btn.setFont(px_font(10))
        self._cam_go_btn.setStyleSheet(btn_css("pri", align="center"))
        self._cam_go_btn.clicked.connect(self._connect_custom_camera)
        cam_row.addWidget(self._cam_go_btn)
        side_lay.addLayout(cam_row)

        self._legend_lbl = QLabel("")
        self._legend_lbl.setWordWrap(True)
        self._legend_lbl.setFont(px_font(10))
        self._legend_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; border: none; background: transparent;")
        side_lay.addWidget(self._legend_lbl)
        side_lay.addStretch(1)

        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        root.addWidget(split, stretch=1)

    def _on_close(self) -> None:
        self.stop_camera()
        self.close_requested.emit()

    def _set_filter(self, role: str) -> None:
        self._canvas.set_filter(role)
        for r, b in self._filter_btns.items():
            b.setStyleSheet(btn_css("pri" if r == role else "dim", align="center"))

    def _toggle_auto_rot(self) -> None:
        nxt = not self._canvas._auto_rotate
        self._canvas.set_auto_rotate(nxt)
        self._auto_btn.setStyleSheet(btn_css("pri" if nxt else "dim", align="center"))

    def load_data(self, payload: dict) -> None:
        scan = (payload or {}).get("scan") or {}
        wifi = (payload or {}).get("wifi") or {}
        try:
            from plugins import _network_lan as lan
            gw_ip = wifi.get("gateway") or ""
            saved_streams = lan.get_camera_streams()
            nodes = []
            has_gw = False
            for d in scan.get("devices", []):
                role = lan._classify_device(d, gw_ip)
                if role == "routeur":
                    has_gw = True
                nodes.append({
                    "ip": d["ip"],
                    "mac": d.get("mac", ""),
                    "hostname": d.get("hostname", ""),
                    "vendor": d.get("vendor", ""),
                    "alias": d.get("alias", ""),
                    "rtt_ms": d.get("rtt_ms"),
                    "is_new": d.get("is_new", False),
                    "role": role,
                    "stream_url": saved_streams.get(d["ip"], ""),
                    "ports": [{"port": p, "label": lbl} for p, lbl in (d.get("ports") or [])],
                })
            if gw_ip and not has_gw:
                nodes.insert(0, {
                    "ip": gw_ip, "mac": "", "hostname": "Routeur Wi-Fi",
                    "vendor": "Passerelle", "alias": "Routeur", "rtt_ms": None,
                    "is_new": False, "role": "routeur", "stream_url": "", "ports": [],
                })
        except Exception:
            nodes = []

        ssid = wifi.get("ssid", "LAN")
        subnet = scan.get("subnet", "")
        self._title_lbl.setText(f"MAP RÉSEAU 3D // {ssid} ({subnet}) — {len(nodes)} appareil(s)")

        counts: dict[str, int] = {}
        for n in nodes:
            r = n.get("role", "autre")
            counts[r] = counts.get(r, 0) + 1
        leg = [f"{_ROLE_ICONS.get(r, '📱')} {_ROLE_LABELS[r]} : {counts.get(r, 0)}" for r in _ROLE_LABELS if counts.get(r, 0)]
        self._legend_lbl.setText("Types détectés :\n" + "\n".join(leg))

        self._canvas.set_nodes(nodes)

    def _on_node_selected(self, node: dict) -> None:
        self._current_node = node
        role = node.get("role", "autre")
        ports = ", ".join(f"{p['port']} ({p['label']})" for p in (node.get("ports") or [])) or "Aucun"
        rtt = f"{node['rtt_ms']} ms" if node.get("rtt_ms") is not None else "N/A"
        self._info_lbl.setText(
            f"{_ROLE_ICONS.get(role, '📱')} {node.get('alias') or node.get('hostname') or node.get('ip')}\n"
            f"Type : {_ROLE_LABELS.get(role, role)}\n"
            f"IP : {node.get('ip', '?')}\n"
            f"MAC : {node.get('mac') or 'N/A'}\n"
            f"Fabricant : {node.get('vendor') or 'Inconnu'}\n"
            f"Latence : {rtt}\n"
            f"Services : {ports}"
        )
        self._cam_url_in.setText(node.get("stream_url", ""))
        if _is_camera_node(node):
            self._start_camera(node.get("ip", ""), node.get("stream_url", ""))
        else:
            self.stop_camera()
            self._cam_lbl.setPixmap(QPixmap())
            self._cam_lbl.setText("Sélectionnez une caméra ou collez une URL RTSP/HTTP ci-dessous")

    def _connect_custom_camera(self) -> None:
        url = self._cam_url_in.text().strip()
        if not url or not self._current_node:
            return
        ip = self._current_node.get("ip", "")
        self._current_node["stream_url"] = url
        try:
            from plugins import _network_lan as lan
            if ip:
                lan.save_camera_stream(ip, url)
        except Exception:
            pass
        self._start_camera(ip, url)

    def stop_camera(self) -> None:
        self._cam_stop.set()
        self._cam_thread = None

    def _start_camera(self, ip: str, stream_url: str = "") -> None:
        self.stop_camera()
        self._cam_stop = threading.Event()
        stop_ev = self._cam_stop
        self._cam_lbl.setText(f"Connexion au flux vidéo ({ip})...")

        def _worker():
            try:
                import cv2
                from plugins import _network_lan as lan
            except Exception as e:
                self._cam_lbl_text_safe(f"OpenCV indisponible : {e}")
                return

            candidates = []
            if stream_url:
                candidates.append(0 if stream_url in ("0", "webcam") else stream_url)
            elif ip:
                candidates.extend(lan._candidate_camera_urls(ip))

            cap = None
            for src in candidates:
                if stop_ev.is_set():
                    return
                c = cv2.VideoCapture(src)
                if c is not None and c.isOpened():
                    ok_f, _ = c.read()
                    if ok_f:
                        cap = c
                        break
                if c is not None:
                    c.release()

            if cap is None:
                return

            try:
                while not stop_ev.is_set():
                    ok_f, frame = cap.read()
                    if not ok_f or frame is None:
                        time.sleep(0.05)
                        continue
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    h, w, ch = rgb.shape
                    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
                    self._frame_sig.emit(qimg)
                    time.sleep(0.05)
            finally:
                cap.release()

        self._cam_thread = threading.Thread(target=_worker, daemon=True)
        self._cam_thread.start()

    def _cam_lbl_text_safe(self, msg: str) -> None:
        QTimer.singleShot(0, lambda: self._cam_lbl.setText(msg))

    def _on_cam_frame(self, qimg: QImage) -> None:
        if self._cam_lbl.width() <= 0:
            return
        pix = QPixmap.fromImage(qimg).scaled(
            self._cam_lbl.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._cam_lbl.setPixmap(pix)
