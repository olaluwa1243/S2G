"""🔗 Chains in the window: tiles on Home, a run dialog with live output, and the builder
(describe it in plain English and AI drafts it, or edit the chain yourself)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import ai, chain_ai, chain_cli, osinfo
from .. import chains as ch
from . import icons
from . import store
from .apps import STATUS_ICON, time_ago

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FORCE_AFTER_MS = 8000


def steps_text(rec: dict) -> str:
    return " → ".join(s["app"] if isinstance(s, dict) else str(s) for s in rec.get("steps", []))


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
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "S2G_EVENTS": "1"}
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

    def _tile(self, rec: dict):
        from .cards import Card
        status = STATUS_ICON.get({"failed": "crash"}.get(rec.get("last_status") or "", rec.get("last_status") or ""), "")
        if rec.get("last_status") == "ok" and rec.get("last_warn"):
            status = STATUS_ICON["warn"]
        last = f"{status} {time_ago(rec.get('last_run'))}".strip() if rec.get("last_run") else "never run"
        t = Card(rec.get("icon", "🔗"), rec["name"], last, steps_text(rec),
                 f"{steps_text(rec)}\nClick to run · right-click for more")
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

STATE_ICON = {"waiting": ("circle", "muted"), "running": ("loader", "accent"), "ok": ("circle-check", "ok"),
              "failed": ("circle-x", "danger"), "skipped": ("skip-forward", "muted"), "stopped": ("square", "warn"),
              "warn": ("triangle-alert", "warn")}
FINISHED = ("ok", "failed", "stopped", "warn")


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


class StepRow(QFrame):
    """One step of a running chain: where it is, how long it took, what it left behind."""

    def __init__(self, index: int, name: str, icon: str = "🧩", parent=None):
        super().__init__(parent)
        self.index = index
        self.started = 0.0
        self.setProperty("step", True)
        self.setProperty("state", "waiting")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        self.mark = icons.label(*STATE_ICON["waiting"], 18)
        self.mark.setFixedWidth(26)
        self.title = QLabel(f"<b>{index}. {name}</b>")
        self.glyph = icons.glyph(icon, 18, "muted")
        self.detail = QLabel("waiting")
        self.detail.setProperty("role", "muted")
        self.detail.setProperty("mono", True)
        self.timing = QLabel("")
        self.timing.setProperty("role", "muted")
        row.addWidget(self.mark)
        row.addWidget(self.glyph)
        row.addWidget(self.title)
        row.addWidget(self.detail, 1)
        row.addWidget(self.timing)

    def set_state(self, state: str, detail: str = "", seconds: Optional[float] = None) -> None:
        self.setProperty("state", state)
        name, kind = STATE_ICON.get(state, STATE_ICON["waiting"])
        icons.retint_label(self.mark, name, kind, 18)
        if detail or state != "running":
            self.detail.setText(detail or {"waiting": "waiting", "running": "running…"}.get(state, ""))
        if seconds is not None:
            self.timing.setText(f"{seconds:.1f}s")
        st = self.style()
        st.unpolish(self)
        st.polish(self)

    def tick(self) -> None:
        if self.property("state") == "running" and self.started:
            self.timing.setText(f"{int(time.time() - self.started)}s")

    def pulse(self) -> None:
        """Called on a slow timer: the running card breathes between two border strengths."""
        if self.property("state") == "running":
            self.setProperty("beat", not bool(self.property("beat")))
            st = self.style()
            st.unpolish(self)
            st.polish(self)
        elif self.property("beat"):
            self.setProperty("beat", False)


class RunChainDialog(QDialog):
    """Fill in the parameters, check or run, and watch every step: progress, results, report, log."""
    changed = Signal()

    def __init__(self, chain_id: str, parent=None):
        super().__init__(parent)
        self.chain_id = chain_id
        rec = store.chain(chain_id) or {}
        self.rec = rec
        self.worker: Optional[ChainProcess] = None
        self.rows: dict[int, StepRow] = {}
        self.setWindowTitle(rec.get("name", "Chain"))
        self.resize(900, 720)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        title = QLabel(rec.get("name", ""))
        title.setProperty("role", "title")
        trow = QHBoxLayout()
        trow.setSpacing(10)
        trow.addWidget(icons.glyph(rec.get("icon", "🔗"), 26, "accent"))
        trow.addWidget(title)
        trow.addStretch(1)
        sub = QLabel(rec.get("description") or steps_text(rec))
        sub.setProperty("role", "muted")
        sub.setWordWrap(True)
        lay.addLayout(trow)
        lay.addWidget(sub)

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
        self.run_btn.setProperty("primary", True)
        self.run_btn.setDefault(True)
        self.stop_btn = QPushButton("⏹ Stop")
        self.stop_btn.setEnabled(False)
        self.open_btn = QPushButton("📁 Results folder")
        self.open_btn.setEnabled(bool(rec.get("last_work") and Path(rec["last_work"]).is_dir()))
        self.fix_btn = QPushButton("")
        self.fix_btn.setProperty("primary", True)
        self.fix_btn.setVisible(False)
        self.fix_btn.clicked.connect(self._fix_huge)
        self.report_btn = QPushButton("📄 Open report")
        self.report_btn.setEnabled(self._report_path() is not None)
        for b in (self.check_btn, self.run_btn, self.stop_btn, self.open_btn, self.report_btn):
            b.setMinimumHeight(36)
            row.addWidget(b)
        lay.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation
        self._ease = QPropertyAnimation(self.bar, b"value", self)
        self._ease.setDuration(350)
        self._ease.setEasingCurve(QEasingCurve.Type.OutCubic)
        lay.addWidget(self.bar)
        self.status = icons.StatusLine("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        lay.addWidget(self.fix_btn)

        self.steps_box = QVBoxLayout()
        self.steps_box.setSpacing(6)
        lay.addLayout(self.steps_box)
        self._plan_from_record()

        self.tabs = QTabWidget()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Step", "File", "Size"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setToolTip("Double-click a file to open it")
        self.table.cellDoubleClicked.connect(self._open_file)
        self.report_view = QTextBrowser()
        self.report_view.setOpenExternalLinks(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.tabs.addTab(self.table, "Results")
        self.tabs.addTab(self.report_view, "Report")
        self.tabs.addTab(self.log, "Log")
        self.changes_page = QWidget()
        cl = QVBoxLayout(self.changes_page)
        cl.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        top.addWidget(QLabel("Compare the newest run with:"))
        self.compare_to = QComboBox()
        self.compare_to.currentIndexChanged.connect(self._show_changes)
        top.addWidget(self.compare_to, 1)
        cl.addLayout(top)
        self.changes = QPlainTextEdit()
        self.changes.setReadOnly(True)
        self.changes.setProperty("mono", True)
        cl.addWidget(self.changes, 1)
        self.tabs.addTab(self.changes_page, "Changes")
        lay.addWidget(self.tabs, 1)
        self._load_report()
        self._load_changes()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        lay.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

        self.clock = QTimer(self)
        self.clock.timeout.connect(lambda: [r.tick() for r in self.rows.values()])
        self.clock.start(1000)
        self.beat = QTimer(self)
        self.beat.timeout.connect(lambda: [r.pulse() for r in self.rows.values()])
        self.beat.start(800)
        self._files: dict[int, list[str]] = {}
        self.check_btn.clicked.connect(lambda: self.start(dry=True))
        self.run_btn.clicked.connect(lambda: self.start(dry=False))
        self.stop_btn.clicked.connect(self.stop)
        self.open_btn.clicked.connect(self.open_results)
        self.report_btn.clicked.connect(self.open_report)

    # -- step rows
    def _glide(self, value: int) -> None:
        """Move the progress bar to `value` with an easing curve instead of a jump."""
        self._ease.stop()
        self._ease.setStartValue(self.bar.value())
        self._ease.setEndValue(value)
        self._ease.start()

    def _clear_rows(self) -> None:
        for r in self.rows.values():
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self.rows = {}

    def _plan_from_record(self) -> None:
        self._clear_rows()
        for i, s in enumerate(self.rec.get("steps", []), 1):
            name = s["app"] if isinstance(s, dict) else str(s)
            is_conv = name.startswith("convert:")
            vals = s.get("set", {}) if isinstance(s, dict) else {}
            self._add_row(i, name.replace("convert:", "convert ") if is_conv else name, "🔀" if is_conv else "🧩",
                          self._hint(vals))

    @staticmethod
    def _hint(vals: dict) -> str:
        """What this step will be given, like `domain = {target}, json = {work}/subdomains.json`."""
        text = ", ".join(f"{k} = {v}" for k, v in vals.items())
        return text if len(text) <= 90 else text[:89] + "…"

    def _add_row(self, i: int, name: str, icon: str, hint: str = "") -> None:
        r = StepRow(i, name, icon)
        if hint:
            r.detail.setText(hint)
            r.detail.setToolTip(hint)
        self.rows[i] = r
        self.steps_box.addWidget(r)

    def _event(self, ev: dict) -> None:
        kind = ev.get("e")
        if kind == "plan":
            self._clear_rows()
            for s in ev.get("steps", []):
                self._add_row(s["i"], s.get("app", ""), s.get("icon", "🧩"))
            self.bar.setRange(0, max(1, len(self.rows)))
            self.bar.setValue(0)
        elif kind == "start" and ev.get("i") in self.rows:
            r = self.rows[ev["i"]]
            r.started = time.time()
            r.set_state("running", "running…", 0.0)
            self.status.setText(f"Running step {ev['i']} of {len(self.rows)}…")
        elif kind == "end" and ev.get("i") in self.rows:
            st = ev.get("status", "ok")
            self.rows[ev["i"]].set_state(st, {"ok": "done", "failed": "failed", "stopped": "stopped"}.get(st, ""),
                                         ev.get("seconds"))
            self._glide(sum(1 for r in self.rows.values() if r.property("state") in FINISHED))
        elif kind == "done":
            for s in ev.get("steps", []):
                r = self.rows.get(s["i"])
                if not r:
                    continue
                files = s.get("files") or []
                self._files[s["i"]] = files
                if s["status"] == "skipped":
                    r.set_state("skipped", s.get("note") or "skipped")
                elif s["status"] == "failed":
                    r.set_state("failed", s.get("note") or "failed", s.get("seconds"))
                elif s["status"] == "ok" and s.get("warn"):
                    r.set_state("warn", "looked empty: " + s["warn"], s.get("seconds"))
                    r.detail.setToolTip("This step finished without an error, but " + s["warn"] + ".")
                elif files:
                    shown = ", ".join(Path(f).name for f in files[:2]) + (" …" if len(files) > 2 else "")
                    r.set_state(s["status"], "→ " + shown, s.get("seconds"))
            self._fill_results(ev.get("steps", []))

    def _fill_results(self, steps: list[dict]) -> None:
        self.table.setRowCount(0)
        for s in steps:
            for f in s.get("files") or []:
                n = self.table.rowCount()
                self.table.insertRow(n)
                try:
                    size = human_size(Path(f).stat().st_size)
                except OSError:
                    size = "?"
                for c, text in enumerate((f"{s['i']}. {s['app']}", Path(f).name, size)):
                    it = QTableWidgetItem(text)
                    if c == 1:
                        it.setData(Qt.ItemDataRole.UserRole, f)
                        it.setToolTip(f)
                    self.table.setItem(n, c, it)
        if self.table.rowCount():
            self.tabs.setCurrentIndex(0)

    def _open_file(self, row: int, _col: int) -> None:
        it = self.table.item(row, 1)
        if it and it.data(Qt.ItemDataRole.UserRole):
            QDesktopServices.openUrl(QUrl.fromLocalFile(it.data(Qt.ItemDataRole.UserRole)))

    def _load_changes(self) -> None:
        """Fill the Changes tab: how the newest run differs from an earlier one."""
        from .. import history
        self._runs = [r for r in history.list_runs(self.rec.get("name", "")) if r.status in ("ok", "?")]
        self.compare_to.blockSignals(True)
        self.compare_to.clear()
        for r in self._runs[1:]:
            self.compare_to.addItem(r.label, r.name)
        self.compare_to.blockSignals(False)
        self._show_changes()

    def _show_changes(self, *_a) -> None:
        from .. import history
        if len(getattr(self, "_runs", [])) < 2:
            self.changes.setPlainText("Run this chain twice and this tab shows what changed between the runs: "
                                      "new hosts, ports that opened or closed, things that went away.")
            self.compare_to.setEnabled(False)
            return
        self.compare_to.setEnabled(True)
        old = self._runs[1 + max(0, self.compare_to.currentIndex())]
        new = self._runs[0]
        self.changes.setPlainText(history.format_diff(history.diff(old.path, new.path), old.label, new.label))

    def _load_report(self) -> None:
        w = self.rec.get("last_work")
        md = Path(w) / "report.md" if w else None
        try:
            self.report_view.setMarkdown(md.read_text(encoding="utf-8") if md and md.is_file()
                                         else "The report shows up here after a run.")
        except OSError:
            self.report_view.setMarkdown("The report shows up here after a run.")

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
        self.table.setRowCount(0)
        self._plan_from_record()
        self.bar.setRange(0, max(1, len(self.rows)))
        self.bar.setValue(0)
        self.status.setText("Checking…" if dry else "Starting…")
        if dry:
            self.tabs.setCurrentIndex(2)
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
        if text.startswith(chain_cli.EVENT_MARK):
            try:
                self._event(json.loads(text[1:]))
            except (ValueError, KeyError):
                pass
            return
        sb = self.log.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        self.log.moveCursor(QTextCursor.MoveOperation.End)
        self.log.insertPlainText(ANSI.sub("", text))
        if at_end:
            sb.setValue(sb.maximum())

    def _huge_hits(self) -> list[tuple[str, str]]:
        """(saved app name, field) pairs the check refused because of an inherited huge range."""
        return sorted(set(chain_cli.HUGE_RE.findall(self.log.toPlainText())))

    def _fix_huge(self) -> None:
        by_name = {a["name"]: a for a in store.apps()}
        for name, field in self._huge_hits():
            if name in by_name:
                chain_cli.unset_values(by_name[name]["id"], [field])
        self.fix_btn.setVisible(False)
        self.start(dry=True)

    def _done(self, code: int, dry: bool) -> None:
        self._busy(False)
        hits = self._huge_hits() if code != 0 else []
        self.fix_btn.setVisible(bool(hits))
        if hits:
            self.fix_btn.setText("🧹 Clear the saved " + ", ".join(f"{f} on {n}" for n, f in hits) + " and check again")
        if dry:
            self.status.setText("✅ Looks good. Nothing was run." if code == 0 else "❌ Not ready, see the Log tab.")
        else:
            empty = sum(1 for r in self.rows.values() if r.property("state") == "warn")
            if code == 0 and empty:
                self.status.setText(f"⚠️ Done, but {empty} step(s) looked empty. Check the results before you trust them.")
            else:
                self.status.setText({0: "✅ Done.", 130: "⏹️ Stopped."}.get(code, f"💥 Stopped, a step failed (code {code})."))
            if code == 0:
                self._glide(self.bar.maximum())
        self.rec = store.chain(self.chain_id) or self.rec
        self.open_btn.setEnabled(bool(self.rec.get("last_work") and Path(self.rec["last_work"]).is_dir()))
        self.report_btn.setEnabled(self._report_path() is not None)
        if not dry:
            self._load_report()
            self._load_changes()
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
        self.clock.stop()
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
        self.status = icons.StatusLine("")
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
