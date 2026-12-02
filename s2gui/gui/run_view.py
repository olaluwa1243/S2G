"""The run screen: setup log, live output, input bar, stop, result."""
from __future__ import annotations

import re
import time
from pathlib import Path

import html as _html
import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QTextCharFormat, QTextCursor
from typing import Optional

from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..runner import StderrFilter
from ..runner.output import AnsiStream, strip_ansi
from ..runner import results as rs
from ..runner import export
from . import store

_URL = re.compile(r"https?://[^\s<>\"']+")


class ResultsPanel(QFrame):
    """After a run: the files it made or changed, with a preview. The result, not the log."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("results")
        self.setStyleSheet("#results { border: 1px solid #3fb950; border-radius: 6px; }")
        lay = QVBoxLayout(self)
        self.heading = QLabel()
        self.heading.setStyleSheet("font-size: 14px; font-weight: bold;")
        self.heading.setWordWrap(True)
        lay.addWidget(self.heading)
        body = QHBoxLayout()
        left = QVBoxLayout()
        self.files = QListWidget()
        self.files.setMinimumWidth(260)
        self.files.currentRowChanged.connect(self._select)
        self.files.itemDoubleClicked.connect(lambda _i: self.open_file())
        left.addWidget(self.files, 1)
        btns = QHBoxLayout()
        self.open_btn = QPushButton("Open")
        self.open_btn.clicked.connect(self.open_file)
        self.folder_btn = QPushButton("Show in folder")
        self.folder_btn.clicked.connect(self.open_folder)
        btns.addWidget(self.open_btn)
        btns.addWidget(self.folder_btn)
        left.addLayout(btns)
        body.addLayout(left, 2)
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)
        self.preview.setFont(QFont("monospace"))
        body.addWidget(self.preview, 3)
        lay.addLayout(body, 1)
        self.changes: list[rs.Change] = []
        self.hide()

    def load(self, changes: list[rs.Change]) -> None:
        self.changes = changes
        self.files.clear()
        real = [c for c in changes if not c.is_log]
        n = len(real)
        logs = len(changes) - n
        if n:
            self.heading.setText(f"📄 {n} file{'s' if n != 1 else ''} made or changed"
                                 + (f" (+{logs} log)" if logs else ""))
        else:
            self.heading.setText("📜 Only log files changed")
        for c in changes:
            icon = "📜" if c.is_log else ("🆕" if c.kind == "new" else "✏️")
            bits = [rs.human_size(c.size)]
            lines = rs.count_lines(c.path)
            if lines is not None and not c.is_log:
                bits.insert(0, f"{lines} line{'s' if lines != 1 else ''}")
            item = QListWidgetItem(f"{icon} {c.name}   ·  {' · '.join(bits)}")
            item.setToolTip(c.path)
            self.files.addItem(item)
        self.setVisible(bool(changes))
        if changes:
            self.files.setCurrentRow(0)

    def current(self):
        i = self.files.currentRow()
        return self.changes[i] if 0 <= i < len(self.changes) else None

    def _select(self, i: int) -> None:
        c = self.current()
        if not c:
            self.preview.clear()
            return
        text = rs.preview(c.path)
        if text is None:
            self.preview.setHtml(f"<i>{_html.escape(c.name)} isn't a text file. Use Open to view it.</i>")
        elif not text.strip():
            self.preview.setHtml("<i>The file is empty.</i>")
        else:
            esc = _html.escape(text)
            esc = _URL.sub(lambda m: f"<a href='{m.group(0)}'>{m.group(0)}</a>", esc)
            self.preview.setHtml(f"<pre style='white-space:pre-wrap'>{esc}</pre>")

    def open_file(self) -> None:
        c = self.current()
        if c:
            QDesktopServices.openUrl(QUrl.fromLocalFile(c.path))

    def open_folder(self) -> None:
        c = self.current()
        if c:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(c.path)))

_SECRET = re.compile(r"(password|passwd|token|secret|api[ _-]?key|pin\b)", re.I)

COLORS = {"out": None, "err": "#e0a030", "s2g": "#4aa3df", "setup": "#8a8a8a",
          "good": "#3fb950", "bad": "#f85149"}


class Console(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        f = QFont("monospace")
        f.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(f)
        self.setMaximumBlockCount(20000)  # keep memory in check on chatty scripts
        self._cr_pending = False

    def clear(self) -> None:
        super().clear()
        self._cr_pending = False

    def write(self, text: str, kind: str = "out", color: str | None = None, bold: bool = False) -> None:
        cur = self.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        if color or COLORS.get(kind):
            fmt.setForeground(QColor(color or COLORS[kind]))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        # carriage returns (progress bars): like a terminal, \r only moves to the
        # start of the line; the old text is replaced once new text arrives.
        for i, part in enumerate(text.split("\r")):
            if i > 0:
                self._cr_pending = True
            if not part:
                continue
            if self._cr_pending and not part.startswith("\n"):
                cur.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cur.removeSelectedText()
            self._cr_pending = False
            cur.insertText(part, fmt)
        self.setTextCursor(cur)
        self.ensureCursorVisible()


class RunView(QWidget):
    stop_clicked = Signal()
    again_clicked = Signal()
    back_clicked = Signal()
    send_text = Signal(str, bool)      # text, masked
    end_input = Signal()
    install_clicked = Signal(str)      # missing package to add
    tool_install_clicked = Signal(str)  # missing system program to install with winget
    explain_clicked = Signal()
    allow_clicked = Signal(str, str)   # sandbox: kind (network|read|write), path

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.status = QLabel()
        top.addWidget(self.title)
        top.addStretch()
        top.addWidget(self.status)
        lay.addLayout(top)

        self.command = QLabel()
        self.command.setStyleSheet("color: gray; font-family: monospace;")
        self.command.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.command.setWordWrap(True)
        self.command.setMinimumWidth(1)
        lay.addWidget(self.command)

        self.results = ResultsPanel()
        lay.addWidget(self.results, 2)

        self.console = Console()
        lay.addWidget(self.console, 1)

        # the built-in terminal (only for terminal-mode runs)
        from .terminal_view import TerminalView
        self.term = TerminalView()
        self.term.hide()
        lay.addWidget(self.term, 3)
        self.terminal_mode = False

        # input bar (only active while the script waits for typing)
        self.input_row = QWidget()
        ir = QHBoxLayout(self.input_row)
        ir.setContentsMargins(0, 0, 0, 0)
        self.prompt = QLabel("Script is asking:")
        self.prompt.setStyleSheet("font-weight: bold; color: #4aa3df;")
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type your answer and press Enter")
        self.input.returnPressed.connect(self._send)
        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self._send)
        self.eof_btn = QPushButton("No more input")
        self.eof_btn.setToolTip("Tells the script you're done typing (like Ctrl+D)")
        self.eof_btn.clicked.connect(self.end_input.emit)
        ir.addWidget(self.prompt)
        ir.addWidget(self.input, 1)
        ir.addWidget(self.send_btn)
        ir.addWidget(self.eof_btn)
        lay.addWidget(self.input_row)

        # result banner
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.banner.hide()
        lay.addWidget(self.banner)

        self.ai_box = QTextBrowser()
        self.ai_box.setOpenExternalLinks(True)
        self.ai_box.setMaximumHeight(260)
        self.ai_box.setStyleSheet("QTextBrowser { border: 1px solid #6f42c1; border-radius: 6px; padding: 6px; }")
        self.ai_box.hide()
        lay.addWidget(self.ai_box)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(self.console.font())
        self.details.setMaximumHeight(220)
        self.details.hide()
        lay.addWidget(self.details)

        # buttons
        row = QHBoxLayout()
        self.back_btn = QPushButton("← Back to form")
        self.back_btn.clicked.connect(self.back_clicked.emit)
        self.details_btn = QPushButton("Show technical details")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(self._toggle_details)
        self.details_btn.hide()
        self.install_btn = QPushButton()
        self.install_btn.hide()
        self.install_btn.clicked.connect(lambda: self.install_clicked.emit(self.install_btn.property("pkg")))
        self.tool_btn = QPushButton()
        self.tool_btn.hide()
        self.tool_btn.clicked.connect(lambda: self.tool_install_clicked.emit(self.tool_btn.property("tool")))
        self.allow_btn = QPushButton()
        self.allow_btn.hide()
        self.allow_btn.clicked.connect(lambda: self.allow_clicked.emit(
            self.allow_btn.property("kind"), self.allow_btn.property("path") or ""))
        self.ai_btn = QPushButton("🤖 Explain with AI")
        self.ai_btn.setToolTip("Sends the error and nearby code (secrets masked) to the AI you picked")
        self.ai_btn.clicked.connect(self.explain_clicked.emit)
        self.ai_btn.hide()
        self.log_btn = QPushButton("Show log")
        self.log_btn.setCheckable(True)
        self.log_btn.toggled.connect(self._toggle_log)
        self.log_btn.hide()
        self.copy_btn = QPushButton("Copy output")
        self.copy_btn.setToolTip("Copies what the script printed (not the setup steps)")
        self.copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.script_text()))
        self.save_btn = QPushButton("Save output…")
        self.save_btn.setToolTip("Save what the script printed: text, Markdown, web page, JSON or CSV")
        self.save_btn.clicked.connect(self._save_dialog)
        self.auto_chk = QCheckBox("Auto-save")
        self.auto_chk.setToolTip("Save every run's output to a folder you pick, in the last file type you used")
        self.auto_chk.setChecked(bool(store.setting("autosave", False)) and bool(store.setting("autosave_dir")))
        self.auto_chk.toggled.connect(self._auto_toggled)
        self.stop_btn = QPushButton("■ Stop")
        self.stop_btn.setStyleSheet("QPushButton { background: #d9534f; color: white; padding: 6px 18px; }"
                                    "QPushButton:disabled { background: rgba(128,128,128,0.25); color: rgba(128,128,128,0.8); }")
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        self.again_btn = QPushButton("▶ Run again")
        self.again_btn.clicked.connect(self.again_clicked.emit)
        row.addWidget(self.back_btn)
        row.addWidget(self.details_btn)
        row.addWidget(self.install_btn)
        row.addWidget(self.tool_btn)
        row.addWidget(self.allow_btn)
        row.addWidget(self.ai_btn)
        row.addStretch()
        row.addWidget(self.log_btn)
        row.addWidget(self.copy_btn)
        row.addWidget(self.save_btn)
        row.addWidget(self.auto_chk)
        row.addWidget(self.stop_btn)
        row.addWidget(self.again_btn)
        lay.addLayout(row)

        self.errfilter = StderrFilter()
        self.transcript: list[str] = []
        self.script_name = "script"
        self.ansi = {"out": AnsiStream(), "err": AnsiStream()}

    # ---------------------------------------------------------------- states
    def reset(self, title: str, terminal: bool = False) -> None:
        self.terminal_mode = terminal
        self._detach_terminal()
        self.term.reset()
        self.term.live = False
        self.term.setVisible(terminal)
        self.title.setText(title)
        self.script_name = Path(title).stem or "script"
        self.transcript = []
        self.ansi = {"out": AnsiStream(), "err": AnsiStream()}
        self.command.clear()
        self.console.clear()
        self.banner.hide()
        self.details.hide()
        self.details.clear()
        self.details_btn.hide()
        self.details_btn.setChecked(False)
        self.install_btn.hide()
        self.tool_btn.hide()
        self.allow_btn.hide()
        self.ai_btn.hide()
        self.ai_btn.setEnabled(True)
        self.ai_box.hide()
        self.ai_box.clear()
        self.results.load([])
        self.log_btn.setChecked(False)
        self.log_btn.hide()
        self.console.show()
        self.errfilter = StderrFilter()
        self.setup_hidden: list[str] = []
        self.set_waiting(None)
        self.set_phase("setup")

    def set_phase(self, phase: str) -> None:
        """setup | running | done"""
        labels = {"setup": "⏳ Preparing…", "running": "🟢 Running", "done": ""}
        self.status.setText(labels.get(phase, ""))
        busy = phase in ("setup", "running")
        self.save_btn.setEnabled(phase != "setup")
        self.stop_btn.setEnabled(phase == "running")
        self.again_btn.setEnabled(not busy)
        self.back_btn.setEnabled(not busy)

    # ---------------------------------------------------------------- terminal mode
    def term_size(self) -> tuple[int, int]:
        return self.term.cols, self.term.rows

    def attach_terminal(self, write, resize) -> None:
        """Hook the panel to a running PtyRun: keystrokes out, size changes out."""
        self._detach_terminal()
        self._term_links = (write, resize)
        self.term.typed.connect(write)
        self.term.resized.connect(resize)
        self.term.live = True
        resize(self.term.cols, self.term.rows)
        self.console.setMaximumHeight(90)  # setup lines stay visible, the terminal gets the room
        self.term.setFocus()

    def _detach_terminal(self) -> None:
        links = getattr(self, "_term_links", None)
        if links:
            for sig, slot in ((self.term.typed, links[0]), (self.term.resized, links[1])):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._term_links = None
        self.console.setMaximumHeight(16777215)

    def set_waiting(self, prompt) -> None:
        if self.terminal_mode:
            prompt = None  # you type straight into the terminal
        on = prompt is not None
        self.input_row.setEnabled(on)
        self.input_row.setVisible(on)
        self.input.clear()
        if on:
            held = self.errfilter.take_pending()  # e.g. getpass() prompt on stderr
            if held:
                self._emit(held, "err")
            p = strip_ansi(prompt).strip() or "Script is waiting for input"
            self.prompt.setText(f"❓ {p[:80]}")
            secret = bool(_SECRET.search(p))
            self.input.setEchoMode(QLineEdit.EchoMode.Password if secret else QLineEdit.EchoMode.Normal)
            self.input.setFocus()
            self.status.setText("⌨️ Waiting for your answer")
        else:
            self.prompt.setText("Script is asking:")
            self.input.setEchoMode(QLineEdit.EchoMode.Normal)

    # ---------------------------------------------------------------- output
    def setup_log(self, line: str) -> None:
        # indented lines are raw installer output: keep them for the details view only
        if line.startswith("   "):
            self.setup_hidden.append(line.strip())
            return
        self.console.write(line + "\n", "setup")

    def script_output(self, text: str, stream: str) -> None:
        if self.terminal_mode:
            self.term.feed(text)
            return
        if stream == "err":
            text = self.errfilter.feed(text)
            if not text:
                return
        self._emit(text, stream)

    def _emit(self, text: str, stream: str) -> None:
        """Script output: colors rendered, other terminal codes (links, titles) cleaned out."""
        for piece, color, bold in self.ansi.get(stream, self.ansi["out"]).feed(text):
            self.transcript.append(piece)
            self.console.write(piece, stream, color, bold)

    def flush_errors(self) -> None:
        """Release whatever the stderr filter was still holding (end of run)."""
        rest = self.errfilter.flush()
        if rest:
            self._emit(rest, "err")
        for stream, a in self.ansi.items():
            for piece, color, bold in a.flush():
                self.transcript.append(piece)
                self.console.write(piece, stream, color, bold)

    def script_text(self) -> str:
        """Only what the script itself printed, with progress-bar redraws collapsed."""
        if self.terminal_mode:
            return self.term.plain_text()
        lines = []
        for line in "".join(self.transcript).split("\n"):
            parts = [seg for seg in line.split("\r") if seg]
            lines.append(parts[-1] if parts else "")
        return "\n".join(lines)

    last_meta: dict = {}

    def default_save_name(self) -> str:
        return export.default_name(self.script_name, store.setting("save_fmt", export.DEFAULT_FORMAT))

    def save_output(self, path: str, fmt: str = "") -> str:
        fmt = fmt or export.format_from_filter("", path)
        meta = {"tool": self.script_name, **self.last_meta}
        return export.save(path, self.script_text(), fmt, meta)

    def _save_dialog(self) -> None:
        fmt0 = store.setting("save_fmt", export.DEFAULT_FORMAT)
        folder = store.setting("save_dir") or str(Path.home())
        start = str(Path(folder) / export.default_name(self.script_name, fmt0))
        label, ext = export.FORMATS[fmt0]
        path, chosen = QFileDialog.getSaveFileName(self, "Save output", start, export.filters(),
                                                   f"{label} (*{ext})")
        if not path:
            return
        fmt = export.format_from_filter(chosen, path)
        try:
            final = self.save_output(path, fmt)
        except OSError as e:
            self.status.setText(f"⚠️ Couldn't save: {e.strerror or e}")
            return
        store.set_setting("save_fmt", fmt)
        store.set_setting("save_dir", str(Path(final).parent))
        self.status.setText(f"💾 Saved to {Path(final).name}")

    def _auto_toggled(self, on: bool) -> None:
        if on and not store.setting("autosave_dir"):
            d = QFileDialog.getExistingDirectory(self, "Where should S2G save each run?",
                                                 store.setting("save_dir") or str(Path.home()))
            if not d:
                self.auto_chk.blockSignals(True)
                self.auto_chk.setChecked(False)
                self.auto_chk.blockSignals(False)
                return
            store.set_setting("autosave_dir", d)
        store.set_setting("autosave", on)
        if on:
            self.status.setText(f"💾 Every run will be saved in {store.setting('autosave_dir')}")

    def autosave(self) -> Optional[str]:
        """Called when a run ends. Returns the saved path, or None."""
        d = store.setting("autosave_dir")
        if not (self.auto_chk.isChecked() and d and self.script_text().strip()):
            return None
        fmt = store.setting("save_fmt", export.DEFAULT_FORMAT)
        try:
            Path(d).mkdir(parents=True, exist_ok=True)
            final = self.save_output(str(Path(d) / export.default_name(self.script_name, fmt)), fmt)
        except OSError as e:
            self.status.setText(f"⚠️ Auto-save failed: {e.strerror or e}")
            return None
        self.status.setText(f"💾 Auto-saved to {Path(final).name}")
        return final

    def show_result(self, kind: str, headline: str, body: str = "", details: str = "") -> None:
        """kind: good | bad | stopped | warn"""
        bg = {"good": "#1f6f3f", "bad": "#8b2c2c", "stopped": "#555", "warn": "#7a5a12"}[kind]
        html = f"<b style='font-size:14px'>{headline}</b>"
        if body:
            html += f"<br>{body}"
        self.banner.setText(html)
        self.banner.setStyleSheet(f"background:{bg}; color:white; padding:10px; border-radius:6px;")
        self.banner.show()
        parts = []
        if details.strip():
            parts.append("── Error output ──\n" + details.strip())
        if self.setup_hidden:
            parts.append("── Setup log ──\n" + "\n".join(self.setup_hidden))
        if parts:
            self.details.setPlainText("\n\n".join(parts))
            self.details_btn.show()
        self.set_phase("done")
        self.set_waiting(None)
        self.term.live = False
        self.term.update()

    def show_files(self, changes) -> None:
        """Results first: the files list takes the space, the log folds behind a button."""
        self.results.load(changes)
        has_real = any(not c.is_log for c in changes)
        # only logs changed: keep the panel small, the console is still the main thing
        self.results.setMaximumHeight(16777215 if has_real else 180)
        if has_real:
            self.log_btn.setChecked(False)
            self.console.hide()
            self.log_btn.show()

    def _toggle_log(self, on: bool) -> None:
        self.console.setVisible(on)
        self.log_btn.setText("Hide log" if on else "Show log")

    def offer_install(self, pkg: str) -> None:
        self.install_btn.setText(f"Install “{pkg}” and run again")
        self.install_btn.setProperty("pkg", pkg)
        self.install_btn.show()

    def offer_tool_install(self, tool: str, label: str) -> None:
        self.tool_btn.setText(f"⬇ Install {label} for me")
        self.tool_btn.setProperty("tool", tool)
        self.tool_btn.setEnabled(True)
        self.tool_btn.show()

    def tool_install_done(self, ok: bool, msg: str) -> None:
        if ok:
            self.tool_btn.hide()
            self.status.setText("✅ " + msg + " Press ▶ Run again.")
        else:
            self.tool_btn.setEnabled(True)
            self.status.setText("⚠️ " + msg)

    def offer_explain(self) -> None:
        self.ai_btn.setText("🤖 Explain with AI")
        self.ai_btn.setEnabled(True)
        self.ai_btn.show()

    def ai_busy(self, what: str) -> None:
        self.ai_btn.setEnabled(False)
        self.ai_btn.setText("🤖 Asking…")
        self.ai_box.setMarkdown(f"⏳ Asking {what}…")
        self.ai_box.show()

    def ai_answer(self, text: str, who: str = "") -> None:
        self.ai_box.setMarkdown(f"#### 🤖 {who}\n\n{text}" if who else text)
        self.ai_box.show()
        self.ai_btn.setText("🤖 Ask again")
        self.ai_btn.setEnabled(True)

    def ai_failed(self, msg: str) -> None:
        self.ai_box.setMarkdown(f"❌ {msg}")
        self.ai_box.show()
        self.ai_btn.setText("🤖 Try again")
        self.ai_btn.setEnabled(True)

    def offer_allow(self, kind: str, path: str, label: str) -> None:
        self.allow_btn.setText(label)
        self.allow_btn.setProperty("kind", kind)
        self.allow_btn.setProperty("path", path)
        self.allow_btn.show()

    def _toggle_details(self, on: bool) -> None:
        self.details.setVisible(on)
        self.details_btn.setText("Hide technical details" if on else "Show technical details")

    def _send(self) -> None:
        if not self.input_row.isEnabled():
            return
        masked = self.input.echoMode() == QLineEdit.EchoMode.Password
        text = self.input.text()
        self.set_waiting(None)
        self.status.setText("🟢 Running")
        self.send_text.emit(text, masked)
