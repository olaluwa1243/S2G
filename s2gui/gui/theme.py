"""Light / dark / follow-the-system look, remembered between runs."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

from . import store

MODES = ("system", "light", "dark")
LABELS = {"system": "🌓 Theme: system", "light": "☀️ Theme: light", "dark": "🌙 Theme: dark"}
ACCENT = "#2f81f7"


def _dark() -> QPalette:
    p = QPalette()
    c = {
        QPalette.ColorRole.Window: "#1e2227", QPalette.ColorRole.WindowText: "#e6e6e6",
        QPalette.ColorRole.Base: "#16191d", QPalette.ColorRole.AlternateBase: "#22262c",
        QPalette.ColorRole.ToolTipBase: "#2b3036", QPalette.ColorRole.ToolTipText: "#e6e6e6",
        QPalette.ColorRole.PlaceholderText: "#7d8590", QPalette.ColorRole.Text: "#e6e6e6",
        QPalette.ColorRole.Button: "#2b3036", QPalette.ColorRole.ButtonText: "#e6e6e6",
        QPalette.ColorRole.BrightText: "#ff7b72", QPalette.ColorRole.Link: "#58a6ff",
        QPalette.ColorRole.LinkVisited: "#bc8cff", QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.Light: "#3a4049",
        QPalette.ColorRole.Midlight: "#30353c", QPalette.ColorRole.Mid: "#24282e",
        QPalette.ColorRole.Dark: "#121417", QPalette.ColorRole.Shadow: "#000000",
    }
    for role, col in c.items():
        p.setColor(role, QColor(col))
    off = QPalette.ColorGroup.Disabled
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(off, role, QColor("#6e7681"))
    p.setColor(off, QPalette.ColorRole.Button, QColor("#24282e"))
    return p


def system_is_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def current() -> str:
    m = store.setting("theme", "system")
    return m if m in MODES else "system"


def is_dark(mode: str | None = None) -> bool:
    mode = mode or current()
    return mode == "dark" or (mode == "system" and system_is_dark())


def apply(app, mode: str | None = None) -> str:
    """Paint the whole app. Returns the mode used."""
    mode = mode or current()
    app.setStyle("Fusion")
    app.setPalette(_dark() if is_dark(mode) else app.style().standardPalette())
    return mode


def cycle(app) -> str:
    """system -> light -> dark -> system, saved."""
    mode = MODES[(MODES.index(current()) + 1) % len(MODES)]
    store.set_setting("theme", mode)
    apply(app, mode)
    return mode


def follow_system(app) -> None:
    """Re-paint when the desktop flips light/dark (only matters in "system" mode)."""
    try:
        app.styleHints().colorSchemeChanged.connect(lambda *_: current() == "system" and apply(app))
    except Exception:
        pass
