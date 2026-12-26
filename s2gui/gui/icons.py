"""Line icons for S2G's own interface (Lucide, ISC licence, see assets/icons/LICENSE-lucide.txt).

Icons are drawn from SVG into a pixmap in the current theme's colour, so they follow dark, light
and system. Emoji stay only where a person chose them (their own app and chain icons).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
_cache: dict[tuple, QPixmap] = {}


def available() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.svg"))


def exists(name: str) -> bool:
    return bool(name) and (DIR / f"{name}.svg").is_file()


def pixmap(name: str, color: str, size: int = 18, dpr: float = 2.0) -> QPixmap:
    """The icon as a pixmap in `color` (any CSS colour). Missing icons give an empty pixmap, never an error."""
    key = (name, color, size, dpr)
    if key in _cache:
        return _cache[key]
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)
    f = DIR / f"{name}.svg"
    if f.is_file():
        try:
            svg = f.read_text(encoding="utf-8").replace("currentColor", color)
            r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            p = QPainter(px)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r.render(p, QRectF(0, 0, size, size))
            p.end()
        except (OSError, ValueError):
            pass
    _cache[key] = px
    return px


def theme_color(kind: str = "muted") -> str:
    """A colour from the current theme: text, muted, accent, danger, accent_text."""
    from . import design, theme
    try:
        return design.tokens(theme.applied_dark())[kind]
    except Exception:
        return design.DARK.get(kind, "#8b949e")


def icon(name: str, kind: str = "muted", size: int = 18) -> QIcon:
    return QIcon(pixmap(name, theme_color(kind), size))


def set_icon(btn: QAbstractButton, name: str, kind: str = "muted", size: int = 18) -> None:
    """Put a themed icon on a button. It is re-tinted whenever the theme changes."""
    btn.setProperty("icon_name", name)
    btn.setProperty("icon_kind", kind)
    btn.setProperty("icon_size", size)
    btn.setIcon(icon(name, kind, size))
    from PySide6.QtCore import QSize
    btn.setIconSize(QSize(size, size))


def label(name: str, kind: str = "muted", size: int = 18) -> QLabel:
    lb = QLabel()
    lb.setFixedSize(size + 2, size + 2)
    lb.setPixmap(pixmap(name, theme_color(kind), size))
    lb.setProperty("icon_name", name)
    lb.setProperty("icon_kind", kind)
    lb.setProperty("icon_size", size)
    lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return lb


def retint_label(lb: QLabel, name: str, kind: str, size: Optional[int] = None) -> None:
    size = size or int(lb.property("icon_size") or 18)
    lb.setProperty("icon_name", name)
    lb.setProperty("icon_kind", kind)
    lb.setProperty("icon_size", size)
    lb.setPixmap(pixmap(name, theme_color(kind), size))


def refresh_all() -> None:
    """After a theme change: redraw every themed icon in the colours of the new theme."""
    _cache.clear()
    app = QApplication.instance()
    if not app:
        return
    # Walk the live widget trees from the top-level windows. QApplication.allWidgets() can hand back
    # widgets that are already being destroyed, and touching those crashed the test run on CI.
    from PySide6.QtWidgets import QWidget
    from shiboken6 import isValid
    seen = []
    for top in app.topLevelWidgets():
        if isValid(top):
            seen.append(top)
            seen.extend(top.findChildren(QWidget))
    for w in seen:
        if not isValid(w):
            continue
        name = w.property("icon_name")
        if not name:
            continue
        kind, size = w.property("icon_kind") or "muted", int(w.property("icon_size") or 18)
        if isinstance(w, QAbstractButton):
            w.setIcon(icon(name, kind, size))
        elif isinstance(w, QLabel):
            w.setPixmap(pixmap(name, theme_color(kind), size))


# ── emoji S2G used to draw its own interface with, and the icon that replaces each ──────────────
GLYPHS = {
    "🏠": "house", "📂": "folder-open", "📁": "folder", "🗂": "folders", "🔗": "link-2", "📖": "book-open",
    "⚡": "zap", "🛠": "wrench", "🧰": "briefcase", "🤖": "bot", "🔄": "refresh-cw", "💬": "message-square",
    "ℹ": "info", "▶": "play", "⏹": "square", "🧪": "flask-conical", "📄": "file-text", "🔍": "search",
    "🔎": "search", "＋": "plus", "➕": "plus", "🗑": "trash-2", "⚠": "triangle-alert", "✅": "circle-check",
    "❌": "circle-x", "💥": "circle-x", "🧹": "eraser", "📥": "download", "🚀": "rocket", "🧩": "puzzle",
    "⚙": "settings-2", "🛡": "shield-check", "🔀": "shuffle", "📡": "radar", "🛰": "radar", "🌐": "globe",
    "📬": "mail", "📧": "mail", "🖼": "image", "📊": "chart-column", "🎵": "music", "🎬": "clapperboard",
    "🔑": "key-round", "🔒": "lock", "💾": "save", "⏭": "skip-forward", "⏳": "loader", "🌓": "monitor",
    "☀": "sun", "🌙": "moon", "🖥": "monitor", "📋": "copy", "📝": "file-text", "🔧": "wrench",
    "✓": "check", "✗": "x", "✕": "x", "🔌": "zap", "⬇": "download", "⬆": "upload", "↻": "rotate-cw", "→": "arrow-right", "📦": "package", "🐍": "terminal", "💻": "terminal",
}
_VS = "\ufe0f\u200d"
_ICON_STATE_KIND = {"circle-check": "accent", "circle-x": "danger", "triangle-alert": "warn"}


def lead(text: str) -> tuple[str, str]:
    """(the leading symbol, the rest) of a label like '🏠  Home'. The symbol is '' if there isn't one."""
    t = text.lstrip()
    if not t:
        return "", text
    ch = t[0]
    base = ch if ch in GLYPHS else ""
    if not base and (ord(ch) >= 0x2190 and not ch.isalnum()):      # any other symbol or emoji
        base = ch
    if not base:
        return "", text
    rest = t[1:].lstrip(_VS + " \u00a0")
    return base, rest


def for_symbol(sym: str) -> str:
    return GLYPHS.get(sym, "")


def auto_button(btn: QAbstractButton) -> None:
    """Turn '🏠  Home' on a button into a themed icon plus 'Home'. Buttons that already have an icon are left alone."""
    if btn.property("icon_name") or btn.property("keep_emoji"):
        return
    sym, rest = lead(btn.text())
    name = for_symbol(sym)
    if not sym:
        return
    if name:
        kind = "accent_text" if btn.property("primary") else ("muted" if btn.property("quiet") else "text")
        btn.setText(rest)
        set_icon(btn, name, kind, 18)
    # an unknown symbol is left as it is rather than lost


def auto_action(act) -> None:
    sym, rest = lead(act.text())
    name = for_symbol(sym)
    if name and not act.icon().name() and act.icon().isNull():
        act.setText(rest)
        act.setIcon(icon(name, "text", 16))


def glyph(sym_or_name: str, size: int = 24, kind: str = "accent") -> QLabel:
    """A label for an app or chain icon: S2G's own default emoji become line icons, a person's own emoji stay as they chose."""
    name = sym_or_name if exists(sym_or_name) else for_symbol(lead(sym_or_name)[0] or sym_or_name[:1])
    if name and exists(name):
        return label(name, kind, size)
    lb = QLabel(sym_or_name)
    lb.setStyleSheet(f"font-size: {int(size * 0.85)}px; background: transparent;")
    lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return lb


def glyph_icon(sym_or_name: str, kind: str = "accent", size: int = 18) -> QIcon:
    name = sym_or_name if exists(sym_or_name) else for_symbol(lead(sym_or_name)[0] or sym_or_name[:1])
    return icon(name, kind, size) if name and exists(name) else QIcon()


def strip_title(title: str) -> str:
    sym, rest = lead(title)
    return rest if sym else title


from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QMenu, QWidget  # noqa: E402


class Polisher(QObject):
    """Installed once on the app: whenever a window, dialog or menu is shown, swap emoji on its buttons,
    menu items and title for icons. New dialogs get the same look without being touched one by one."""

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QEvent.Type.Show:
            try:
                if isinstance(obj, QMenu):
                    for a in obj.actions():
                        auto_action(a)
                elif isinstance(obj, QAbstractButton):
                    auto_button(obj)              # a button added after its window was already shown
                elif isinstance(obj, QWidget) and obj.isWindow():
                    if obj.windowTitle():
                        t = strip_title(obj.windowTitle())
                        if t != obj.windowTitle():
                            obj.setWindowTitle(t)
                    for b in obj.findChildren(QAbstractButton):
                        auto_button(b)
            except RuntimeError:
                pass                      # a widget that was deleted while the event was queued
        return False


_polisher: Optional[Polisher] = None


def install(app) -> None:
    global _polisher
    if _polisher is None:
        _polisher = Polisher(app)
        app.installEventFilter(_polisher)


_STATUS_KIND = {"circle-check": "ok", "circle-x": "danger", "triangle-alert": "warn", "info": "muted",
                "square": "muted", "loader": "accent"}


from PySide6.QtWidgets import QHBoxLayout  # noqa: E402


class StatusLine(QWidget):
    """A message with a small coloured icon in front. Give it the same text the old emoji labels got:
    a leading ✅ ⚠️ ❌ 💥 ⏹️ ℹ️ becomes the matching icon, anything else is plain text."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.mark = QLabel()
        self.mark.setFixedSize(18, 18)
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.msg = QLabel()
        lay.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.msg, 1)
        self._text = ""
        self.setText(text)

    def setWordWrap(self, on: bool) -> None:  # noqa: N802
        self.msg.setWordWrap(on)

    def setTextInteractionFlags(self, flags) -> None:  # noqa: N802
        self.msg.setTextInteractionFlags(flags)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text
        sym, rest = lead(text)
        name = for_symbol(sym) if sym else ""
        if name and exists(name):
            self.msg.setText(rest)
            retint_label(self.mark, name, _STATUS_KIND.get(name, "muted"), 16)
            self.mark.show()
        else:
            self.msg.setText(text)
            self.mark.hide()
        self.setVisible(bool(text))
