"""🧰 Tool shelf window."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from .. import shelf


class ShelfDialog(QDialog):
    add_tool = Signal(str)     # GitHub link to hand to the normal "fetch" flow

    def __init__(self, parent=None, tools=None):
        super().__init__(parent)
        self.setWindowTitle("🧰 Tool shelf")
        self.resize(640, 560)
        self.tools = tools if tools is not None else shelf.load()
        lay = QVBoxLayout(self)
        intro = QLabel("Well-known open source tools. <b>➕ Add</b> downloads one, checks it and builds its form. "
                       "Use them only on systems you own or have permission to test.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search tools…")
        self.search.setClearButtonEnabled(True)
        self.cat = QComboBox()
        self.cat.addItem("All categories", "")
        for c in shelf.categories(self.tools):
            self.cat.addItem(c, c)
        row.addWidget(self.search, 1)
        row.addWidget(self.cat)
        lay.addLayout(row)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll, 1)
        self.status = QLabel()
        self.status.setStyleSheet("color: gray;")
        self.refresh_btn = QPushButton("↻ Get the newest list")
        self.refresh_btn.clicked.connect(self._refresh)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.refresh_btn)
        lay.addLayout(foot)
        self.search.textChanged.connect(self._fill)
        self.cat.currentIndexChanged.connect(self._fill)
        self._fill()

    def _fill(self) -> None:
        body = QWidget()
        v = QVBoxLayout(body)
        shown = shelf.search(self.tools, self.search.text(), self.cat.currentData() or "")
        self.rows = []
        for t in shown:
            f = QFrame()
            f.setFrameShape(QFrame.Shape.StyledPanel)
            h = QHBoxLayout(f)
            txt = QLabel(f"<b>{t.name}</b> <span style='color:gray'>· {t.category}</span><br>{t.about}"
                         + (f"<br><span style='color:gray'>ℹ️ {t.note}</span>" if t.note else ""))
            txt.setWordWrap(True)
            src = QPushButton("source")
            src.setFlat(True)
            src.setCursor(Qt.CursorShape.PointingHandCursor)
            src.setToolTip(t.repo)
            src.clicked.connect(lambda _=False, u=t.repo: QDesktopServices.openUrl(QUrl(u)))
            add = QPushButton("➕ Add")
            add.setStyleSheet("QPushButton { background: #2d7d46; color: white; border-radius: 6px; padding: 6px 14px; }")
            add.clicked.connect(lambda _=False, u=t.repo: self._add(u))
            h.addWidget(txt, 1)
            h.addWidget(src)
            h.addWidget(add)
            v.addWidget(f)
            self.rows.append((t, add))
        if not shown:
            v.addWidget(QLabel("Nothing matches that."))
        v.addStretch(1)
        self.scroll.setWidget(body)

    def _add(self, url: str) -> None:
        self.add_tool.emit(url)
        self.accept()

    def _refresh(self) -> None:
        try:
            n = shelf.refresh()
        except Exception as e:  # noqa: BLE001  no internet etc: keep what we have
            self.status.setText(f"⚠️ Couldn't get the newest list ({type(e).__name__}). Using the saved one.")
            return
        self.tools = shelf.load()
        self.status.setText(f"✅ {n} tools in the list.")
        self._fill()
