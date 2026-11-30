"""S2G main window: Home → Script (report + form) → Run."""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
                               QScrollArea, QSplitter, QStackedWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..analyzer import Report, analyze
from ..analyzer.deps import IMPORT_TO_PIP
from ..runner import MissingValueError, build_plan
from . import store
from .form import FormView
from .run_view import RunView
from .workers import EnvWorker, RunBridge

RISK = {"low": ("🟢 Low risk", "#1f6f3f"), "medium": ("🟡 Medium risk", "#7a5a12"),
        "high": ("🔴 High risk", "#8b2c2c"), "critical": ("⛔ Critical risk", "#5c0f0f")}
SEV_ICON = {"low": "🟢", "medium": "🟡", "high": "🔴", "critical": "⛔",
            "error": "❌", "warning": "⚠️", "info": "ℹ️"}


# ====================================================================== home
class HomePage(QWidget):
    def __init__(self, open_cb, parent=None):
        super().__init__(parent)
        self.open_cb = open_cb
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 30, 40, 30)

        title = QLabel("S2G")
        title.setStyleSheet("font-size: 42px; font-weight: 800;")
        sub = QLabel("Run any Python tool without the terminal.")
        sub.setStyleSheet("font-size: 16px; color: gray;")
        lay.addWidget(title, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(sub, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(20)

        self.open_btn = QPushButton("📂  Open a Python script…")
        self.open_btn.setMinimumHeight(56)
        self.open_btn.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.open_btn.clicked.connect(self._pick)
        lay.addWidget(self.open_btn)

        drop = QLabel("…or drag a .py file anywhere onto this window")
        drop.setStyleSheet("color: gray; padding: 8px;")
        lay.addWidget(drop, alignment=Qt.AlignmentFlag.AlignHCenter)

        soon = QLabel("Coming next: paste a GitHub link")
        soon.setStyleSheet("color: #888; font-style: italic;")
        lay.addWidget(soon, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(16)

        self.recent_label = QLabel("Recent scripts")
        self.recent_label.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.recent_label)
        self.recent = QListWidget()
        self.recent.itemActivated.connect(lambda it: self.open_cb(it.data(Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.recent, 1)
        foot = QLabel(f"v{__version__}  ·  scripts run with your normal permissions until the sandbox lands")
        foot.setStyleSheet("color: #888; font-size: 11px;")
        lay.addWidget(foot)

    def refresh(self) -> None:
        self.recent.clear()
        items = store.recent()
        self.recent_label.setVisible(bool(items))
        self.recent.setVisible(bool(items))
        for p in items:
            it = QListWidgetItem(f"{Path(p).name}    —    {Path(p).parent}")
            it.setData(Qt.ItemDataRole.UserRole, p)
            self.recent.addItem(it)

    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open a Python script", str(Path.home()),
                                              "Python scripts (*.py *.pyw);;All files (*)")
        if path:
            self.open_cb(path)


# ====================================================================== script
def report_html(r: Report) -> str:
    e = html.escape
    out = []
    label, color = RISK[r.risk_level]
    ready = "✅ Ready to run" if r.can_run else "❌ Can't run as-is"
    out.append(f"<div style='background:{color};color:white;padding:8px;border-radius:6px'>"
               f"<b>{ready}</b> &nbsp;·&nbsp; <b>{label}</b></div>")

    kind = {"argparse": "command-line options", "click": "command-line options (click)",
            "typer": "command-line options (typer)", "sys.argv": "command-line values",
            "input": "questions it asks while running", "constants": "settings at the top of the file",
            "gui": "its own window (S2G will just launch it)", "none": "no inputs"}.get(r.interface, r.interface)
    out.append(f"<p><b>How it takes input:</b> {e(kind)}<br>"
               f"<b>Needs Python:</b> {e(r.min_python)} or newer</p>")

    pk = r.pip_packages
    out.append("<p><b>📦 Will install:</b> " + (e(", ".join(pk)) if pk else "nothing extra") + "</p>")
    if r.system_tools:
        out.append("<p><b>🔧 Also needs:</b> " + e(", ".join(r.system_tools)) +
                   " <i>(S2G will check these)</i></p>")

    def section(title, findings):
        if not findings:
            return
        out.append(f"<h3>{title} ({len(findings)})</h3><ul style='margin-left:-20px'>")
        for f in findings:
            line = f" <span style='color:gray'>line {f.line}</span>" if f.line else ""
            code = (f"<br><code style='color:gray'>{e(f.code)}</code>" if f.code else "")
            out.append(f"<li>{SEV_ICON.get(f.severity, '')} {e(f.message)}{line}{code}</li>")
        out.append("</ul>")

    important_bugs = [b for b in r.bugs if b.severity != "info"]
    minor = [b for b in r.bugs if b.severity == "info"]
    section("🔐 Security", r.security)
    section("🐛 Problems", important_bugs)
    section("ℹ️ Notes", minor)
    if not r.security and not r.bugs:
        out.append("<p style='color:#3fb950'>No problems found. 👌</p>")
    return "".join(out)


class ScriptPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.report: Optional[Report] = None
        self.form: Optional[FormView] = None
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self.home_btn = QPushButton("← Home")
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 18px; font-weight: bold;")
        self.path = QLabel()
        self.path.setStyleSheet("color: gray;")
        top.addWidget(self.home_btn)
        top.addSpacing(10)
        top.addWidget(self.title)
        top.addWidget(self.path, 1)
        self.reload_btn = QPushButton("↻ Re-check")
        self.reload_btn.setToolTip("Analyze the file again (if you edited it)")
        top.addWidget(self.reload_btn)
        lay.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.report_view = QTextBrowser()
        self.report_view.setOpenExternalLinks(False)
        split.addWidget(self.report_view)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        rl.addWidget(self.scroll, 1)

        self.trust = QCheckBox()
        self.trust.toggled.connect(self._update_run_enabled)
        rl.addWidget(self.trust)
        self.run_btn = QPushButton("▶  Run")
        self.run_btn.setMinimumHeight(48)
        self.run_btn.setStyleSheet("QPushButton { font-size: 16px; font-weight: bold; background: #2d7d46;"
                                   " color: white; border-radius: 6px; }"
                                   "QPushButton:disabled { background: #666; color: #ccc; }")
        rl.addWidget(self.run_btn)
        self.blocked = QLabel()
        self.blocked.setWordWrap(True)
        self.blocked.setStyleSheet("color: #f85149;")
        rl.addWidget(self.blocked)
        split.addWidget(right)
        split.setSizes([420, 520])
        lay.addWidget(split, 1)

    def load(self, r: Report, saved: dict) -> None:
        self.report = r
        p = Path(r.script)
        self.title.setText(p.name)
        self.path.setText(f"  {p.parent}")
        self.report_view.setHtml(report_html(r))
        self.form = FormView(r.inputs)
        self.form.set_values(saved)
        self.scroll.setWidget(self.form)

        risky = r.risk_level in ("high", "critical")
        self.trust.setVisible(risky)
        self.trust.setChecked(False)
        self.trust.setText("I understand the risks above and I trust where this script came from"
                           if risky else "")
        self.blocked.setText("" if r.can_run else
                             "This script has problems that stop it from running (see ❌ on the left).")
        self._update_run_enabled()

    def _update_run_enabled(self) -> None:
        r = self.report
        ok = bool(r and r.can_run and (r.risk_level not in ("high", "critical") or self.trust.isChecked()))
        self.run_btn.setEnabled(ok)


# ====================================================================== window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("S2G: Script to GUI")
        self.resize(1000, 700)
        self.setAcceptDrops(True)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.home = HomePage(self.open_script)
        self.script = ScriptPage()
        self.runner = RunView()
        for w in (self.home, self.script, self.runner):
            self.stack.addWidget(w)

        self.script.home_btn.clicked.connect(self.go_home)
        self.script.reload_btn.clicked.connect(lambda: self.open_script(self.script.report.script))
        self.script.run_btn.clicked.connect(self.start_run)
        self.runner.back_clicked.connect(lambda: self.stack.setCurrentWidget(self.script))
        self.runner.again_clicked.connect(self.start_run)
        self.runner.stop_clicked.connect(self.stop_run)
        self.runner.send_text.connect(lambda t, m: self.bridge and self.bridge.send(t, mask=m))
        self.runner.end_input.connect(lambda: self.bridge and self.bridge.end_input())
        self.runner.install_clicked.connect(self.install_and_rerun)

        self.env_worker: Optional[EnvWorker] = None
        self.bridge: Optional[RunBridge] = None
        self.plan = None
        self.go_home()

    # ---------------------------------------------------------------- navigation
    def go_home(self) -> None:
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)

    def open_script(self, path: str) -> None:
        path = str(Path(path).expanduser().resolve())
        if not Path(path).is_file():
            QMessageBox.warning(self, "Not found", f"Couldn't find:\n{path}")
            return
        try:
            report = analyze(path)
        except Exception as e:
            QMessageBox.critical(self, "Couldn't read the script", f"{type(e).__name__}: {e}")
            return
        store.add_recent(path)
        self.script.load(report, store.saved_values(path))
        self.stack.setCurrentWidget(self.script)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for url in ev.mimeData().urls():
            if url.isLocalFile():
                self.open_script(url.toLocalFile())
                break

    # ---------------------------------------------------------------- running
    def start_run(self) -> None:
        r = self.script.report
        form = self.script.form
        if not r or not form or (self.bridge and self.bridge.running):
            return
        values = form.values()
        try:
            self.plan = build_plan(r, values)
        except MissingValueError as e:
            form.highlight({f.name for f in e.missing})
            self.stack.setCurrentWidget(self.script)
            QMessageBox.information(self, "A few things are missing", str(e))
            return
        except ValueError as e:
            self.stack.setCurrentWidget(self.script)
            QMessageBox.information(self, "Check your inputs", str(e))
            return
        form.highlight(set())
        if r.risk_level == "critical":
            ans = QMessageBox.warning(
                self, "Last check",
                "This script was rated CRITICAL risk. It may steal data or damage files.\n\n"
                "Only continue if you wrote it or fully trust the source.",
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                QMessageBox.StandardButton.Cancel)
            if ans != QMessageBox.StandardButton.Yes:
                return
        store.save_values(r.script, values, form.secret_fields())

        self.runner.reset(Path(r.script).name)
        self.runner.command.setText(self.plan.preview)
        self.stack.setCurrentWidget(self.runner)

        self.env_worker = EnvWorker(r, extra=store.extra_packages(r.script), parent=self)
        self.env_worker.log.connect(self.runner.setup_log)
        self.env_worker.done.connect(self._env_ready)
        self.env_worker.blocked.connect(lambda m: self.runner.show_result("bad", "⛔ Blocked", html.escape(m)))
        self.env_worker.error.connect(lambda m: self.runner.show_result(
            "bad", "Something went wrong while preparing", html.escape(m)))
        self.env_worker.start()

    def _env_ready(self, env) -> None:
        if not env.ok:
            body = html.escape(env.error)
            if env.failed_packages:
                body += "<br>" + "<br>".join(f"• <b>{html.escape(k)}</b>: {html.escape(v)}"
                                             for k, v in env.failed_packages.items())
            self.runner.show_result("bad", "Couldn't set up this script", body)
            return
        notes = []
        if env.missing_tools:
            notes.append("Missing system tools (the script may fail without them):<br>" + "<br>".join(
                f"• <b>{html.escape(t)}</b>: <code>{html.escape(h)}</code>" for t, h in env.missing_tools.items()))
        if env.vulnerabilities:
            notes.append("Installed packages with known security issues:<br>" + "<br>".join(
                f"• {html.escape(v.package)} {html.escape(v.version)}: {html.escape(', '.join(v.ids[:3]))}"
                for v in env.vulnerabilities))
        self._pending_notes = notes
        for n in self.plan.notes:
            self.runner.setup_log("ℹ️  " + n)
        self.runner.console.write("─" * 60 + "\n", "setup")

        self.bridge = RunBridge(env.python, self.plan, parent=self)
        self.bridge.output.connect(self.runner.script_output)
        self.bridge.waiting.connect(self.runner.set_waiting)
        self.bridge.finished.connect(self._finished)
        self.runner.set_phase("running")
        self.bridge.start()

    def _finished(self, res) -> None:
        self.runner.console.write(self.runner.errfilter.flush(), "err")
        notes = "<br><br>".join(getattr(self, "_pending_notes", []))
        details = res.errors
        if res.stopped_by_user:
            self.runner.show_result("stopped", f"⏹ Stopped after {res.seconds:.1f}s", notes, details)
        elif res.success:
            self.runner.show_result("good", f"✅ Finished in {res.seconds:.1f}s", notes, details)
        else:
            body = ""
            if res.crash:
                c = res.crash
                where = f" (line {c.line})" if c.line else ""
                body = f"<b>What happened{where}:</b> {html.escape(c.explanation)}"
                if c.suggestion:
                    body += f"<br><b>Try this:</b> {html.escape(c.suggestion)}"
                if c.error_type.endswith(("ModuleNotFoundError", "ImportError")):
                    m = re.search(r"'([^']+)'", c.detail)
                    if m:
                        mod = m.group(1).split(".")[0]
                        self.runner.offer_install(IMPORT_TO_PIP.get(mod, mod))
            else:
                body = f"The script exited with code {res.exit_code}."
            if notes:
                body += "<br><br>" + notes
            self.runner.show_result("bad", "💥 The script crashed", body, details)

    def stop_run(self) -> None:
        if self.bridge and self.bridge.running:
            self.runner.status.setText("Stopping…")
            self.bridge.stop()

    def install_and_rerun(self, pkg: str) -> None:
        if self.script.report and pkg:
            store.add_extra_package(self.script.report.script, pkg)
            self.start_run()

    def closeEvent(self, ev):
        if self.bridge and self.bridge.running:
            ans = QMessageBox.question(self, "Script still running",
                                       "A script is still running. Stop it and quit?")
            if ans != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
            self.bridge.run.stop(grace=1)
        if self.env_worker and self.env_worker.isRunning():
            self.env_worker.wait(3000)
        ev.accept()
