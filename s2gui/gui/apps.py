"""Saved apps: scripts pinned to Home with a name, an icon and their last settings."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QSizePolicy,
                               QLineEdit, QMenu, QToolButton, QVBoxLayout, QWidget)

from . import store

ICONS = ["🧩", "🌐", "🔎", "🛡️", "📡", "🕵️", "🖼️", "📄", "📊", "🎵", "🎬", "🗂️", "🤖", "⚙️", "🔑", "📬"]

_ICON_RULES = [
    (r"dns|domain|whois|subdomain|nmap|port|network|wifi|ble|bluetooth|scan", "📡"),
    (r"osint|sherlock|username|social|holehe|people|dork|pagodo", "🔎"),
    (r"pentest|audit|vuln|exploit|security|hash|crack", "🛡️"),
    (r"http|url|web|scrap|crawl|requests|bs4|beautifulsoup|selenium", "🌐"),
    (r"image|photo|pillow|PIL|resize|thumbnail|png|jpg", "🖼️"),
    (r"pdf|docx|excel|openpyxl|csv|report", "📄"),
    (r"pandas|matplotlib|plot|chart|numpy", "📊"),
    (r"audio|mp3|music|sound|pydub", "🎵"),
    (r"video|ffmpeg|youtube|yt_dlp|moviepy|mp4", "🎬"),
    (r"file|folder|rename|organi[sz]e|backup|sort", "🗂️"),
    (r"openai|anthropic|llm|gpt|claude|torch|transformers|ml\b", "🤖"),
    (r"mail|smtp|imap|email", "📬"),
    (r"password|token|key|encrypt|crypto", "🔑"),
]


def guess_icon(report, name: str = "") -> str:
    hay = " ".join([name, Path(report.script).stem, report.options_from or "",
                    " ".join(d.import_name for d in report.dependencies)])
    hay += " " + " ".join(f.name for f in report.inputs)
    for pattern, icon in _ICON_RULES:
        if re.search(pattern, hay, re.I):
            return icon
    return "🧩"


def suggest_name(script: str, origin: Optional[dict]) -> str:
    """dnsrecon/__main__.py from darkoperator/dnsrecon -> 'dnsrecon'; my_tool.py -> 'My tool'."""
    if origin and origin.get("title"):
        repo = origin["title"].split("/")[-1].split("@")[0]
        if repo:
            return repo
    p = Path(script)
    stem = p.parent.name if p.stem in ("__main__", "main", "cli", "app", "run") else p.stem
    words = stem.replace("-", " ").replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "My app"


def time_ago(ts: Optional[float]) -> str:
    if not ts:
        return "never run"
    s = max(0, time.time() - ts)
    for n, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if s >= n:
            return f"{int(s // n)}{unit} ago"
    return "just now"


STATUS_ICON = {"ok": "✅", "warn": "⚠️", "crash": "💥", "stopped": "⏹", "blocked": "🛡️"}


class PinDialog(QDialog):
    """Name + icon for a new (or renamed) app."""

    def __init__(self, name: str, icon: str, parent=None, title: str = "Pin as app"):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Name it the way you'd look for it on Home:"))
        self.name = QLineEdit(name)
        self.name.selectAll()
        lay.addWidget(self.name)
        lay.addWidget(QLabel("Icon:"))
        grid = QGridLayout()
        self.icon = icon
        self.icon_btns: dict[str, QToolButton] = {}
        for i, ic in enumerate(dict.fromkeys([icon] + ICONS)):
            b = QToolButton()
            b.setText(ic)
            b.setCheckable(True)
            b.setChecked(ic == icon)
            b.setMinimumSize(40, 40)
            b.setStyleSheet("font-size: 20px;")
            b.clicked.connect(lambda _c=False, x=ic: self._pick(x))
            grid.addWidget(b, i // 8, i % 8)
            self.icon_btns[ic] = b
        lay.addLayout(grid)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _pick(self, ic: str) -> None:
        self.icon = ic
        for k, b in self.icon_btns.items():
            b.setChecked(k == ic)


class AppsGrid(QWidget):
    """The 'Your apps' tiles on Home. Click opens; right-click for run/rename/unpin."""
    open_app = Signal(str)
    run_app = Signal(str)
    COLS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        self.tiles: dict[str, QToolButton] = {}

    def refresh(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.tiles = {}
        lst = store.apps()
        for i, a in enumerate(lst):
            t = self._tile(a)
            self.grid.addWidget(t, i // self.COLS, i % self.COLS)
            self.tiles[a["id"]] = t
        for c in range(self.COLS):
            self.grid.setColumnStretch(c, 1)
        self.setVisible(bool(lst))

    def _tile(self, a: dict) -> QToolButton:
        missing = not Path(a["script"]).is_file()
        t = QToolButton()
        t.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        status = STATUS_ICON.get(a.get("last_status") or "", "")
        last = "⚠️ script missing" if missing else \
            f"{status} {time_ago(a.get('last_run'))}".strip()
        head = (a.get("last_headline") or "").strip()
        if len(head) > 34:
            head = head[:33] + "…"
        t.setText(f"{a.get('icon', '🧩')}\n{a['name']}\n{last}" + (f"\n{head}" if head else ""))
        t.setToolTip(f"{a['script']}\nClick to open · right-click for more")
        t.setMinimumSize(170, 130)
        t.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        t.setStyleSheet("QToolButton { font-size: 13px; padding: 8px; border: 1px solid #888;"
                        " border-radius: 10px; } QToolButton:hover { border-color: #3fb950; }")
        t.clicked.connect(lambda _c=False, i=a["id"]: self.open_app.emit(i))
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(lambda pos, i=a["id"], w=t: self._menu(i, w.mapToGlobal(pos)))
        return t

    def _menu(self, app_id: str, where) -> None:
        a = store.app(app_id)
        if not a:
            return
        m = QMenu(self)
        m.addAction("Open", lambda: self.open_app.emit(app_id))
        m.addAction("▶ Run now with saved settings", lambda: self.run_app.emit(app_id))
        m.addSeparator()
        m.addAction("Rename / change icon…", lambda: self.rename(app_id))
        m.addAction("Move left", lambda: (store.move_app(app_id, -1), self.refresh()))
        m.addAction("Move right", lambda: (store.move_app(app_id, 1), self.refresh()))
        m.addSeparator()
        m.addAction("Unpin", lambda: (store.remove_app(app_id), self.refresh()))
        m.exec(where)

    def rename(self, app_id: str) -> None:
        a = store.app(app_id)
        if not a:
            return
        d = PinDialog(a["name"], a.get("icon", "🧩"), self, title="Rename app")
        if d.exec():
            store.update_app(app_id, name=d.name.text().strip() or a["name"], icon=d.icon)
            self.refresh()
