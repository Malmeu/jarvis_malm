"""gui/theme.py — Palette, typography and the configuration values every part of the HUD reads.

Split out of ui.py in Mark LVII; behaviour unchanged."""
from __future__ import annotations

import json
import math
import os
import platform
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}

# Qt's video backend prints the ffmpeg stream banner — codec, bitrate, the
# whole signed googlevideo URL — to the console for every stream it opens. That
# is two screenfuls per video, it looks like an error to anyone reading the log,
# and it puts a URL carrying the viewer's IP address into a terminal people
# paste into bug reports. Silenced here, before Qt initialises its logging.
# An explicit setting from the user is left alone.
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false")

from PyQt6.QtCore import (
    QEasingCurve, QLineF, QMimeData, QObject, QParallelAnimationGroup, QPointF,
    QPoint, QPropertyAnimation, QRect, QRectF, QSize, QSizeF, Qt, QTimer,
    QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QDragEnterEvent, QDropEvent, QFont,
    QFontDatabase, QKeySequence, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient, QShortcut, QTextCharFormat, QTextCursor,
)
# Video playback for the HUD. Part of PyQt6, so it costs no new dependency —
# but the multimedia plugins are a separate piece of the Qt install and can be
# absent on a stripped-down system, so a failure here disables one feature
# rather than stopping JARVIS from starting.
try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtMultimediaWidgets import QGraphicsVideoItem
    HAVE_VIDEO = True
except Exception as _e:            # noqa: BLE001 - reported, never fatal
    QAudioOutput = QMediaPlayer = QGraphicsVideoItem = None
    HAVE_VIDEO = False
    print(f"[Video] playback unavailable ({_e}) — the HUD will not show video.")

from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QGraphicsScene, QGraphicsView, QGraphicsPixmapItem,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QProgressBar, QSlider,
)

try:
    from core.avatar import HoloAvatar
except Exception:      # pragma: no cover — HUD must never die over cosmetics
    HoloAvatar = None


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR   = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"


def _read_full_config() -> dict:
    """Read api_keys.json config dict. Returns {} on any error."""
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


# Single source of truth for the release name — the window title, the header
# badge and the readme must never disagree again.
APP_VERSION  = "MARK LVII"
APP_PROTOCOL = APP_VERSION.split()[-1]

_DEFAULT_W, _DEFAULT_H = 980, 700
_MIN_W,     _MIN_H     = 820, 580
_LEFT_W  = 148
_RIGHT_W = 340

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


class C:
    BG        = "#0f0f11"
    PANEL     = "#1c1c1e"
    PANEL2    = "#2a2a2d"
    BORDER    = "#38383b"
    BORDER_B  = "#4a4a4e"
    BORDER_A  = "#3f3f43"
    PRI       = "#0a84ff"
    PRI_DIM   = "#3d8ee6"
    PRI_GHO   = "#12304f"
    ACC       = "#ff9f0a"
    ACC2      = "#ffd60a"
    GREEN     = "#30d158"
    GREEN_D   = "#248a3d"
    RED       = "#ff453a"
    MUTED_C   = "#ff375f"
    TEXT      = "#e6e6eb"
    TEXT_DIM  = "#8e8e93"
    TEXT_MED  = "#b0b0b6"
    WHITE     = "#ffffff"
    DARK      = "#161618"
    BAR_BG    = "#2c2c2e"


# Keys tied to the accent colour — status colours (ACC, GREEN, RED…) stay fixed
_HUE_LINKED = (
    "BG", "PANEL", "PANEL2", "BORDER", "BORDER_B", "BORDER_A",
    "PRI", "PRI_DIM", "PRI_GHO", "TEXT", "TEXT_DIM", "TEXT_MED",
    "WHITE", "DARK", "BAR_BG",
)
_PALETTE_DEFAULTS: dict[str, str] = {k: getattr(C, k) for k in _HUE_LINKED}

# ── appearance: dark or light ────────────────────────────────────────────────
# Every colour on C, per appearance. Within one palette no two keys may share a
# value: the live re-theme rewrites stylesheets by replacing hex strings, and
# two keys on one string could not be told apart afterwards.
_ALL_KEYS = tuple(k for k in vars(C) if k.isupper())
_DARK: dict[str, str] = {k: getattr(C, k) for k in _ALL_KEYS}
_LIGHT: dict[str, str] = {
    "BG": "#ececf1", "PANEL": "#fdfdfe", "PANEL2": "#e9e9ee", "DARK": "#f6f6f9",
    "BORDER": "#d6d6dc", "BORDER_B": "#b9b9c1", "BORDER_A": "#c9c9d0",
    "PRI": "#007aff", "PRI_DIM": "#0062cc", "PRI_GHO": "#d9eaff", "BAR_BG": "#e2e2e8",
    "ACC": "#e07a00", "ACC2": "#b98900", "GREEN": "#1f9d43", "GREEN_D": "#2fb457",
    "RED": "#d92c22", "MUTED_C": "#d81e4a",
    "TEXT": "#2c2c30", "TEXT_DIM": "#6f6f77", "TEXT_MED": "#515158", "WHITE": "#1d1d1f",
}
_MINORITY: dict[str, str] = {
    "BG": "#030912", "PANEL": "#071422", "PANEL2": "#0b1d30", "DARK": "#040c16",
    "BORDER": "#12456b", "BORDER_B": "#28b8ff", "BORDER_A": "#1a6a9c",
    "PRI": "#38d6ff", "PRI_DIM": "#1f9ad6", "PRI_GHO": "#0d314d", "BAR_BG": "#0d2236",
    "ACC": "#ff8c1a", "ACC2": "#ffd24c", "GREEN": "#2ce69b", "GREEN_D": "#199e68",
    "RED": "#ff4757", "MUTED_C": "#ff3b6b",
    "TEXT": "#d8f3ff", "TEXT_DIM": "#6ba3c7", "TEXT_MED": "#9ecae6", "WHITE": "#f0fbff",
}
APPEARANCES = ("dark", "light", "minority", "auto")
_appearance = "dark"


def system_is_light() -> bool:
    """What the operating system is set to, as far as Qt can tell."""
    app = QApplication.instance()
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Light
    except Exception:
        return False


def is_light() -> bool:
    return _appearance == "light"


def is_minority() -> bool:
    return _appearance == "minority"


def apply_appearance(name: str, accent: str = "") -> str:
    """Put the dark or light palette on C (`auto` follows the system), then the
    user's accent if they chose one. Returns the appearance now in use.

    The system's own widgets — the title bar, menus, file dialogs — follow."""
    global _appearance
    app = QApplication.instance()
    try:
        app.styleHints().setColorScheme({"dark": Qt.ColorScheme.Dark, "light": Qt.ColorScheme.Light}
                                        .get(name, Qt.ColorScheme.Unknown))
    except Exception:
        pass                         # before Qt 6.8: the window itself still changes
    if name == "auto":
        name = "light" if system_is_light() else "dark"
    if name == "minority":
        _appearance = "minority"
        pal = _MINORITY
    elif name == "light":
        _appearance = "light"
        pal = _LIGHT
    else:
        _appearance = "dark"
        pal = _DARK
    for k, v in pal.items():
        setattr(C, k, v)
    for k in _HUE_LINKED:
        _PALETTE_DEFAULTS[k] = getattr(C, k)
    accent = chosen_ui_color(accent)
    if accent != DEFAULT_UI_COLOR:
        apply_ui_accent(accent)
    return _appearance

DEFAULT_UI_COLOR = _PALETTE_DEFAULTS["PRI"]

# The HUD's cyan, the default before the macOS look. A config that holds it
# never chose a colour — it only has the old default written out.
LEGACY_UI_COLOR = "#00d4ff"


def chosen_ui_color(value) -> str:
    """The accent colour the user picked, or the default."""
    v = str(value or "").strip().lower()
    return DEFAULT_UI_COLOR if v in ("", LEGACY_UI_COLOR) else v


def apply_ui_accent(accent_hex: str) -> bool:
    """
    Re-derives the whole teal-family palette from the chosen accent colour
    (hue shift — brightness/saturation ratios are preserved, design stays intact).
    Painted elements (HUD, waveform, metrics) pick up the new colour on the next
    frame; stylesheet-based panels pick it up when they are rebuilt.
    """
    import colorsys

    accent_hex = (accent_hex or "").strip().lower()
    if not (accent_hex.startswith("#") and len(accent_hex) == 7):
        return False
    try:
        int(accent_hex[1:], 16)
    except ValueError:
        return False

    def _hsv(h: str) -> tuple[float, float, float]:
        r = int(h[1:3], 16) / 255
        g = int(h[3:5], 16) / 255
        b = int(h[5:7], 16) / 255
        return colorsys.rgb_to_hsv(r, g, b)

    base_h            = _hsv(_PALETTE_DEFAULTS["PRI"])[0]
    acc_h, acc_s, _av = _hsv(accent_hex)
    dh   = acc_h - base_h
    grey = acc_s < 0.08   # near-grey accent → the whole theme is desaturated

    for key, hex0 in _PALETTE_DEFAULTS.items():
        h, s, v = _hsv(hex0)
        if grey:
            s *= 0.15
        r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
        setattr(C, key, "#{:02x}{:02x}{:02x}".format(
            int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)))
    return True


def current_palette() -> dict[str, str]:
    """A snapshot of the colours currently on class C."""
    return {k: getattr(C, k) for k in _ALL_KEYS}


def retheme_all_widgets(old: dict[str, str], new: dict[str, str]) -> None:
    """
    LIVE full theme change. Replaces the old palette colours with the new ones
    in EVERY widget's stylesheet across the app and repaints them. This way the
    colour change applies INSTANTLY across the whole interface — panels, buttons,
    borders included — not just the painted elements. No restart needed.
    """
    mapping = {old[k].lower(): new[k].lower()
               for k in old if old[k].lower() != new.get(k, old[k]).lower()}
    if not mapping:
        return
    app = QApplication.instance()
    if app is None:
        return
    # One pass over each text, never one pass per colour: the light palette's
    # near-white is the dark palette's text, so replacing colours one after the
    # other would turn a replaced value into the next one.
    rx = re.compile("|".join(re.escape(o) for o in mapping), re.I)

    def swap(text: str) -> str:
        return rx.sub(lambda m: mapping[m.group(0).lower()], text)

    for w in app.allWidgets():
        try:
            ss = w.styleSheet()
            if ss:
                s2 = swap(ss)
                if s2 != ss:
                    w.setStyleSheet(s2)
            if isinstance(w, QTextEdit):
                _recolour_text(w, mapping)
            elif isinstance(w, QLabel) and "#" in w.text():     # rich text spans
                t2 = swap(w.text())
                if t2 != w.text():
                    w.setText(t2)
            w.update()
        except Exception:
            pass


def _recolour_text(edit: QTextEdit, mapping: dict[str, str]) -> None:
    """Text already written keeps its colour in the document, not the
    stylesheet — the log would stay white on white without this."""
    doc = edit.document()
    todo = []
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            fmt = frag.charFormat()
            if fmt.foreground().style() != Qt.BrushStyle.NoBrush:
                new = mapping.get(fmt.foreground().color().name().lower())
                if new:
                    todo.append((frag.position(), frag.length(), new))
            it += 1
        block = block.next()
    for pos, length, colour in todo:
        cur = QTextCursor(doc)
        cur.setPosition(pos)
        cur.setPosition(pos + length, QTextCursor.MoveMode.KeepAnchor)
        f = QTextCharFormat()
        f.setForeground(QBrush(QColor(colour)))
        cur.mergeCharFormat(f)
    # the line the log is still typing
    live = getattr(edit, "_fmt", None)
    if live is not None:
        new = mapping.get(live.foreground().color().name().lower())
        if new:
            live.setForeground(QBrush(QColor(new)))


def qcol(h: str, a: int = 255) -> QColor:
    c = QColor(h); c.setAlpha(a); return c

