"""gui/immersion.py — Panneau Mode Immersion (2 écrans : YouTube + Actualités Tech & IA).

Affiché à droite du visage de JARVIS lorsque tout le reste du HUD est masqué :
1. Écran haut  : Lecteur YouTube intégré auto-piloté par JARVIS (H.264 + AVFoundation).
2. Écran bas   : Flux en direct d'actualités Tech & Intelligence Artificielle.
"""
from __future__ import annotations

from PyQt6.QtCore import QSizeF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QFont, QPixmap
from PyQt6.QtWidgets import (QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout,
                             QLabel, QLineEdit, QListWidget, QSplitter,
                             QVBoxLayout, QWidget)

from gui.style import DISPLAY_CSS, UIButton, btn_css, hud_font, px_font
from gui.theme import C, HAVE_VIDEO, QAudioOutput, QGraphicsVideoItem, QMediaPlayer


class ImmersionPanel(QWidget):
    """Double écran pour le mode Immersion : YouTube (haut) + News Tech/IA (bas)."""

    exit_requested = pyqtSignal()
    play_query_requested = pyqtSignal(str)
    refresh_news_requested = pyqtSignal()
    news_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"background: {C.BG};")
        self._split_audio = False
        self._news_items: list[dict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Barre supérieure discrète pour piloter ou quitter le mode Immersion
        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel("🖥️  MODE IMMERSION — DOUBLE ÉCRAN")
        badge.setFont(hud_font(11, QFont.Weight.Bold))
        badge.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        top.addWidget(badge)
        top.addStretch()

        exit_btn = UIButton("✕  QUITTER IMMERSION")
        exit_btn.setFixedHeight(28)
        exit_btn.setFont(px_font(11))
        exit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        exit_btn.setStyleSheet(btn_css("dim", align="center"))
        exit_btn.clicked.connect(self.exit_requested.emit)
        top.addWidget(exit_btn)
        root.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(8)
        splitter.setStyleSheet(f"""
            QSplitter::handle {{ background: {C.BORDER}; border-radius: 3px; }}
            QSplitter::handle:hover {{ background: {C.PRI}; }}
        """)

        # ── ÉCRAN 1 : YOUTUBE AUTO-PILOTÉ ───────────────────────────────────
        yt_box = QFrame()
        yt_box.setStyleSheet(
            f"QFrame {{ background: rgba(6, 12, 20, 240); border: 1px solid {C.BORDER_B}; border-radius: 8px; }}"
        )
        yt_lay = QVBoxLayout(yt_box)
        yt_lay.setContentsMargins(10, 8, 10, 8)
        yt_lay.setSpacing(6)

        yt_hdr = QHBoxLayout()
        yt_hdr.setSpacing(6)
        self._yt_title = QLabel("📺  ÉCRAN 1 — YOUTUBE (AUTO-PILOTÉ)")
        self._yt_title.setFont(hud_font(10, QFont.Weight.Bold))
        self._yt_title.setStyleSheet(f"color: {C.WHITE}; background: transparent; border: none;")
        yt_hdr.addWidget(self._yt_title, 1)

        self._yt_input = QLineEdit()
        self._yt_input.setPlaceholderText("Rechercher / lancer une vidéo YouTube...")
        self._yt_input.setFixedWidth(230)
        self._yt_input.setFixedHeight(24)
        self._yt_input.setFont(px_font(10))
        self._yt_input.setStyleSheet(
            f"QLineEdit {{ background: {C.PANEL2}; color: {C.WHITE}; border: 1px solid {C.BORDER}; "
            f"border-radius: 3px; padding: 2px 6px; }}"
        )
        self._yt_input.returnPressed.connect(self._on_yt_search)
        yt_hdr.addWidget(self._yt_input)

        self._yt_mute_btn = UIButton("🔇 SON OFF")
        self._yt_mute_btn.setFixedHeight(24)
        self._yt_mute_btn.setFont(px_font(10))
        self._yt_mute_btn.setStyleSheet(btn_css("dim", align="center"))
        self._yt_mute_btn.clicked.connect(self._toggle_mute)
        yt_hdr.addWidget(self._yt_mute_btn)

        self._yt_pause_btn = UIButton("⏸ PAUSE")
        self._yt_pause_btn.setFixedHeight(24)
        self._yt_pause_btn.setFont(px_font(10))
        self._yt_pause_btn.setStyleSheet(btn_css("primary", align="center"))
        self._yt_pause_btn.clicked.connect(self._toggle_pause)
        yt_hdr.addWidget(self._yt_pause_btn)
        yt_lay.addLayout(yt_hdr)

        self._scene = QGraphicsScene()
        self._view = QGraphicsView(self._scene)
        self._view.setStyleSheet("background: #02060b; border: none;")
        self._view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        yt_lay.addWidget(self._view, 1)

        if HAVE_VIDEO:
            self._v_item = QGraphicsVideoItem()
            self._scene.addItem(self._v_item)
            self._v_audio = QAudioOutput()
            self._v_audio.setMuted(True)
            self._v_player = QMediaPlayer()
            self._v_player.setVideoOutput(self._v_item)
            self._v_player.setAudioOutput(self._v_audio)
            self._v_item.nativeSizeChanged.connect(self._fit_video)

            self._s_player = QMediaPlayer()
            self._s_audio = QAudioOutput()
            self._s_audio.setMuted(True)
            self._s_player.setAudioOutput(self._s_audio)

            self._sync_timer = QTimer(self)
            self._sync_timer.setInterval(1000)
            self._sync_timer.timeout.connect(self._sync_audio)
        else:
            self._v_item = None
            self._v_player = None
            self._v_audio = None
            self._s_player = None
            self._s_audio = None
            self._sync_timer = None

        splitter.addWidget(yt_box)

        # ── ÉCRAN 2 : ACTUALITÉS TECH & IA ──────────────────────────────────
        news_box = QFrame()
        news_box.setStyleSheet(
            f"QFrame {{ background: rgba(6, 12, 20, 240); border: 1px solid {C.BORDER_B}; border-radius: 8px; }}"
        )
        news_lay = QVBoxLayout(news_box)
        news_lay.setContentsMargins(10, 8, 10, 8)
        news_lay.setSpacing(6)

        news_hdr = QHBoxLayout()
        news_title = QLabel("🤖  ÉCRAN 2 — ACTUALITÉS TECH & IA EN DIRECT")
        news_title.setFont(hud_font(10, QFont.Weight.Bold))
        news_title.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none;")
        news_hdr.addWidget(news_title, 1)

        ref_news_btn = UIButton("↻ ACTUALISER")
        ref_news_btn.setFixedHeight(24)
        ref_news_btn.setFont(px_font(10))
        ref_news_btn.setStyleSheet(btn_css("primary", align="center"))
        ref_news_btn.clicked.connect(self.refresh_news_requested.emit)
        news_hdr.addWidget(ref_news_btn)
        news_lay.addLayout(news_hdr)

        self._news_list = QListWidget()
        self._news_list.setFont(px_font(11))
        self._news_list.setStyleSheet(f"""
            QListWidget {{
                background: {C.PANEL2}; color: {C.WHITE};
                border: 1px solid {C.BORDER}; border-radius: 4px; padding: 4px;
            }}
            QListWidget::item {{ padding: 6px 8px; border-bottom: 1px solid {C.BORDER}; }}
            QListWidget::item:selected {{ background: {C.PRI_DIM}; color: {C.WHITE}; }}
        """)
        self._news_list.itemClicked.connect(self._on_news_item_clicked)
        news_lay.addWidget(self._news_list, 1)

        splitter.addWidget(news_box)
        splitter.setSizes([430, 250])
        root.addWidget(splitter, 1)

    def _on_yt_search(self) -> None:
        q = self._yt_input.text().strip()
        if q:
            self._yt_input.clear()
            self.play_query_requested.emit(q)

    def play_youtube_stream(self, url: str, audio_url: str = "", title: str = "") -> None:
        if not HAVE_VIDEO or not self._v_player:
            self._yt_title.setText("📺  Lecteur vidéo indisponible dans cette build Qt")
            return
        self._yt_title.setText(f"📺  YOUTUBE — {(title or 'Lecture en cours')[:52]}")
        self._split_audio = bool(audio_url)
        self._v_player.setSource(QUrl(url))
        if self._split_audio and self._s_player:
            self._s_player.setSource(QUrl(audio_url))
        self._v_player.play()
        if self._split_audio and self._s_player:
            self._s_player.play()
            self._sync_timer.start()
        self._yt_pause_btn.setText("⏸ PAUSE")

    def stop_playback(self) -> None:
        if self._sync_timer:
            self._sync_timer.stop()
        for pl in (self._v_player, self._s_player):
            if pl:
                pl.stop()
                pl.setSource(QUrl())

    def _toggle_mute(self) -> None:
        out = self._s_audio if self._split_audio else self._v_audio
        if not out:
            return
        muted = not out.isMuted()
        if self._v_audio:
            self._v_audio.setMuted(muted)
        if self._s_audio:
            self._s_audio.setMuted(muted)
        self._yt_mute_btn.setText("🔇 SON OFF" if muted else "🔊 SON ON")

    def _toggle_pause(self) -> None:
        if not self._v_player:
            return
        playing = self._v_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        for pl in ([self._v_player] + ([self._s_player] if self._split_audio and self._s_player else [])):
            pl.pause() if playing else pl.play()
        self._yt_pause_btn.setText("▶ REPRENDRE" if playing else "⏸ PAUSE")

    def _sync_audio(self) -> None:
        if not (self._split_audio and self._s_player and self._v_player):
            return
        if self._v_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        drift = self._s_player.position() - self._v_player.position()
        if abs(drift) > 300:
            self._s_player.setPosition(self._v_player.position())

    def _fit_video(self, *_a) -> None:
        if not self._v_item or not self._view:
            return
        native = self._v_item.nativeSize()
        if native.isEmpty():
            return
        vp = self._view.viewport().size()
        scale = min(vp.width() / native.width(), vp.height() / native.height())
        self._v_item.setSize(QSizeF(native.width() * scale, native.height() * scale))
        self._scene.setSceneRect(self._v_item.sceneBoundingRect())
        self._view.centerOn(self._v_item)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit_video()

    def set_news(self, items: list[dict]) -> None:
        self._news_items = list(items or [])
        self._news_list.clear()
        if not self._news_items:
            self._news_list.addItem("Aucune actualité chargée pour le moment. Cliquez sur ↻ ACTUALISER.")
            return
        for it in self._news_items:
            src = it.get("source") or "Tech/IA"
            title = it.get("title") or ""
            summary = it.get("summary") or ""
            txt = f"[{src}] {title}" + (f"\n   {summary}" if summary else "")
            self._news_list.addItem(txt)

    def _on_news_item_clicked(self, item) -> None:
        row = self._news_list.row(item)
        if 0 <= row < len(self._news_items):
            it = self._news_items[row]
            self.news_clicked.emit(f"{it.get('title', '')} — {it.get('summary', '')}")
