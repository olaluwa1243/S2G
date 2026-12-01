"""The 📖 Help & manual window: the script's own --help, its man page, or S2G's generated manual."""
from __future__ import annotations

import html
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QTabWidget, QTextBrowser, QVBoxLayout)

from ..analyzer.report import Report
from ..runner import manual


class HelpDialog(QDialog):
    """Non-modal, so it can sit next to the form while you fill it in."""
    man_ready = Signal(object)  # manual.ManPage or None, from a worker thread

    def __init__(self, report: Report, parent=None):
        super().__init__(parent)
        self.report = report
        name = manual.names(report)[0] if manual.names(report) else "script"
        self.setWindowTitle(f"Help: {name}")
        self.resize(820, 640)
        lay = QVBoxLayout(self)

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.tabs = QTabWidget()
        self.help_view = QPlainTextEdit()
        self.help_view.setReadOnly(True)
        self.help_view.setFont(mono)
        self.help_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.man_view = QTextBrowser()
        self.man_view.setFont(mono)
        self.man_view.setOpenExternalLinks(True)
        self.tabs.addTab(self.help_view, "--help")
        self.tabs.addTab(self.man_view, "📕 Manual")
        lay.addWidget(self.tabs, 1)

        bar = QHBoxLayout()
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find… (Enter = next, Shift+Enter = previous)")
        self.find.setClearButtonEnabled(True)
        self.find.returnPressed.connect(lambda: self.find_next())
        QShortcut(QKeySequence("Shift+Return"), self.find, activated=lambda: self.find_next(back=True))
        QShortcut(QKeySequence.StandardKey.Find, self, activated=lambda: (self.find.setFocus(),
                                                                         self.find.selectAll()))
        self.status = QLabel()
        self.status.setStyleSheet("color: gray;")
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bar.addWidget(self.find, 1)
        bar.addWidget(self.status)
        bar.addWidget(close)
        lay.addLayout(bar)

        self.has_help = manual.has_help(report)
        if not self.has_help:
            self.help_view.setPlainText(
                "This script doesn't have a --help option "
                f"(it reads its input {'with questions while running' if report.interface == 'input' else 'another way'}).\n"
                "See the Manual tab for everything S2G found.")
            self.tabs.setCurrentWidget(self.man_view)
        else:
            self.help_view.setPlainText("Getting its --help…")
        self.man_view.setHtml("<p style='color:gray'>Looking for a manual…</p>")
        self.man_ready.connect(self._show_man)
        threading.Thread(target=lambda: self.man_ready.emit(self._safe_find()), daemon=True).start()

    # ----------------------------------------------------------------- content
    def _safe_find(self) -> Optional[manual.ManPage]:
        try:
            return manual.find_man(self.report)
        except Exception:
            return None

    def _show_man(self, page: Optional[manual.ManPage]) -> None:
        if page is None:
            self.man_view.setHtml(manual.generated_manual(self.report))
            self.tabs.setTabText(1, "📕 Manual (by S2G)")
            return
        self.tabs.setTabText(1, f"📕 man {page.title}")
        self.man_view.setHtml(
            f"<p style='color:gray'>Manual page {html.escape(page.title)}, {html.escape(page.where)}.</p>"
            f"<pre>{html.escape(page.text)}</pre>")

    def log(self, line: str) -> None:
        """Setup progress while its environment gets ready (first time only)."""
        if self.help_view.toPlainText().startswith("Getting its --help"):
            self.help_view.appendPlainText(line)

    def set_help(self, text: str, ok: bool = True) -> None:
        self.help_view.setPlainText(text if text.strip() else
                                    "It didn't print anything for --help.")
        if not ok:
            self.tabs.setTabText(0, "--help ⚠")

    # ----------------------------------------------------------------- search
    def find_next(self, back: bool = False) -> bool:
        text = self.find.text()
        view = self.tabs.currentWidget()
        if not text:
            self.status.setText("")
            return False
        flags = QTextDocument.FindFlag.FindBackward if back else QTextDocument.FindFlag(0)
        found = view.find(text, flags)
        if not found:  # wrap around
            cur = view.textCursor()
            cur.movePosition(cur.MoveOperation.End if back else cur.MoveOperation.Start)
            view.setTextCursor(cur)
            found = view.find(text, flags)
        self.status.setText("" if found else "Not found")
        return found
