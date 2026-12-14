"""gui/knowledge_graph.py — Graphe de connaissances 3D holographique façon Obsidian.

Rendu 3D temps réel avec projection perspective (`numpy` + `QPainter`) :
- Faites tourner toute la galaxie 3D à la souris (yaw / pitch) + rotation douce auto.
- Molette pour zoomer/dézoomer en 3D.
- Survol : met en surbrillance le nœud et ses voisins connectés.
- Clic sur un nœud : affiche son contenu complet + ses backlinks cliquables à droite.
- Palette Obsidian / Hologramme : Hubs or/jaune, RAG cyan/turquoise, Satellites lavande/violet.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QSplitter, QTextEdit, QVBoxLayout,
                             QWidget)

from gui.style import DISPLAY_CSS, UIButton, btn_css, hud_font, px_font
from gui.theme import C


def _cat_color(cat: str) -> QColor:
    if cat == "hub":
        return QColor("#ffe066")   # Or / Jaune lumineux (Hubs principaux)
    if cat == "rag":
        return QColor("#2dd4bf")   # Cyan / Turquoise (Documents & Passages RAG)
    if cat == "memory":
        return QColor("#a78bfa")   # Lavande (Mémoire longue)
    if cat == "agent":
        return QColor("#38bdf8")   # Bleu ciel (Agents IA)
    if cat == "plugin":
        return QColor("#f472b6")   # Rose / Magenta (Modules & Plugins)
    if cat == "action":
        return QColor("#818cf8")   # Indigo doux (Actions système)
    if cat == "formation":
        return QColor("#c084fc")   # Violet (Formations)
    return QColor(C.PRI)


class GraphCanvas3D(QWidget):
    """Canvas 3D holographique interactif style Obsidian Constellation."""

    node_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._nodes: list[dict] = []
        self._by_id: dict[str, dict] = {}
        self._edges: list[tuple[str, str]] = []
        self._adj: dict[str, set[str]] = {}
        self._coords = np.zeros((0, 3), dtype=np.float32)
        self._screen_pts: list[tuple[int, float, float, float, float]] = []  # (idx, sx, sy, depth, scale)

        self._yaw: float = 0.4
        self._pitch: float = 0.25
        self._zoom: float = 1.0
        self._auto_rotate: bool = True

        self._hover_id: Optional[str] = None
        self._selected_id: Optional[str] = "core:jarvis"
        self._filter: str = ""

        self._dragging: bool = False
        self._moved: bool = False
        self._press_pos = QPointF()
        self._last_mouse = QPointF()
        self._pulse: float = 0.0

        self._anim = QTimer(self)
        self._anim.setInterval(33)  # ~30 FPS fluide
        self._anim.timeout.connect(self._tick)
        self._anim.start()

    def set_graph(self, data: dict, focus_query: str = "") -> None:
        self._nodes = data.get("nodes") or []
        self._by_id = {n["id"]: n for n in self._nodes}
        self._edges = data.get("edges") or []
        self._adj = {n["id"]: set() for n in self._nodes}
        for a, b in self._edges:
            if a in self._adj and b in self._adj:
                self._adj[a].add(b)
                self._adj[b].add(a)

        if self._nodes:
            self._coords = np.array(
                [[n.get("x", 0.0), n.get("y", 0.0), n.get("z", 0.0)] for n in self._nodes],
                dtype=np.float32,
            )
        else:
            self._coords = np.zeros((0, 3), dtype=np.float32)

        self._filter = focus_query.strip().lower()
        if self._filter:
            match = next(
                (n["id"] for n in self._nodes if self._filter in (n["label"] + " " + n["content"]).lower()),
                None,
            )
            if match:
                self.focus_node(match)
        elif "core:jarvis" in self._by_id:
            self._selected_id = "core:jarvis"
            self.node_selected.emit("core:jarvis")
        self.update()

    def set_filter(self, query: str) -> None:
        self._filter = query.strip().lower()
        if self._filter:
            match = next(
                (n["id"] for n in self._nodes if self._filter in (n["label"] + " " + n["content"]).lower()),
                None,
            )
            if match:
                self.focus_node(match)
        self.update()

    def focus_node(self, nid: str) -> None:
        if nid not in self._by_id:
            return
        self._selected_id = nid
        nd = self._by_id[nid]
        x, y, z = nd.get("x", 0.0), nd.get("y", 0.0), nd.get("z", 0.0)
        if abs(x) + abs(y) + abs(z) > 1.0:
            # Orienter la sphère pour amener ce nœud face à la caméra (+z)
            self._yaw = math.atan2(-x, z)
            r_xz = math.sqrt(x * x + z * z)
            self._pitch = math.atan2(y, r_xz) * 0.7
        self.node_selected.emit(nid)
        self.update()

    def toggle_auto_rotate(self) -> bool:
        self._auto_rotate = not self._auto_rotate
        return self._auto_rotate

    def _tick(self) -> None:
        if not self.isVisible():
            return
        self._pulse = (self._pulse + 0.08) % (2 * math.pi)
        if self._auto_rotate and not self._dragging and self._hover_id is None:
            self._yaw += 0.0055
        self.update()

    def _project_all(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Projette tous les points 3D en coordonnées écran (sx, sy, depth, scale)."""
        if self._coords.shape[0] == 0:
            empty = np.zeros(0, dtype=np.float32)
            return empty, empty, empty, empty

        cy, sy = math.cos(self._yaw), math.sin(self._yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)

        x = self._coords[:, 0]
        y = self._coords[:, 1]
        z = self._coords[:, 2]

        # Rotation Yaw (autour de Y)
        x1 = x * cy + z * sy
        z1 = -x * sy + z * cy
        y1 = y

        # Rotation Pitch (autour de X)
        y2 = y1 * cp - z1 * sp
        z2 = y1 * sp + z1 * cp
        x2 = x1

        # Projection perspective
        cam_dist = 820.0 / max(0.35, self._zoom)
        denom = np.maximum(120.0, cam_dist - z2)
        persp = cam_dist / denom
        base_scale = min(self.width(), self.height()) / 680.0
        scale = persp * base_scale

        sx = self.width() * 0.5 + x2 * scale
        sy_arr = self.height() * 0.5 - y2 * scale
        return sx, sy_arr, z2, scale

    def _hit_test(self, pos: QPointF) -> Optional[str]:
        if not self._screen_pts:
            return None
        # Chercher du premier plan vers l'arrière-plan
        for idx, sx, sy, _z, sc in reversed(self._screen_pts):
            nd = self._nodes[idx]
            r = max(8.0, nd["size"] * sc * 0.65 + 4.0)
            dx, dy = pos.x() - sx, pos.y() - sy
            if dx * dx + dy * dy <= r * r:
                return nd["id"]
        return None

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Fond cosmique sombre façon Obsidian
        p.fillRect(self.rect(), QColor(8, 11, 18, 245))

        # Cercle d'horizon holographique subtil autour de la sphère
        rad_ui = min(self.width(), self.height()) * 0.44 * min(1.3, self._zoom)
        ring_pen = QPen(QColor("#1e293b"), 1.0, Qt.PenStyle.DotLine)
        p.setPen(ring_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(self.width() * 0.5, self.height() * 0.5), rad_ui, rad_ui)

        if not self._nodes:
            return

        sx, sy, depth, scale = self._project_all()
        id_to_idx = {nd["id"]: i for i, nd in enumerate(self._nodes)}

        active_id = self._hover_id or self._selected_id
        neighbors = self._adj.get(active_id, set()) if active_id else set()

        # 1. Dessiner les arêtes (avec atténuation selon la profondeur Z)
        for a, b in self._edges:
            ia, ib = id_to_idx.get(a), id_to_idx.get(b)
            if ia is None or ib is None:
                continue
            z_avg = float((depth[ia] + depth[ib]) * 0.5)
            depth_alpha = max(0.18, min(1.0, (z_avg + 380.0) / 760.0))

            is_hi = active_id and (a == active_id or b == active_id)
            if is_hi:
                col = QColor("#ffe066")
                col.setAlpha(220)
                p.setPen(QPen(col, 1.5))
            else:
                col = QColor("#2dd4bf")
                alpha = int((40 if active_id and not self._filter else 85) * depth_alpha)
                col.setAlpha(max(14, alpha))
                p.setPen(QPen(col, 0.8))
            p.drawLine(QPointF(float(sx[ia]), float(sy[ia])), QPointF(float(sx[ib]), float(sy[ib])))

        # 2. Trier les nœuds du plus loin au plus proche (painter's algorithm)
        order = np.argsort(depth)
        self._screen_pts = [
            (int(i), float(sx[i]), float(sy[i]), float(depth[i]), float(scale[i]))
            for i in order
        ]

        p.setFont(px_font(10))
        for idx, px, py, zval, sc in self._screen_pts:
            if px < -40 or px > self.width() + 40 or py < -40 or py > self.height() + 40:
                continue
            nd = self._nodes[idx]
            nid = nd["id"]
            col = _cat_color(nd["cat"])

            depth_factor = max(0.28, min(1.0, (zval + 380.0) / 760.0))
            r = max(2.4, nd["size"] * sc * 0.55)

            is_sel = (nid == self._selected_id)
            is_hov = (nid == self._hover_id)
            is_nei = (nid in neighbors)
            matches_filter = bool(self._filter and self._filter in (nd["label"] + " " + nd["content"]).lower())

            dimmed = False
            if self._filter and not matches_filter:
                dimmed = True
            elif active_id and nid != active_id and not is_nei and not self._filter:
                dimmed = True

            # Halo lumineux pour les hubs et nœuds actifs
            if is_sel or is_hov or matches_filter or (nd["cat"] == "hub" and not dimmed):
                glow_r = r * (2.6 if (is_sel or is_hov) else 1.8) * (1.0 + 0.1 * math.sin(self._pulse))
                grad = QRadialGradient(QPointF(px, py), glow_r)
                c_in = QColor(col)
                c_in.setAlpha(int((155 if (is_sel or is_hov) else 85) * depth_factor))
                c_out = QColor(col)
                c_out.setAlpha(0)
                grad.setColorAt(0.0, c_in)
                grad.setColorAt(1.0, c_out)
                p.setBrush(QBrush(grad))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(px, py), glow_r, glow_r)

            fill = QColor(col)
            fill.setAlpha(int((55 if dimmed else 235) * depth_factor))
            p.setBrush(QBrush(fill))
            if is_sel or is_hov:
                p.setPen(QPen(QColor(C.WHITE), 1.8))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(px, py), r, r)

            # Afficher les labels uniquement quand utile pour garder la sphère aérée et lisible
            show_lbl = (
                is_sel or is_hov or is_nei or matches_filter
                or (nd["cat"] == "hub" and depth_factor > 0.45)
                or (self._zoom >= 1.55 and depth_factor > 0.72)
            )
            if show_lbl:
                tcol = QColor(C.WHITE if (is_sel or is_hov) else "#cbd5e1")
                tcol.setAlpha(int((45 if dimmed else 235) * depth_factor))
                p.setPen(tcol)
                p.drawText(
                    QRectF(px - 80, py + r + 2, 160, 16),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    nd["label"],
                )

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._moved = False
            self._press_pos = e.position()
            self._last_mouse = e.position()

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._dragging:
            delta = pos - self._last_mouse
            if (pos - self._press_pos).manhattanLength() > 4:
                self._moved = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._yaw += delta.x() * 0.008
            self._pitch = max(-1.45, min(1.45, self._pitch + delta.y() * 0.008))
            self._last_mouse = pos
            self.update()
            return

        hit = self._hit_test(pos)
        if hit != self._hover_id:
            self._hover_id = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.OpenHandCursor)
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging and not self._moved:
            hit = self._hit_test(e.position())
            if hit:
                self._selected_id = hit
                self.node_selected.emit(hit)
        self._dragging = False
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover_id else Qt.CursorShape.OpenHandCursor)
        self.update()

    def wheelEvent(self, e) -> None:
        factor = 1.12 if e.angleDelta().y() > 0 else 0.89
        self._zoom = max(0.40, min(3.0, self._zoom * factor))
        self.update()


class KnowledgeGraphView(QWidget):
    """Panneau complet : barre de recherche + sphère 3D Obsidian + inspecteur."""

    close_requested = pyqtSignal()
    refresh_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            f"background: rgba(8, 11, 18, 250); border: 2px solid {C.PRI}; border-radius: 10px;"
        )
        self._data: dict = {}
        self._by_id: dict[str, dict] = {}
        self._adj: dict[str, list[str]] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._title = QLabel("🕸️  BASE DE CONNAISSANCE 3D (OBSIDIAN)")
        self._title.setFont(hud_font(12, QFont.Weight.Bold))
        self._title.setStyleSheet("color: #ffe066; background: transparent; border: none;")
        hdr.addWidget(self._title)

        self._stats = QLabel("")
        self._stats.setFont(px_font(11))
        self._stats.setStyleSheet("color: #2dd4bf; background: transparent; border: none;")
        hdr.addWidget(self._stats, 1)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Filtrer un nœud (GRAAD, TCF, Chafia, Ringover)...")
        self._search.setFixedWidth(270)
        self._search.setFixedHeight(26)
        self._search.setFont(px_font(11))
        self._search.setStyleSheet(
            f"QLineEdit {{ background: {C.PANEL2}; color: {C.WHITE}; border: 1px solid {C.BORDER_B}; "
            f"border-radius: 4px; padding: 2px 8px; }}"
        )
        hdr.addWidget(self._search)

        self._spin_btn = UIButton("⟳ ROTATION : ON")
        self._spin_btn.setFixedHeight(26)
        self._spin_btn.setFont(px_font(10))
        self._spin_btn.setStyleSheet(btn_css("primary", align="center"))
        hdr.addWidget(self._spin_btn)

        ref_btn = UIButton("↻")
        ref_btn.setFixedSize(28, 26)
        ref_btn.setFont(px_font(12))
        ref_btn.setToolTip("Actualiser le graphe 3D")
        ref_btn.setStyleSheet(btn_css("dim", align="center"))
        ref_btn.clicked.connect(self.refresh_requested.emit)
        hdr.addWidget(ref_btn)

        close_btn = UIButton("✕")
        close_btn.setFixedSize(28, 26)
        close_btn.setFont(px_font(12))
        close_btn.setStyleSheet(btn_css("dim", align="center"))
        close_btn.clicked.connect(self.close_requested.emit)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        # Légende
        legend = QLabel(
            "● Or : Hubs   ● Turquoise : Documents RAG   ● Lavande : Mémoire   "
            "● Bleu : Agents IA   ● Rose : Modules/Plugins   ● Violet : Formations   "
            "(Glisser = Tourner en 3D | Molette = Zoom | Clic = Inspecter)"
        )
        legend.setFont(px_font(10))
        legend.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        lay.addWidget(legend)

        # Corps : Sphère 3D à gauche + Inspecteur à droite
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setStyleSheet("QSplitter { background: transparent; border: none; }")

        self.canvas = GraphCanvas3D()
        split.addWidget(self.canvas)

        insp = QWidget()
        insp.setStyleSheet("background: transparent; border: none;")
        insp_l = QVBoxLayout(insp)
        insp_l.setContentsMargins(8, 0, 0, 0)
        insp_l.setSpacing(6)

        self._node_title = QLabel("Sélectionnez un nœud 3D")
        self._node_title.setFont(hud_font(11, QFont.Weight.Bold))
        self._node_title.setWordWrap(True)
        self._node_title.setStyleSheet("color: #ffe066; background: transparent; border: none;")
        insp_l.addWidget(self._node_title)

        self._node_meta = QLabel("")
        self._node_meta.setFont(px_font(10))
        self._node_meta.setStyleSheet("color: #2dd4bf; background: transparent; border: none;")
        insp_l.addWidget(self._node_meta)

        self._node_body = QTextEdit()
        self._node_body.setReadOnly(True)
        self._node_body.setFrameShape(QFrame.Shape.NoFrame)
        self._node_body.setStyleSheet(
            f"QTextEdit {{ background: {C.PANEL2}; border: 1px solid {C.BORDER}; border-radius: 4px; "
            f"color: {C.TEXT}; font-family: {DISPLAY_CSS}; font-size: 13px; padding: 8px; }}"
        )
        insp_l.addWidget(self._node_body, 1)

        links_lbl = QLabel("🔗 Nœuds liés (cliquer pour pivoter vers lui) :")
        links_lbl.setFont(px_font(10))
        links_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        insp_l.addWidget(links_lbl)

        self._links_list = QListWidget()
        self._links_list.setFixedHeight(130)
        self._links_list.setFont(px_font(11))
        self._links_list.setStyleSheet(f"""
            QListWidget {{
                background: {C.PANEL2}; color: #2dd4bf;
                border: 1px solid {C.BORDER}; border-radius: 4px; padding: 2px;
            }}
            QListWidget::item {{ padding: 4px 6px; }}
            QListWidget::item:selected {{ background: {C.PRI_DIM}; color: {C.WHITE}; }}
        """)
        insp_l.addWidget(self._links_list)

        split.addWidget(insp)
        split.setSizes([660, 340])
        lay.addWidget(split, 1)

        self.canvas.node_selected.connect(self._on_node_selected)
        self._search.textChanged.connect(self.canvas.set_filter)
        self._links_list.itemClicked.connect(self._on_link_clicked)
        self._spin_btn.clicked.connect(self._toggle_spin)

    def _toggle_spin(self) -> None:
        on = self.canvas.toggle_auto_rotate()
        self._spin_btn.setText("⟳ ROTATION : ON" if on else "⟳ ROTATION : OFF")
        self._spin_btn.setStyleSheet(btn_css("primary" if on else "dim", align="center"))

    def load_data(self, data: dict, focus_query: str = "") -> None:
        self._data = data
        nodes = data.get("nodes") or []
        edges = data.get("edges") or []
        self._by_id = {n["id"]: n for n in nodes}
        self._adj = {n["id"]: [] for n in nodes}
        for a, b in edges:
            if a in self._adj and b in self._adj:
                self._adj[a].append(b)
                self._adj[b].append(a)
        st = data.get("stats") or {}
        self._stats.setText(f"{st.get('total_nodes', 0)} nœuds 3D · {st.get('total_edges', 0)} liens")
        if focus_query:
            self._search.setText(focus_query)
        self.canvas.set_graph(data, focus_query=focus_query)

    def _on_node_selected(self, nid: str) -> None:
        nd = self._by_id.get(nid)
        if not nd:
            return
        self._node_title.setText(nd["label"])
        self._node_meta.setText(nd.get("meta") or nd.get("cat", ""))
        self._node_body.setPlainText(nd.get("content") or "")

        self._links_list.clear()
        for nb_id in self._adj.get(nid, []):
            nb = self._by_id.get(nb_id)
            if nb:
                item_txt = f"→ {nb['label']}  [{nb.get('meta', nb.get('cat', ''))}]"
                self._links_list.addItem(item_txt)
                self._links_list.item(self._links_list.count() - 1).setData(Qt.ItemDataRole.UserRole, nb_id)

    def _on_link_clicked(self, item) -> None:
        nid = item.data(Qt.ItemDataRole.UserRole)
        if nid:
            self.canvas.focus_node(nid)
