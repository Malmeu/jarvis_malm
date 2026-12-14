"""gui/holo_board.py — Tableau de Commande Hologramme unifié pour JARVIS.

Regroupe tous les menus, modes, modules, outils réseau et réglages dans une
console holographique translucide en grille (style Minority Report / Iron Man).
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gui.style import UIButton, btn_css, hud_font, px_font
from gui.theme import C


class HoloCommandBoard(QWidget):
    """Console holographique unifiée regroupant toutes les commandes de JARVIS."""

    action_triggered = pyqtSignal(str)
    close_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tiles: dict[str, tuple[UIButton, str, str]] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet("background: transparent;")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # En-tête holographique
        hdr = QFrame()
        hdr.setStyleSheet(
            f"QFrame {{ background: rgba(6, 24, 38, 0.52); "
            f"border: 1px solid {C.PRI}; border-radius: 12px; }}"
        )
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(14, 10, 14, 10)

        title = QLabel("💠  TABLEAU DE COMMANDE HOLOGRAMME // JARVIS")
        title.setFont(hud_font(13, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {C.PRI}; border: none; background: transparent;")
        h_lay.addWidget(title)
        h_lay.addStretch(1)

        sub = QLabel("Tous les menus, modules et outils centralisés")
        sub.setFont(px_font(10))
        sub.setStyleSheet(f"color: {C.TEXT_DIM}; border: none; background: transparent;")
        h_lay.addWidget(sub)
        h_lay.addSpacing(12)

        close_btn = UIButton("✕  FERMER")
        close_btn.setFixedHeight(28)
        close_btn.setFont(px_font(10))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(btn_css("dim", align="center"))
        close_btn.clicked.connect(self.close_requested.emit)
        h_lay.addWidget(close_btn)
        root.addWidget(hdr)

        # Zone scrollable en grille
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        grid = QGridLayout(container)
        grid.setSpacing(12)
        grid.setContentsMargins(2, 2, 6, 2)

        sections = [
            (
                "🎙️  CONTRÔLE & AFFICHAGE HUD",
                [
                    ("vision", "👁  Vision & Émotions", "Suivi regard + analyse d'émotions", True),
                    ("copilot", "🤫  Mode Souffleur", "Réponses silencieuses sur le HUD", True),
                    ("immersion", "🖥️  Mode Immersion", "Visage à gauche + YouTube & Actu IA", False),
                    ("minority", "💠  Thème Minority Report", "Interface transparente futuriste", True),
                    ("detach_head", "👤  Détacher la Tête", "Visage flottant sur vos fenêtres", False),
                    ("fullscreen", "⛶  Plein Écran [F11]", "Basculer le mode plein écran", False),
                ],
            ),
            (
                "🌐  RÉSEAU, CAMÉRAS & APPELS",
                [
                    ("net_map", "🗺️  Map Réseau 3D (HUD)", "Carte 3D des PC & caméras en direct", False),
                    ("net_scan", "📡  Scanner le Réseau", "Détecter les appareils Wi-Fi / LAN", False),
                    ("printers", "🖨️  Imprimantes Réseau", "État des imprimantes CUPS / IPP", False),
                    ("ringover", "📞  Ringover Live", "Appels en cours & transcriptions", False),
                    ("remote", "📱  Accès Téléphone", "Tableau de bord mobile & QR code", False),
                    ("mute", "🎙  Micro On / Off [F4]", "Couper ou activer le microphone", True),
                ],
            ),
            (
                "🧠  CONNAISSANCE & MODULES",
                [
                    ("kg", "🕸️  Base de Connaissance", "Graphe 3D interactif façon Obsidian", False),
                    ("jrv_disc", "💿  Insérer Disque (.JRV)", "Charger un paquet de données .jrv", False),
                    ("illico", "🎓  Module Illico", "Activer le module Illico / prospection", False),
                    ("secure_academy", "🛡️  Module Secure Academy", "Activer le module Secure Academy", False),
                    ("kebiche_mode", "👩‍💼  Mode Kebiche Romaissa", "Suivi & simulation Secure Academy (Kebiche)", False),
                    ("sahli_mode", "👩‍💼  Mode Sahli Hanane", "Suivi & simulation Secure Academy (Sahli)", False),
                    ("quiz", "📝  Générateur de Quiz", "Lancer un quiz interactif sur le HUD", False),
                    ("interrupt", "⏹  Interrompre [ESC]", "Stopper la parole en cours", False),
                ],
            ),
            (
                "⚙  MOTEUR IA & PARAMÈTRES",
                [
                    ("providers", "⚡  Engine & Providers", "Groq, Gemini, OpenAI TTS, Piper...", False),
                    ("controls", "🎛️  Contrôles Rapides", "Audio, voix, apparence, brief", False),
                    ("setup", "⚙  Paramètres Généraux", "Clés API, nom, démarrage auto", False),
                ],
            ),
        ]

        for idx, (sec_title, items) in enumerate(sections):
            card = self._build_section_card(sec_title, items)
            row, col = divmod(idx, 2)
            grid.addWidget(card, row, col)

        scroll.setWidget(container)
        root.addWidget(scroll, stretch=1)

    def _build_section_card(self, title: str, items: list[tuple[str, str, str, bool]]) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: rgba(6, 22, 36, 0.56); "
            f"border: 1px solid {C.PRI_DIM}; border-radius: 12px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)

        lbl = QLabel(title)
        lbl.setFont(hud_font(10, QFont.Weight.Bold))
        lbl.setStyleSheet(f"color: {C.PRI}; border: none; background: transparent;")
        lay.addWidget(lbl)

        btn_grid = QGridLayout()
        btn_grid.setSpacing(8)
        for i, (act_id, text, tip, is_toggle) in enumerate(items):
            btn = UIButton(text)
            btn.setFixedHeight(38)
            btn.setFont(px_font(11))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.setStyleSheet(btn_css("dim", align="center"))
            btn.clicked.connect(lambda _=False, a=act_id: self._on_tile_clicked(a))
            r, c = divmod(i, 2)
            btn_grid.addWidget(btn, r, c)
            self._tiles[act_id] = (btn, text, "toggle" if is_toggle else "action")
        lay.addLayout(btn_grid)
        lay.addStretch(1)
        return card

    def _on_tile_clicked(self, action_id: str) -> None:
        self.action_triggered.emit(action_id)

    def sync_states(self, states: dict[str, bool]) -> None:
        """Met à jour l'état ON/OFF visuel des tuiles basculables."""
        for act_id, active in (states or {}).items():
            entry = self._tiles.get(act_id)
            if not entry:
                continue
            btn, base_text, kind = entry
            if kind == "toggle":
                btn.setText(f"{base_text} : {'ON' if active else 'OFF'}")
                btn.setStyleSheet(btn_css("primary" if active else "dim", align="center"))
