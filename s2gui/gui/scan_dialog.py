"""'Scan a folder' dialog: every runnable tool in a folder, pin the ones you want."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .. import sandbox as sb
from ..intake import origin_of
from ..scan import ScanResult, Tool, short_problem, summary
from . import store
from .apps import guess_icon
from .workers import ScanWorker

RISK = {"low": "🟢 Low", "medium": "🟡 Medium", "high": "🔴 High", "critical": "⛔ Critical"}


class ScanDialog(QDialog):
    open_script = Signal(str)
    pinned = Signal(int)

    def __init__(self, folder: str, parent=None, start: bool = True):
        super().__init__(parent)
        self.folder = folder
        self.result: Optional[ScanResult] = None
        self.worker: Optional[ScanWorker] = None
        self.setWindowTitle(f"Tools in {Path(folder).name}")
        self.resize(860, 520)
        lay = QVBoxLayout(self)
        self.status = QLabel(f"🔍 Looking through {folder}… (reading code only, nothing runs)")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Tool", "Risk", "What it takes", "Where"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        h.setStretchLastSection(True)
        self.tree.itemDoubleClicked.connect(lambda it, _c: self._open(it))
        self.tree.itemChanged.connect(lambda *_: self._update_buttons())
        self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        lay.addWidget(self.tree, 1)

        row = QHBoxLayout()
        self.all_btn = QPushButton("Select all ready")
        self.all_btn.clicked.connect(self.select_ready)
        self.open_btn = QPushButton("Open")
        self.open_btn.clicked.connect(lambda: self._open(self.tree.currentItem()))
        self.pin_btn = QPushButton("📌 Pin selected")
        self.pin_btn.setDefault(True)
        self.pin_btn.clicked.connect(self.pin_checked)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(self.all_btn)
        row.addStretch(1)
        row.addWidget(self.open_btn)
        row.addWidget(self.pin_btn)
        row.addWidget(close)
        lay.addLayout(row)
        self._update_buttons()
        if start:
            self.start()

    # ------------------------------------------------------------ scanning
    def start(self) -> None:
        self.worker = ScanWorker(self.folder, self)
        self.worker.log.connect(lambda s: self.status.setText(f"🔍 {s.strip()}"))
        self.worker.done.connect(self.show_result)
        self.worker.error.connect(lambda e: self.status.setText(f"❌ {e}"))
        self.worker.start()

    def show_result(self, res: ScanResult) -> None:
        self.result = res
        pinned = {a["script"] for a in store.apps()}
        self.tree.blockSignals(True)
        self.tree.clear()
        for t in res.tools:
            it = QTreeWidgetItem()
            it.setData(0, Qt.ItemDataRole.UserRole, t)
            already = str(t.path) in pinned
            label = t.name + ("  📌" if already else "")
            it.setText(0, label)
            it.setText(1, RISK.get(t.report.risk_level, "") if t.report else "")
            it.setText(2, summary(t) if t.ready else f"⛔ {short_problem(t)}")
            it.setText(3, t.where(res.root))
            it.setToolTip(0, ", ".join(t.reasons))
            it.setToolTip(2, t.problem or summary(t))
            if t.ready and not already:
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            if not t.ready:
                for c in range(4):
                    it.setForeground(c, Qt.GlobalColor.gray)
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)
        ready = sum(1 for t in res.tools if t.ready)
        if not res.tools:
            self.status.setText(f"No runnable Python tools in {res.root} ({res.files_seen} .py files looked at).")
        else:
            self.status.setText(
                f"Found {len(res.tools)} tool(s), {ready} ready to run ({res.files_seen} .py files, "
                f"{res.seconds:.1f}s). Tick the ones to pin, or double-click one to open it."
                + ("  Stopped early: big folder." if res.truncated else ""))
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._update_buttons()

    # ------------------------------------------------------------ actions
    def _checkable(self):
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                yield it

    def checked(self) -> list[Tool]:
        return [it.data(0, Qt.ItemDataRole.UserRole) for it in self._checkable()
                if it.checkState(0) == Qt.CheckState.Checked]

    def select_ready(self) -> None:
        for it in self._checkable():
            it.setCheckState(0, Qt.CheckState.Checked)

    def _update_buttons(self) -> None:
        n = len(self.checked())
        self.pin_btn.setText(f"📌 Pin {n} selected" if n else "📌 Pin selected")
        self.pin_btn.setEnabled(n > 0)
        self.all_btn.setEnabled(any(True for _ in self._checkable()))
        self.open_btn.setEnabled(self.tree.currentItem() is not None)

    def _open(self, it) -> None:
        if it is None:
            return
        t: Tool = it.data(0, Qt.ItemDataRole.UserRole)
        self.open_script.emit(str(t.path))
        self.accept()

    def pin_checked(self) -> int:
        names = {a["name"].lower() for a in store.apps()}
        n = 0
        for t in self.checked():
            name, k = t.name, 2
            while name.lower() in names:
                name, k = f"{t.name} {k}", k + 1
            perms = sb.default_permissions(t.report, downloaded=bool(origin_of(t.path)))
            store.add_app(str(t.path), name, guess_icon(t.report, name), {}, perms.to_dict())
            names.add(name.lower())
            n += 1
        if n:
            self.pinned.emit(n)
            if self.result:
                self.show_result(self.result)
            self.status.setText(f"📌 Pinned {n} app(s). They're on Home now.")
        return n

    def done(self, r: int) -> None:  # closing mid-scan stops it
        if self.worker and self.worker.isRunning():
            self.worker.cancel.set()
            self.worker.wait(3000)
        super().done(r)
