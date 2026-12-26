"""S2G's design system: colour tokens, type, and one stylesheet for the whole app.

Everything visual comes from the tokens below, so light and dark stay consistent and
every text/background pair is checked for readable contrast (WCAG AA) in the tests.
"""
from __future__ import annotations

from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT_FILES = ("Inter-Regular.otf", "Inter-SemiBold.otf")
FONT_FAMILY = "Inter"
FALLBACK_FONTS = '"Inter", "Segoe UI", "Cantarell", "Noto Sans", "DejaVu Sans", sans-serif'
MONO_FONTS = '"JetBrains Mono", "Cascadia Mono", "DejaVu Sans Mono", "Consolas", monospace'

DARK = {
    "bg": "#0d1117", "sidebar": "#0a0d12", "surface": "#161b22", "surface2": "#1f262e",
    "border": "#30363d", "border_strong": "#484f58",
    "text": "#e6edf3", "muted": "#8b949e", "disabled": "#6e7681",
    "accent": "#3fb950", "accent_hover": "#56d364", "accent_text": "#04130a", "accent_dim": "#12261a",
    "select": "#238636", "select_text": "#ffffff",
    "link": "#58a6ff", "focus": "#388bfd",
    "danger": "#f85149", "warn": "#d29922", "ok": "#3fb950",
}
LIGHT = {
    "bg": "#f6f8fa", "sidebar": "#ffffff", "surface": "#ffffff", "surface2": "#eef1f4",
    "border": "#d0d7de", "border_strong": "#afb8c1",
    "text": "#1f2328", "muted": "#59636e", "disabled": "#8c959f",
    "accent": "#1a7f37", "accent_hover": "#2da44e", "accent_text": "#ffffff", "accent_dim": "#dafbe1",
    "select": "#1a7f37", "select_text": "#ffffff",
    "link": "#0969da", "focus": "#0969da",
    "danger": "#cf222e", "warn": "#9a6700", "ok": "#1a7f37",
}

# pairs that must stay readable: (foreground, background, minimum contrast)
CONTRAST_PAIRS = [
    ("text", "bg", 7.0), ("text", "surface", 7.0), ("text", "surface2", 4.5), ("muted", "bg", 4.5),
    ("muted", "surface", 4.5), ("muted", "sidebar", 4.5), ("accent_text", "accent", 4.5),
    ("select_text", "select", 4.5), ("accent", "bg", 3.0), ("accent", "sidebar", 3.0), ("link", "bg", 4.5),
    ("danger", "bg", 3.0), ("text", "sidebar", 7.0),
]


def tokens(dark: bool) -> dict:
    return DARK if dark else LIGHT


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio between two #rrggbb colours (1 to 21)."""
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


_fonts_loaded = False


def load_fonts() -> bool:
    """Register the bundled typeface once. Returns True if it is available."""
    global _fonts_loaded
    from PySide6.QtGui import QFontDatabase
    if not _fonts_loaded:
        for f in FONT_FILES:
            p = ASSETS / f
            if p.is_file():
                QFontDatabase.addApplicationFont(str(p))
        _fonts_loaded = True
    return FONT_FAMILY in QFontDatabase.families()


def palette(t: dict):
    from PySide6.QtGui import QColor, QPalette
    R, G = QPalette.ColorRole, QPalette.ColorGroup
    p = QPalette()
    roles = {
        R.Window: t["bg"], R.WindowText: t["text"], R.Base: t["surface"], R.AlternateBase: t["surface2"],
        R.ToolTipBase: t["surface2"], R.ToolTipText: t["text"], R.PlaceholderText: t["muted"],
        R.Text: t["text"], R.Button: t["surface2"], R.ButtonText: t["text"], R.BrightText: t["danger"],
        R.Link: t["link"], R.LinkVisited: t["link"], R.Highlight: t["select"], R.HighlightedText: t["select_text"],
        R.Light: t["border_strong"], R.Midlight: t["border"], R.Mid: t["border"], R.Dark: t["sidebar"],
        R.Shadow: "#000000",
    }
    for role, col in roles.items():
        p.setColor(role, QColor(col))
    for role in (R.Text, R.ButtonText, R.WindowText):
        p.setColor(G.Disabled, role, QColor(t["disabled"]))
    return p


def stylesheet(t: dict) -> str:
    """One stylesheet for every window. Pages set properties (primary, tile, role) instead of colours."""
    return f"""
* {{ font-family: {FALLBACK_FONTS}; }}
QToolTip {{ background: {t['surface2']}; color: {t['text']}; border: 1px solid {t['border']};
            padding: 5px 9px; border-radius: 6px; }}

QPushButton {{ background: {t['surface2']}; color: {t['text']}; border: 1px solid {t['border']};
               border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['surface']}; }}
QPushButton:focus {{ border-color: {t['focus']}; }}
QPushButton:disabled {{ color: {t['disabled']}; background: {t['surface']}; border-color: {t['border']}; }}
QPushButton[primary="true"] {{ background: {t['accent']}; color: {t['accent_text']}; border-color: {t['accent']};
                               font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton[primary="true"]:disabled {{ background: {t['surface2']}; color: {t['disabled']};
                                        border-color: {t['border']}; }}
QPushButton:flat {{ background: transparent; border: none; color: {t['accent']}; padding: 4px 8px; }}
QPushButton:flat:hover {{ color: {t['accent_hover']}; text-decoration: underline; }}

QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 8px;
    padding: 6px 10px; selection-background-color: {t['select']}; selection-color: {t['select_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QTextBrowser:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {t['focus']}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {t['disabled']}; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['border']};
                               selection-background-color: {t['select']}; outline: 0; }}
QPlainTextEdit, QTextEdit {{ font-family: {MONO_FONTS}; }}

QCheckBox, QRadioButton {{ spacing: 8px; }}
QLabel[role="muted"] {{ color: {t['muted']}; }}
QLabel[mono="true"] {{ font-family: {MONO_FONTS}; font-size: 12px; }}
QFrame#sidebar QPushButton[active="true"] {{ border-left: 3px solid {t['accent']}; border-top-left-radius: 2px; border-bottom-left-radius: 2px; }}
QToolButton[tile="true"]:hover {{ border-color: {t['accent']}; }}
QLabel[role="title"] {{ font-size: 26px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="section"] {{ font-size: 12px; font-weight: 600; color: {t['muted']}; letter-spacing: 1px; }}

QToolButton[tile="true"] {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']};
                            border-radius: 12px; padding: 12px; }}
QToolButton[tile="true"]:hover {{ border-color: {t['accent']}; background: {t['surface2']}; }}
QToolButton[tile="true"]:focus {{ border-color: {t['focus']}; }}

#sidebar {{ background: {t['sidebar']}; border-right: 1px solid {t['border']}; }}
#sidebar QPushButton {{ text-align: left; background: transparent; border: none; border-radius: 8px;
                        padding: 9px 12px; color: {t['text']}; }}
#sidebar QPushButton:hover {{ background: {t['surface2']}; text-decoration: none; }}
#sidebar QPushButton:focus {{ background: {t['surface2']}; }}
#sidebar QPushButton[active="true"] {{ background: {t['accent_dim']}; color: {t['accent']}; font-weight: 600; }}
#sidebar QPushButton[quiet="true"] {{ color: {t['muted']}; font-size: 12px; padding: 6px 12px; }}
#sidebar QPushButton[quiet="true"]:hover {{ color: {t['text']}; }}
#sidebar QLabel {{ background: transparent; }}

QMenu {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t['select']}; color: {t['select_text']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 5px 8px; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['border_strong']}; border-radius: 4px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {t['muted']}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['border_strong']}; border-radius: 4px; min-width: 36px; margin: 2px 0; }}
QScrollBar::handle:horizontal:hover {{ background: {t['muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QProgressBar {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 6px;
                text-align: center; color: {t['text']}; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 5px; }}
QStatusBar {{ color: {t['muted']}; }}

QTabWidget::pane {{ border: 1px solid {t['border']}; border-radius: 8px; top: -1px; background: {t['bg']}; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 8px 16px; border: none;
                border-bottom: 2px solid transparent; margin-right: 4px; }}
QTabBar::tab:selected {{ color: {t['text']}; border-bottom: 2px solid {t['accent']}; font-weight: 600; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
QTableWidget, QListWidget {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 8px;
                             gridline-color: {t['border']}; alternate-background-color: {t['bg']};
                             selection-background-color: {t['select']}; selection-color: {t['select_text']}; outline: 0; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {t['accent_dim']}; color: {t['text']}; }}
QHeaderView::section {{ background: {t['surface2']}; color: {t['muted']}; border: none;
                        border-bottom: 1px solid {t['border']}; padding: 6px 10px; font-weight: 600; }}
QFrame[step="true"] {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}
QFrame[step="true"][state="running"] {{ border-color: {t['accent']}; background: {t['accent_dim']}; }}
QFrame[step="true"][state="running"][beat="true"] {{ border-color: {t['accent_hover']}; }}
QFrame[step="true"][state="warn"] {{ border-color: {t['warn']}; }}
QPlainTextEdit[mono="true"] {{ font-family: {MONO_FONTS}; font-size: 12px; }}
QFrame[step="true"][state="ok"] {{ border-color: {t['border_strong']}; }}
QFrame[step="true"][state="failed"] {{ border-color: {t['danger']}; }}
QFrame[step="true"] QLabel {{ background: transparent; }}
QGroupBox {{ border: 1px solid {t['border']}; border-radius: 10px; margin-top: 12px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {t['muted']}; }}
"""
