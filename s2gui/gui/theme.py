"""Light / dark / follow-the-system look, remembered between runs."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication

from . import design, store

MODES = ("dark", "system", "light")
LABELS = {"system": "Theme: system", "light": "Theme: light", "dark": "Theme: dark"}
THEME_ICON = {"system": "monitor", "light": "sun", "dark": "moon"}
ACCENT = design.DARK["accent"]
DEFAULT = "dark"


def system_is_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def current() -> str:
    m = store.setting("theme", DEFAULT)
    return m if m in MODES else DEFAULT


def is_dark(mode: str | None = None) -> bool:
    mode = mode or current()
    return mode == "dark" or (mode == "system" and system_is_dark())


_applied_dark: bool | None = None


def applied_dark() -> bool:
    """Whether the palette painted last was dark (what icons must match), else what the saved mode says."""
    return is_dark() if _applied_dark is None else _applied_dark


def apply(app, mode: str | None = None) -> str:
    """Paint the whole app. Returns the mode used."""
    global _applied_dark
    mode = mode or current()
    dark = is_dark(mode)
    _applied_dark = dark
    t = design.tokens(dark)
    app.setStyle("Fusion")
    if design.load_fonts():
        app.setFont(QFont(design.FONT_FAMILY, 10))
    app.setPalette(design.palette(t))
    app.setStyleSheet(design.stylesheet(t))
    from . import icons
    icons.install(app)
    icons.refresh_all()
    return mode


def cycle(app) -> str:
    """dark -> system -> light -> dark, saved."""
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
