"""One card widget for app and chain tiles: big icon, bold name, quiet status lines."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolButton, QVBoxLayout


class Card(QToolButton):
    """Clickable like a button, drawn like a card. `.text()` gives the words on it (for tests and tooltips)."""

    def __init__(self, icon: str, title: str, status: str = "", detail: str = "", tip: str = "", parent=None):
        super().__init__(parent)
        self._parts = [p for p in (f"{icon}", title, status, detail) if p]
        self.setProperty("tile", True)
        self.setProperty("keep_emoji", True)      # its text() is a summary, never a label to turn into an icon
        self.setToolTip(tip)
        self.setMinimumSize(190, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        col = QVBoxLayout(self)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(2)
        from .icons import glyph
        ic = glyph(icon, 26, "accent")
        nm = QLabel(title)
        nm.setStyleSheet("font-size: 14px; font-weight: 600; background: transparent;")
        nm.setWordWrap(True)
        col.addWidget(ic)
        col.addWidget(nm)
        col.addSpacing(4)
        for line in (status, detail):
            if line:
                lb = QLabel(self._elide(line))
                lb.setProperty("role", "muted")
                lb.setStyleSheet("font-size: 12px; background: transparent;")
                col.addWidget(lb)
        col.addStretch(1)
        for lb in self.findChildren(QLabel):
            lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            if lb is not ic:
                lb.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        col.setAlignment(ic, Qt.AlignmentFlag.AlignLeft)

    @staticmethod
    def _elide(s: str, n: int = 34) -> str:
        return s if len(s) <= n else s[:n - 1] + "…"

    def text(self) -> str:  # type: ignore[override]
        return "\n".join(self._parts)
