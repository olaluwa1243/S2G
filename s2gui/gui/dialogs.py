"""About S2G, and the welcome you get the first time you open it."""
from __future__ import annotations

import platform
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser,
                               QVBoxLayout)

from .. import __version__
from .. import sandbox as sb
from .. import osinfo
from . import ICON, launcher_paths, store, theme

REPO = "https://github.com/olaluwa1243/S2G"


def system_info() -> str:
    """Plain text for bug reports."""
    import PySide6
    from PySide6.QtCore import qVersion
    from ..envbuilder import data_dir
    ok, why = sb.availability()
    import os
    lines = [
        f"S2G {__version__}",
        f"Python {platform.python_version()} ({sys.executable})",
        f"PySide6 {PySide6.__version__}, Qt {qVersion()}",
        f"OS: {platform.platform()}",
        (f"Desktop: Windows / Qt platform {QGuiApplication.platformName()}" if osinfo.IS_WINDOWS else
         f"Desktop: {os.environ.get('XDG_CURRENT_DESKTOP', '?')} / {os.environ.get('XDG_SESSION_TYPE', '?')}"
         f" / Qt platform {QGuiApplication.platformName()}"),
        f"Sandbox: {'bubblewrap ready' if ok else 'off: ' + why}",
        f"Theme: {theme.current()} ({'dark' if theme.is_dark() else 'light'})",
        f"AppImage: {os.environ.get('APPIMAGE', 'no')}",
        f"Data: {data_dir()}",
    ]
    return "\n".join(lines)


def _logo(size: int = 72) -> QLabel:
    lbl = QLabel()
    lbl.setPixmap(QIcon(str(ICON)).pixmap(size, size))
    return lbl


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About S2G")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(_logo())
        head = QLabel(f"<div style='font-size:26px;font-weight:800'>S2G</div>"
                      f"<div>Script to GUI · version {__version__}</div>"
                      "<div style='color:gray'>Run any command line tool without the terminal.</div>")
        top.addWidget(head, 1)
        lay.addLayout(top)
        about = QLabel(
            "S2G reads a Python tool, builds a form for its options, installs what it needs in its own "
            "environment and runs it in a sandbox, so you never have to touch the command line."
            f"<br><br><a href='{REPO}'>GitHub</a> · <a href='mailto:oolayade@yahoo.com'>oolayade@yahoo.com</a>"
            "<br><br><span style='color:gray'>Made by Olayade Omobolarinwa · MIT License</span>")
        about.setWordWrap(True)
        about.setOpenExternalLinks(True)
        about.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        lay.addWidget(about)
        self.info = QTextBrowser()
        self.info.setPlainText(system_info())
        self.info.setMaximumHeight(150)
        lay.addWidget(self.info)
        row = QHBoxLayout()
        self.copy_btn = QPushButton("📋 Copy system info")
        self.copy_btn.setToolTip("Paste this into a bug report")
        self.copy_btn.clicked.connect(self._copy)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        self.feedback_btn = QPushButton("💬 Feedback")
        self.feedback_btn.clicked.connect(self._feedback)
        self.update_btn = QPushButton("🔄 Check for updates")
        self.update_btn.clicked.connect(self._updates)
        row.addWidget(self.copy_btn)
        row.addWidget(self.update_btn)
        row.addWidget(self.feedback_btn)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)

    def _feedback(self) -> None:
        from .feedback_dialog import FeedbackDialog
        FeedbackDialog(self).exec()

    def _updates(self) -> None:
        from .update_dialog import UpdateDialog
        UpdateDialog(self).exec()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(system_info())
        self.copy_btn.setText("✔ Copied")


STEPS = [
    ("📂", "Open a tool", "Pick a .py file, drop a folder on the window, or paste a GitHub link."),
    ("📝", "Fill in the form", "S2G reads the tool and turns its options into a form. "
                              "📖 Help & manual shows its --help and man page."),
    ("▶", "Run it", "It installs what the tool needs by itself and runs it in a 🛡️ sandbox. "
                   "Tools you can type into get a built-in terminal."),
    ("📌", "Pin it", "Turn a tool you use a lot into an app on Home, with your settings saved."),
]


class WelcomeDialog(QDialog):
    """First launch only. Nothing in it is required: Let's go just closes it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to S2G")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        top = QHBoxLayout()
        top.addWidget(_logo(64))
        top.addWidget(QLabel("<div style='font-size:24px;font-weight:800'>Welcome to S2G 👋</div>"
                             "<div style='color:gray'>Python tools, minus the terminal.</div>"), 1)
        lay.addLayout(top)
        lay.addSpacing(10)
        for icon, title, text in STEPS:
            row = QHBoxLayout()
            i = QLabel(icon)
            i.setStyleSheet("font-size: 22px;")
            i.setFixedWidth(36)
            t = QLabel(f"<b>{title}</b><br><span style='color:gray'>{text}</span>")
            t.setWordWrap(True)
            row.addWidget(i, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(t, 1)
            lay.addLayout(row)
            lay.addSpacing(4)
        lay.addSpacing(8)

        self.launcher_box = QCheckBox("Add S2G to my Start Menu" if osinfo.IS_WINDOWS else "Add S2G to my app menu")
        has_menu = sys.platform.startswith("linux") or osinfo.IS_WINDOWS
        self.launcher_box.setVisible(has_menu and not launcher_paths()[0].exists())
        self.launcher_box.setChecked(True)
        lay.addWidget(self.launcher_box)

        trow = QHBoxLayout()
        trow.addWidget(QLabel("Look:"))
        self.theme_btns = {}
        for mode, label in (("system", "Match my system"), ("light", "☀️ Light"), ("dark", "🌙 Dark")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setStyleSheet(f"QPushButton {{ padding: 4px 10px; }}"
                            f" QPushButton:checked {{ border: 2px solid {theme.ACCENT}; font-weight: bold; }}")
            b.setAutoExclusive(True)
            b.setChecked(theme.current() == mode)
            b.clicked.connect(lambda _=False, m=mode: self._theme(m))
            self.theme_btns[mode] = b
            trow.addWidget(b)
        trow.addStretch(1)
        lay.addLayout(trow)
        lay.addSpacing(10)

        go = QPushButton("Let's go  →")
        go.setDefault(True)
        go.setMinimumHeight(40)
        go.setStyleSheet("QPushButton { font-size: 15px; font-weight: bold; background: #2d7d46;"
                         " color: white; border-radius: 6px; padding: 0 22px; }")
        go.clicked.connect(self.accept)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(go)
        lay.addLayout(brow)
        self.finished.connect(self._done)

    def _theme(self, mode: str) -> None:
        from PySide6.QtWidgets import QApplication
        store.set_setting("theme", mode)
        theme.apply(QApplication.instance(), mode)

    def _done(self, *_):
        store.set_setting("welcomed", __version__)
        if self.launcher_box.isVisibleTo(self) and self.launcher_box.isChecked():
            from . import install_launcher
            try:
                install_launcher()
            except OSError:
                pass


def should_welcome() -> bool:
    return not store.setting("welcomed")


def should_show_about() -> bool:
    """New users get the About page once, right after the welcome."""
    return not store.setting("about_seen")


def first_run(parent=None) -> None:
    """Welcome, then About. Each shows once per user."""
    if should_welcome():
        WelcomeDialog(parent).exec()
    if should_show_about():
        store.set_setting("about_seen", __version__)
        AboutDialog(parent).exec()
