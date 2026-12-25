"""🔗 Chains in the window: tiles on Home, a run dialog with live output, and the builder
(describe it in plain English and AI drafts it, or edit the chain yourself)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from .. import ai, chain_ai, chain_cli, osinfo
from .. import chains as ch
from . import store
from .apps import STATUS_ICON, time_ago

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FORCE_AFTER_MS = 8000


def steps_text(rec: dict) -> str:
    return " → ".join(s["app"] if isinstance(s, dict) else str(s) for s in rec.get("steps", []))


def tile_style() -> str:
    return ("QToolButton { font-size: 13px; padding: 8px; border: 1px solid #888; border-radius: 10px; }"
            " QToolButton:hover { border-color: #3fb950; }")


# ── background helpers ────────────────────────────────────────────────────────────────

class FuncWorker(QThread):
    """Runs one function off the UI thread and hands back its result."""
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn())
        except Exception as e:  # never let a worker crash the app
            self.failed.emit(f"{type(e).__name__}: {e}")


class ChainProcess(QThread):
    """Runs `s2g run-chain ...` as a child process and streams what it prints."""
    line = Signal(str)
    finished_with = Signal(int)

    def __init__(self, args: list[str], parent=None):
        super().__init__(parent)
        self.args = args
        self.proc: Optional[subprocess.Popen] = None
        self.pgid = None

    def run(self) -> None:
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        try:
            self.proc = subprocess.Popen(chain_cli.cli_command(self.args), stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                         **osinfo.group_kwargs())
        except OSError as e:
            self.line.emit(f"❌ Couldn't start: {e}\n")
            self.finished_with.emit(127)
            return
        self.pgid = osinfo.process_group(self.proc.pid)
        assert self.proc.stdout is not None
        for raw in iter(self.proc.stdout.readline, b""):
            self.line.emit(raw.decode("utf-8", "replace"))
        self.proc.wait()
        self.finished_with.emit(self.proc.returncode)

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, force: bool = False) -> None:
        if self.running:
            osinfo.kill_tree(self.proc.pid, force=force, pgid=self.pgid)  # type: ignore[union-attr]


# ── Home tiles ────────────────────────────────────────────────────────────────────────

class ChainsGrid(QWidget):
    """The 'Your chains' tiles on Home."""
    open_chain = Signal(str)
    edit_chain = Signal(str)
    changed = Signal()
    COLS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)

    def refresh(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        lst = store.chains()
        for i, rec in enumerate(lst):
            self.grid.addWidget(self._tile(rec), i // self.COLS, i % self.COLS)
        for c in range(self.COLS):
            self.grid.setColumnStretch(c, 1)
        self.setVisible(bool(lst))

    def _tile(self, rec: dict) -> QToolButton:
        t = QToolButton()
        t.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        status = STATUS_ICON.get({"failed": "crash"}.get(rec.get("last_status") or "", rec.get("last_status") or ""), "")
        last = f"{status} {time_ago(rec.get('last_run'))}".strip() if rec.get("last_run") else "never run"
        steps = steps_text(rec)
        if len(steps) > 40:
            steps = steps[:39] + "…"
        t.setText(f"{rec.get('icon', '🔗')}\n{rec['name']}\n{last}\n{steps}")
        t.setToolTip(f"{steps_text(rec)}\nClick to run · right-click for more")
        t.setMinimumSize(170, 130)
        t.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        t.setStyleSheet(tile_style())
        t.clicked.connect(lambda _c=False, i=rec["id"]: self.open_chain.emit(i))
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(lambda pos, i=rec["id"], w=t: self._menu(i, w.mapToGlobal(pos)))
        return t

    def _menu(self, chain_id: str, where) -> None:
        rec = store.chain(chain_id)
        if not rec:
            return
        m = QMenu(self)
        m.addAction("▶ Run…", lambda: self.open_chain.emit(chain_id))
        m.addAction("Edit…", lambda: self.edit_chain.emit(chain_id))
        m.addAction("Export as JSON…", lambda: self.export(chain_id))
        m.addSeparator()
        m.addAction("Delete", lambda: self.delete(chain_id))
        m.exec(where)

    def export(self, chain_id: str) -> None:
        rec = store.chain(chain_id)
        if not rec:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export chain", f"{rec['name']}.json", "JSON (*.json)")
        if path:
            data = ch.from_dict(rec).to_dict()
            Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def delete(self, chain_id: str) -> None:
        rec = store.chain(chain_id)
        if not rec:
            return
        yes = QMessageBox.question(self, "Delete chain", f"Delete the chain “{rec['name']}”?\n"
                                   "Your saved apps are not touched.")
        if yes == QMessageBox.StandardButton.Yes:
            store.remove_chain(chain_id)
            self.refresh()
            self.changed.emit()


# ── run dialog ────────────────────────────────────────────────────────────────────────

class RunChainDialog(QDialog):
    """Fill in the parameters, check or run, and watch it happen."""
    changed = Signal()

    def __init__(self, chain_id: str, parent=None):
        super().__init__(parent)
        self.chain_id = chain_id
        rec = store.chain(chain_id) or {}
        self.rec = rec
        self.worker: Optional[ChainProcess] = None
        self.setWindowTitle(f"{rec.get('icon', '🔗')} {rec.get('name', 'Chain')}")
        self.resize(820, 620)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{rec.get('name', '')}</b><br><span style='color:gray'>{steps_text(rec)}</span>")
        head.setWordWrap(True)
        lay.addWidget(head)

        self.fields: dict[str, QLineEdit] = {}
        form = QFormLayout()
        saved = store.setting(f"chain_params:{chain_id}", {}) or {}
        try:
            params = ch.from_dict(rec).params
        except ch.ChainError:
            params = {}
        for k, default in params.items():
            e = QLineEdit(str(saved.get(k, default)))
            e.setPlaceholderText("required" if default == "" else default)
            self.fields[k] = e
            form.addRow(k.replace("_", " ").capitalize() + ":", e)
        if self.fields:
            lay.addLayout(form)
        self.trust = QCheckBox("Allow tools S2G flags as risky (only if you know these tools)")
        lay.addWidget(self.trust)

        row = QHBoxLayout()
        self.check_btn = QPushButton("🧪 Check first (runs nothing)")
        self.run_btn = QPushButton("▶ Run")
        self.run_btn.setDefault(True)
        self.stop_btn = QPushButton("⏹ Stop")
        self.stop_btn.setEnabled(False)
        self.open_btn = QPushButton("📁 Results folder")
        self.open_btn.setEnabled(bool(rec.get("last_work") and Path(rec["last_work"]).is_dir()))
        self.report_btn = QPushButton("📄 Report")
        self.report_btn.setEnabled(self._report_path() is not None)
        for b in (self.check_btn, self.run_btn, self.stop_btn, self.open_btn, self.report_btn):
            b.setMinimumHeight(34)
            row.addWidget(b)
        lay.addLayout(row)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("monospace"))
        self.log.setMaximumBlockCount(5000)
        lay.addWidget(self.log, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        lay.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

        self.check_btn.clicked.connect(lambda: self.start(dry=True))
        self.run_btn.clicked.connect(lambda: self.start(dry=False))
        self.stop_btn.clicked.connect(self.stop)
        self.open_btn.clicked.connect(self.open_results)
        self.report_btn.clicked.connect(self.open_report)

    # -- running
    def values(self) -> dict[str, str]:
        return {k: e.text().strip() for k, e in self.fields.items()}

    def args(self, dry: bool) -> list[str]:
        a = ["run-chain", self.chain_id]
        for k, v in self.values().items():
            if v:
                a += ["--set", f"{k}={v}"]
        if dry:
            a.append("--dry-run")
        if self.trust.isChecked():
            a.append("--i-trust-this")
        return a

    def start(self, dry: bool) -> None:
        missing = [k for k, e in self.fields.items() if not e.text().strip() and e.placeholderText() == "required"]
        if missing:
            self.status.setText("⚠️ Fill in: " + ", ".join(missing))
            return
        store.set_setting(f"chain_params:{self.chain_id}", self.values())
        self.log.clear()
        self.status.setText("Checking…" if dry else "Running…")
        self._busy(True)
        self.worker = ChainProcess(self.args(dry), self)
        self.worker.line.connect(self._line)
        self.worker.finished_with.connect(lambda code, d=dry: self._done(code, d))
        self.worker.start()

    def _busy(self, on: bool) -> None:
        self.check_btn.setEnabled(not on)
        self.run_btn.setEnabled(not on)
        self.stop_btn.setEnabled(on)
        for e in self.fields.values():
            e.setEnabled(not on)

    def _line(self, text: str) -> None:
        sb = self.log.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        self.log.moveCursor(QTextCursor.MoveOperation.End)
        self.log.insertPlainText(ANSI.sub("", text))
        if at_end:
            sb.setValue(sb.maximum())

    def _done(self, code: int, dry: bool) -> None:
        self._busy(False)
        if dry:
            self.status.setText("✅ Looks good. Nothing was run." if code == 0 else "❌ Not ready, see the list above.")
        else:
            self.status.setText({0: "✅ Done.", 130: "⏹️ Stopped."}.get(code, f"💥 Stopped, a step failed (code {code})."))
        self.rec = store.chain(self.chain_id) or self.rec
        self.open_btn.setEnabled(bool(self.rec.get("last_work") and Path(self.rec["last_work"]).is_dir()))
        self.report_btn.setEnabled(self._report_path() is not None)
        self.changed.emit()

    def stop(self) -> None:
        if self.worker and self.worker.running:
            self.status.setText("Stopping…")
            self.worker.stop()
            QTimer.singleShot(FORCE_AFTER_MS, lambda: self.worker and self.worker.running and self.worker.stop(force=True))

    def _report_path(self) -> Optional[Path]:
        w = self.rec.get("last_work")
        p = Path(w) / "report.html" if w else None
        return p if p and p.is_file() else None

    def open_report(self) -> None:
        p = self._report_path()
        if p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def open_results(self) -> None:
        w = self.rec.get("last_work")
        if w and Path(w).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(w))

    def closeEvent(self, e) -> None:
        if self.worker and self.worker.running:
            if QMessageBox.question(self, "Still running", "The chain is still running. Stop it and close?") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.worker.stop(force=True)
            self.worker.wait(3000)
        super().closeEvent(e)


# ── builder ───────────────────────────────────────────────────────────────────────────

STARTER = json.dumps({
    "name": "my chain", "params": {"target": ""},
    "steps": [{"app": "FIRST APP", "set": {"FIELD": "{target}", "OUTPUT FIELD": "{work}/first.txt"}},
              {"app": "SECOND APP", "set": {"INPUT FIELD": "{prev}"}}]}, indent=2)


class BuilderDialog(QDialog):
    """Describe a goal and AI drafts the chain from your saved apps, or write/edit the JSON by hand.
    Nothing is saved until the check passes and you press Save."""
    saved = Signal()

    def __init__(self, parent=None, edit_id: Optional[str] = None):
        super().__init__(parent)
        self.edit_id = edit_id
        self.setWindowTitle("🔗 New chain" if not edit_id else "🔗 Edit chain")
        self.resize(760, 660)
        self._worker: Optional[FuncWorker] = None
        self._checked_text = ""
        lay = QVBoxLayout(self)

        if not edit_id:
            lay.addWidget(QLabel("<b>1. Say what you want</b> (plain English, your saved apps are the tools)"))
            self.goal = QPlainTextEdit()
            self.goal.setPlaceholderText("e.g. Look up a domain's DNS records, then scan the host for open ports")
            self.goal.setMaximumHeight(80)
            lay.addWidget(self.goal)
            row = QHBoxLayout()
            self.ai_btn = QPushButton("✨ Draft it with AI")
            self.ai_btn.clicked.connect(self.draft)
            self.ai_note = QLabel("")
            self.ai_note.setStyleSheet("color: gray;")
            row.addWidget(self.ai_btn)
            row.addWidget(self.ai_note, 1)
            lay.addLayout(row)
            lay.addWidget(QLabel("<b>2. Check the chain</b> (you can edit it; it's plain JSON)"))
        else:
            self.goal = None
            self.ai_btn = None
            lay.addWidget(QLabel("<b>Edit the chain</b> (plain JSON)"))
        self.text = QPlainTextEdit()
        self.text.setFont(QFont("monospace"))
        self.text.setPlainText(self._initial())
        self.text.textChanged.connect(self._edited)
        lay.addWidget(self.text, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status)
        btns = QHBoxLayout()
        self.check_btn = QPushButton("🧪 Check")
        self.save_btn = QPushButton("💾 Save chain")
        self.save_btn.setEnabled(False)
        cancel = QPushButton("Cancel")
        btns.addWidget(self.check_btn)
        btns.addStretch(1)
        btns.addWidget(cancel)
        btns.addWidget(self.save_btn)
        lay.addLayout(btns)
        self.check_btn.clicked.connect(self.check)
        self.save_btn.clicked.connect(self.save)
        cancel.clicked.connect(self.reject)
        self._ai_label()

    def _initial(self) -> str:
        if self.edit_id:
            rec = store.chain(self.edit_id)
            if rec:
                return json.dumps(ch.from_dict(rec).to_dict(), indent=2, ensure_ascii=False)
        return STARTER

    def _ai_label(self) -> None:
        if not self.ai_btn:
            return
        cfg = ai.load()
        if cfg.ready:
            self.ai_note.setText(f"Uses {cfg.describe()}. It only drafts: nothing runs or saves without you.")
        else:
            self.ai_note.setText("AI isn't set up yet. Set it up from the Home screen, or write the chain below yourself.")

    # -- AI draft
    def _busy(self, on: bool, msg: str = "") -> None:
        self.check_btn.setEnabled(not on)
        self.save_btn.setEnabled(False if on else self.save_btn.isEnabled())
        if self.ai_btn:
            self.ai_btn.setEnabled(not on)
        if msg:
            self.status.setText(msg)

    def draft(self) -> None:
        cfg = ai.load()
        if not cfg.ready:
            self.status.setText("⚠️ AI isn't set up. Set it up from the Home screen first (the 🤖 AI link at the bottom).")
            return
        goal = self.goal.toPlainText() if self.goal else ""
        self._busy(True, "✨ Asking the AI… (it sees your apps' names and fields, never the values you saved)")
        self._worker = FuncWorker(lambda: chain_ai.draft(cfg, goal), self)
        self._worker.done.connect(self._drafted)
        self._worker.failed.connect(lambda m: (self._busy(False), self.status.setText(f"❌ {m}")))
        self._worker.start()

    def _drafted(self, d: chain_ai.Draft) -> None:
        self._busy(False)
        if d.error:
            self.status.setText(f"❌ {d.error}")
            return
        self.text.blockSignals(True)
        self.text.setPlainText(json.dumps(d.chain, indent=2, ensure_ascii=False) if d.chain else d.raw)
        self.text.blockSignals(False)
        self._show_result(d.problems, d.warnings, text=self.text.toPlainText())

    # -- check / save
    def _edited(self) -> None:
        self.save_btn.setEnabled(False)

    def check(self) -> None:
        text = self.text.toPlainText()
        self._busy(True, "Checking against your saved apps…")

        def work():
            try:
                data = json.loads(text)
            except json.JSONDecodeError as e:
                return [f"Not valid JSON (line {e.lineno}: {e.msg})."], [], text
            if not isinstance(data, dict):
                return ["A chain has to be an object with a name and steps."], [], text
            problems, warnings = chain_ai.check(data)
            return problems, warnings, text

        self._worker = FuncWorker(work, self)
        self._worker.done.connect(lambda r: (self._busy(False), self._show_result(r[0], r[1], text=r[2])))
        self._worker.failed.connect(lambda m: (self._busy(False), self.status.setText(f"❌ {m}")))
        self._worker.start()

    def _show_result(self, problems: list[str], warnings: list[str], text: str) -> None:
        if problems:
            self.status.setText("❌ Fix these first:\n" + "\n".join(f"• {p}" for p in problems))
            self.save_btn.setEnabled(False)
            return
        msg = "✅ Looks good. Nothing has run." + ("\n" + "\n".join(f"⚠️ {w}" for w in warnings) if warnings else "")
        self.status.setText(msg + "\nSave it, then open it from Home to run it.")
        self._checked_text = text
        self.save_btn.setEnabled(text == self.text.toPlainText())

    def save(self) -> None:
        try:
            chain = ch.from_dict(json.loads(self.text.toPlainText()))
        except (json.JSONDecodeError, ch.ChainError) as e:
            self.status.setText(f"❌ {e}")
            return
        same = [c for c in store.chains() if c["name"].lower() == chain.name.lower() and c["id"] != self.edit_id]
        if same:
            if QMessageBox.question(self, "Replace?", f"You already have a chain called “{chain.name}”. Replace it?") \
                    != QMessageBox.StandardButton.Yes:
                return
            for c in same:
                store.remove_chain(c["id"])
        if self.edit_id and store.chain(self.edit_id):
            data = chain.to_dict()
            store.update_chain(self.edit_id, **data)
        else:
            store.add_chain(chain.to_dict())
        self.saved.emit()
        self.accept()
