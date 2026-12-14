"""gui/style.py — the look: type, colour mixing, shapes, button styles.

Everything visual that more than one panel needs lives here, so the interface
has one voice. The look is macOS in dark mode: the system typeface, neutral
greys that get lighter as surfaces stack, one accent colour used sparingly,
continuous rounded corners, hairline separators, words in normal case.

Type. No font files ship with the app: each role names a list of families and
Qt takes the first one the system has. Figures use tabular digits of the same
face, so they do not jitter while they change.

Colour. Stylesheets only ever use the palette's own hex values, because the
live re-theme (theme.retheme_all_widgets) works by replacing those exact
strings. Anything mixed or translucent is painted, and painting reads the
palette at paint time, so it re-themes for free.
"""
from __future__ import annotations

import math
import re
import sys

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QFont, QPolygonF
from PyQt6.QtWidgets import QLabel, QPushButton

from gui.theme import C, is_minority, is_light

if sys.platform == "darwin":
    DISPLAY_FAMILIES = [".AppleSystemUIFont", "Helvetica Neue"]
    MONO_FAMILIES = ["Menlo", "Courier New"]
elif sys.platform == "win32":
    DISPLAY_FAMILIES = ["Segoe UI Variable", "Segoe UI"]
    MONO_FAMILIES = ["Cascadia Mono", "Consolas", "Courier New"]
else:
    DISPLAY_FAMILIES = ["Inter", "Noto Sans", "DejaVu Sans"]
    MONO_FAMILIES = ["DejaVu Sans Mono", "Courier New"]
DISPLAY_CSS = ", ".join(f"'{f}'" for f in DISPLAY_FAMILIES) + ", sans-serif"
MONO_CSS = ", ".join(f"'{f}'" for f in MONO_FAMILIES) + ", monospace"


def _tabular(f: QFont) -> None:
    """Equal-width digits, where this Qt can ask for them (6.7+)."""
    try:
        f.setFeature(QFont.Tag("tnum"), 1)
    except Exception:
        pass


def _apply_weight(f: QFont, weight) -> None:
    if weight is None:
        return
    try:
        if int(getattr(weight, "value", weight)) < 0:
            return
    except (TypeError, ValueError):
        return
    f.setWeight(weight)


def hud_font(size: float, weight=None, italic: bool = False) -> QFont:
    """The display face at a point size — the drop-in for the old
    QFont("Courier New", size, weight). Two points larger: the sizes were
    chosen for wide letters, and 9–11 pt is the smallest macOS itself uses."""
    f = QFont()
    f.setFamilies(DISPLAY_FAMILIES)
    f.setPointSizeF(float(size) + 2.0)
    _apply_weight(f, weight)
    f.setItalic(bool(italic))
    return f


def mono_font(size: float, weight=None) -> QFont:
    """A monospace at a point size, for keys, codes and columns of figures."""
    f = QFont()
    f.setFamilies(MONO_FAMILIES)
    f.setPointSizeF(float(size))
    _apply_weight(f, weight)
    return f


def px_font(px: float, weight=QFont.Weight.Normal, mono: bool = False,
            spacing: float = 0.0) -> QFont:
    """A face at a pixel size, for painted widgets that lay text out by pixel.

    `mono` asks for figures that line up: the same face with tabular digits.
    `spacing` is accepted for the callers written for spaced capitals and not
    applied — the system face sets its own tracking."""
    f = QFont()
    f.setFamilies(DISPLAY_FAMILIES)
    f.setPixelSize(max(1, int(px)))
    _apply_weight(f, weight)
    if mono:
        _tabular(f)
    return f


# ── words ────────────────────────────────────────────────────────────────────
_KEEP = {"CPU", "GPU", "API", "URL", "HUD", "PDF", "USB", "TTS", "STT", "LLM", "MCP", "JARVIS",
         "ESC", "LVII", "LVI"}
_SPECIAL = {"MACOS": "macOS", "WIFI": "Wi-Fi", "WI-FI": "Wi-Fi", "OPENAI": "OpenAI"}
_GLYPH = re.compile(r"^[^\w\s\[(\"'+\-]{1,3}\s{1,3}(?=\w)")


def nice(text) -> str:
    """An ALL-CAPS interface label in title case, without its leading glyph.

    Only strings with no lowercase letter are touched, so anything a person
    wrote is left as it is. Words of three letters or fewer and words with
    digits stay put — they are acronyms, keys and codes."""
    t = str(text if text is not None else "")
    if not any(ch.isalpha() for ch in t) or any(ch.islower() for ch in t):
        return t
    t = _GLYPH.sub("", t)

    def word(m):
        w = m.group(0)
        if w in _SPECIAL:
            return _SPECIAL[w]
        if w in _KEEP or any(ch.isdigit() for ch in w):
            return w
        if len(w) <= 3 and w not in ("OFF", "ON", "MIC", "LOG", "THE", "AND", "FOR", "NEW",
                                     "OR", "MY", "OWN", "BY", "VIA", "A", "ADD", "SET", "YOU", "ALL", "NOT", "TO"):
            return w
        return w[0] + w[1:].lower()
    return re.sub(r"[^\W_]+(?:[-’'][^\W_]+)*", word, t)


class UILabel(QLabel):
    """A QLabel for interface wording (see `nice`)."""

    def __init__(self, *args, **kw):
        if args and isinstance(args[0], str):
            args = (nice(args[0]), *args[1:])
        super().__init__(*args, **kw)

    def setText(self, text):                  # noqa: N802 - Qt naming
        super().setText(nice(text))


class UIButton(QPushButton):
    """A QPushButton for interface wording (see `nice`)."""

    def __init__(self, *args, **kw):
        if args and isinstance(args[0], str):
            args = (nice(args[0]), *args[1:])
        super().__init__(*args, **kw)

    def setText(self, text):                  # noqa: N802 - Qt naming
        super().setText(nice(text))


def blend(col, a: float, base=None) -> QColor:
    """`col` mixed onto the background (or `base`) by `a` — opaque, so it is
    drawn on the raster engine's fast path."""
    col, bg = QColor(col), QColor(base if base is not None else C.BG)
    k = max(0.0, min(1.0, float(a)))
    return QColor(int(bg.red() + (col.red() - bg.red()) * k),
                  int(bg.green() + (col.green() - bg.green()) * k),
                  int(bg.blue() + (col.blue() - bg.blue()) * k))


def with_alpha(col, a: float) -> QColor:
    c = QColor(col)
    c.setAlphaF(max(0.0, min(1.0, float(a))))
    return c


def surface(level: float) -> QColor:
    """A neutral surface: the background lifted towards the text colour by
    `level` — lighter in dark mode, and, more gently, darker in light mode,
    where the same step is far more visible."""
    if is_light():
        return blend(C.WHITE, level * 0.6, C.PANEL)
    return blend(C.WHITE, level)


def rounded(r: QRectF, radius: float) -> QPolygonF:
    """A continuous-corner rectangle (a superellipse corner, not an arc — the
    curvature eases in and out of the straight edge)."""
    rad = max(0.0, min(radius * 1.25, r.width() / 2, r.height() / 2))
    pts = []
    for cx, cy, a0 in ((r.right() - rad, r.top() + rad, -90), (r.right() - rad, r.bottom() - rad, 0),
                       (r.left() + rad, r.bottom() - rad, 90), (r.left() + rad, r.top() + rad, 180)):
        for i in range(13):
            a = math.radians(a0 + i * 7.5)
            ca, sa = math.cos(a), math.sin(a)
            e = 2 / 2.5
            pts.append(QPointF(cx + math.copysign(abs(ca) ** e, ca) * rad,
                               cy + math.copysign(abs(sa) ** e, sa) * rad))
    return QPolygonF(pts)


def chamfer(r: QRectF, cut: float, corners=("tl", "br")) -> QPolygonF:
    """The panel shape. It was a rectangle with corners cut at 45°; the name
    and signature stay for the callers, the corners are round now."""
    return rounded(r, cut)


def chamfer_45(r: QRectF, cut: float = 12.0) -> QPolygonF:
    """Futuristic 45-degree chamfered sci-fi polygon for Minority Report mode."""
    x1, y1, x2, y2 = r.left(), r.top(), r.right(), r.bottom()
    c = min(cut, r.width() * 0.25, r.height() * 0.25)
    return QPolygonF([
        QPointF(x1 + c, y1), QPointF(x2 - c, y1),
        QPointF(x2, y1 + c), QPointF(x2, y2 - c),
        QPointF(x2 - c, y2), QPointF(x1 + c, y2),
        QPointF(x1, y2 - c), QPointF(x1, y1 + c),
    ])


def btn_css(kind: str = "dim", align: str = "left") -> str:
    """Stylesheet for a drawer/panel button.

    kind: "primary" (the main action), "dim" (ordinary), "on" / "off" (a switch),
    "choice" (one of two equal options — neither reads as disabled)."""
    if is_minority():
        base = f"text-align: {align}; padding: 0 12px; border-radius: 3px; letter-spacing: 0.6px;"
        if kind == "primary":
            return f"""
                QPushButton {{ background: rgba(56, 214, 255, 42); color: {C.WHITE}; border: 1px solid {C.PRI}; {base} }}
                QPushButton:hover {{ background: rgba(56, 214, 255, 85); border-color: {C.WHITE}; }}
                QPushButton:disabled {{ background: {C.PANEL2}; color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}"""
        colour = {"on": C.GREEN, "choice": C.WHITE, "off": C.TEXT_DIM}.get(kind, C.TEXT)
        return f"""
            QPushButton {{ background: rgba(7, 20, 34, 180); color: {colour}; border: 1px solid {C.BORDER}; {base} }}
            QPushButton:hover {{ background: rgba(56, 214, 255, 28); border-color: {C.PRI}; color: {C.WHITE}; }}"""

    base = (f"text-align: {align}; padding: 0 12px; border-radius: 8px; border: none;")
    if kind == "primary":
        return f"""
            QPushButton {{ background: {C.PRI}; color: #fefefe; {base} }}
            QPushButton:hover {{ background: {C.PRI_DIM}; }}
            QPushButton:disabled {{ background: {C.PANEL2}; color: {C.TEXT_DIM}; }}"""
    colour = {"on": C.GREEN, "choice": C.WHITE, "off": C.TEXT_DIM}.get(kind, C.TEXT)
    return f"""
        QPushButton {{ background: {C.PANEL2}; color: {colour}; {base} }}
        QPushButton:hover {{ background: {C.BORDER}; color: {C.WHITE if kind != 'on' else C.GREEN}; }}
        QPushButton:pressed {{ background: {C.BORDER_B}; }}
        QPushButton:disabled {{ color: {C.TEXT_DIM}; }}"""


def scroll_css() -> str:
    return f"""
        QScrollBar:vertical {{ background: transparent; width: 6px; border: none; margin: 2px 0; }}
        QScrollBar::handle:vertical {{ background: {C.BORDER_B}; min-height: 24px; border-radius: 3px; }}
        QScrollBar::handle:vertical:hover {{ background: {C.TEXT_DIM}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QScrollBar:horizontal {{ height: 0; }}"""
