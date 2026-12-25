"""⚡ n8n window: set up n8n, let it run your chains, copy a ready workflow."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from .. import n8n, trigger
from . import store


class Task(QThread):
    line = Signal(str)
    finished_ok = Signal(bool)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.finished_ok.emit(bool(self.fn(self.line.emit)))
        except Exception as e:
            self.line.emit(f"❌ {type(e).__name__}: {e}")
            self.finished_ok.emit(False)


class N8nDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚡ n8n automation")
        self.resize(760, 640)
        self.task: Optional[Task] = None
        lay = QVBoxLayout(self)
        intro = QLabel("<b>n8n</b> is a free automation tool that runs on your computer. Use it to run your S2G chains "
                       "on a schedule or when something happens (a new file, an email, a webhook).<br>"
                       "<span style='color:gray'>S2G sets it up for this computer only, and nothing is reachable from "
                       "the internet.</span>")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        lay.addWidget(QLabel("<b>1. n8n</b>"))
        self.state = QLabel("")
        lay.addWidget(self.state)
        row = QHBoxLayout()
        self.setup_btn = QPushButton("📦 Set up n8n for me")
        self.start_btn = QPushButton("▶ Start")
        self.stop_btn = QPushButton("⏹ Stop")
        self.open_btn = QPushButton("🌐 Open n8n")
        for b in (self.setup_btn, self.start_btn, self.stop_btn, self.open_btn):
            b.setMinimumHeight(32)
            row.addWidget(b)
        lay.addLayout(row)

        lay.addWidget(QLabel("<b>2. Let n8n run your chains</b>"))
        self.trig = QCheckBox("Turn on the local trigger (only while S2G is open; this computer only; needs the token)")
        lay.addWidget(self.trig)
        self.trig_info = QLabel("")
        self.trig_info.setWordWrap(True)
        self.trig_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.trig_info)
        row2 = QHBoxLayout()
        self.copy_token = QPushButton("📋 Copy token")
        self.new_token = QPushButton("🔄 Make a new token")
        row2.addWidget(self.copy_token)
        row2.addWidget(self.new_token)
        row2.addStretch(1)
        lay.addLayout(row2)

        lay.addWidget(QLabel("<b>3. Get a ready workflow</b>"))
        row3 = QHBoxLayout()
        self.chain_pick = QComboBox()
        self.copy_wf = QPushButton("📋 Copy workflow")
        self.save_wf = QPushButton("💾 Save as file…")
        row3.addWidget(self.chain_pick, 1)
        row3.addWidget(self.copy_wf)
        row3.addWidget(self.save_wf)
        lay.addLayout(row3)
        hint = QLabel("In n8n: create a new workflow, click the empty canvas, and press Ctrl+V to paste. "
                      "The workflow holds your token, so don't share it.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 12px;")
        lay.addWidget(hint)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("monospace"))
        self.log.setMaximumBlockCount(2000)
        lay.addWidget(self.log, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        lay.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

        self.setup_btn.clicked.connect(lambda: self._run(lambda say: n8n.install(say)))
        self.start_btn.clicked.connect(lambda: self._run(lambda say: n8n.start(say)))
        self.stop_btn.clicked.connect(lambda: self._run(lambda say: n8n.stop(say)))
        self.open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(n8n.URL)))
        self.trig.toggled.connect(self._toggle_trigger)
        self.copy_token.clicked.connect(lambda: QGuiApplication.clipboard().setText(trigger.token()))
        self.new_token.clicked.connect(self._new_token)
        self.copy_wf.clicked.connect(self._copy)
        self.save_wf.clicked.connect(self._save)

        self._fill_chains()
        self.trig.blockSignals(True)
        self.trig.setChecked(trigger.current() is not None)
        self.trig.blockSignals(False)
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(4000)

    # -- state
    def _fill_chains(self) -> None:
        self.chain_pick.clear()
        for c in store.chains():
            self.chain_pick.addItem(c["name"], c["id"])
        has = self.chain_pick.count() > 0
        self.copy_wf.setEnabled(has)
        self.save_wf.setEnabled(has)
        if not has:
            self.chain_pick.addItem("(make a chain first, from Home)")

    def refresh(self) -> None:
        kind = n8n.installed() if not (self.task and self.task.isRunning()) else None
        up = n8n.is_up()
        busy = bool(self.task and self.task.isRunning())
        if up:
            self.state.setText(f"✅ Running at {n8n.URL}")
        elif kind:
            self.state.setText(f"⏸ Installed ({kind}), not running")
        else:
            mode, why = n8n.choose_mode()
            self.state.setText("Not set up yet." + (f" Will use {mode}." if mode else f" ⚠️ {why}"))
        self.setup_btn.setEnabled(not busy and not kind)
        self.start_btn.setEnabled(not busy and bool(kind) and not up)
        self.stop_btn.setEnabled(not busy and up)
        self.open_btn.setEnabled(up)
        srv = trigger.current()
        if srv:
            self.trig_info.setText(f"🔌 Trigger on http://127.0.0.1:{srv.port}. "
                                   "In n8n use header Authorization: Bearer <token>.")
        else:
            self.trig_info.setText("Off. n8n can't start your chains until you turn this on.")
        self.copy_token.setEnabled(srv is not None)
        self.new_token.setEnabled(srv is not None)

    def _say(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _run(self, fn) -> None:
        if self.task and self.task.isRunning():
            return
        self.log.clear()
        self.task = Task(fn, self)
        self.task.line.connect(self._say)
        self.task.finished_ok.connect(lambda _ok: self.refresh())
        self.task.start()
        self.refresh()

    # -- trigger
    def _toggle_trigger(self, on: bool) -> None:
        if on:
            ok = QMessageBox.question(self, "Turn on the trigger?",
                                      "This lets other programs on THIS computer start your saved chains, "
                                      "if they know the token.\n\nRisky tools only run if you already marked that app as trusted. "
                                      "You can turn it off here any time.")
            if ok != QMessageBox.StandardButton.Yes:
                self.trig.blockSignals(True)
                self.trig.setChecked(False)
                self.trig.blockSignals(False)
                return
            try:
                trigger.turn_on()
            except OSError as e:
                self._say(f"❌ Couldn't start the trigger on port {trigger.port()}: {e}")
                self.trig.blockSignals(True)
                self.trig.setChecked(False)
                self.trig.blockSignals(False)
        else:
            trigger.turn_off()
        self.refresh()

    def _new_token(self) -> None:
        srv = trigger.current()
        trigger.new_token()
        if srv:                       # restart so the old token stops working right now
            trigger.turn_off()
            trigger.turn_on()
        self._say("🔄 New token made. Copy the workflow again: old workflows won't work any more.")
        self.refresh()

    # -- workflow
    def _workflow(self) -> Optional[dict]:
        cid = self.chain_pick.currentData()
        rec = store.chain(cid) if cid else None
        if not rec:
            return None
        srv = trigger.current()
        return n8n.workflow_template(rec, srv.port if srv else trigger.port(), trigger.token())

    def _copy(self) -> None:
        wf = self._workflow()
        if wf:
            QGuiApplication.clipboard().setText(json.dumps(wf, indent=2, ensure_ascii=False))
            self._say("📋 Copied. Open n8n, click the empty canvas and press Ctrl+V."
                      + ("" if trigger.current() else "\n⚠️ The trigger is off. Turn it on (step 2) or the workflow will fail."))

    def _save(self) -> None:
        wf = self._workflow()
        if not wf:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save workflow", f"{wf['name']}.json", "JSON (*.json)")
        if path:
            Path(path).write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            self._say(f"💾 Saved {path}. In n8n: menu → Import from file.")
