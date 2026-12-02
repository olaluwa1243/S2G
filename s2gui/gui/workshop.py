"""🛠️ Workshop: write or edit a script and watch its form appear as you type."""
from __future__ import annotations

import html
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from .. import workshop as ws
from .form import FormView

HINT_ICON = {"warn": "⚠️", "info": "ℹ️", "tip": "💡"}


class WorkshopPage(QWidget):
    try_it = Signal(str)       # path of a saved script to open in the normal Script screen

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path: Optional[Path] = None
        self.report = None
        self.form: Optional[FormView] = None
        self._dirty = False
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self.home_btn = QPushButton("← Home")
        title = QLabel("🛠️ Workshop")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        self.name_label = QLabel()
        self.name_label.setStyleSheet("color: gray;")
        top.addWidget(self.home_btn)
        top.addSpacing(10)
        top.addWidget(title)
        top.addWidget(self.name_label, 1)
        self.template_box = QComboBox()
        self.template_box.addItems(list(ws.TEMPLATES))
        self.template_box.setToolTip("Start from a working example")
        self.new_btn = QPushButton("＋ New from template")
        self.open_btn = QPushButton("📂 Open a script…")
        top.addWidget(self.template_box)
        top.addWidget(self.new_btn)
        top.addWidget(self.open_btn)
        lay.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.editor = QPlainTextEdit()
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(max(font.pointSize(), 11))
        self.editor.setFont(font)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setTabStopDistance(4 * self.editor.fontMetrics().horizontalAdvance(" "))
        self.editor.setPlaceholderText("Write a Python script here, or pick a template above.")
        split.addWidget(self.editor)

        right = QSplitter(Qt.Orientation.Vertical)
        form_box = QWidget()
        fl = QVBoxLayout(form_box)
        fl.setContentsMargins(0, 0, 0, 0)
        cap = QLabel("The form S2G builds from your script")
        cap.setStyleSheet("font-weight: bold;")
        fl.addWidget(cap)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        fl.addWidget(self.scroll, 1)
        right.addWidget(form_box)
        self.hint_view = QTextBrowser()
        self.hint_view.setOpenExternalLinks(False)
        right.addWidget(self.hint_view)
        right.setSizes([380, 220])
        split.addWidget(right)
        split.setSizes([520, 440])
        lay.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.cheat_btn = QPushButton("📋 What makes what")
        self.cheat_btn.setToolTip("Which code turns into which kind of field")
        self.save_btn = QPushButton("💾 Save")
        self.save_as_btn = QPushButton("Save as…")
        self.editor_btn = QPushButton("⧉ Open in my editor")
        self.editor_btn.setToolTip("Edit the saved file in your own code editor")
        self.status = QLabel()
        self.status.setStyleSheet("color: gray;")
        self.try_btn = QPushButton("▶  Try it")
        self.try_btn.setMinimumHeight(40)
        self.try_btn.setStyleSheet("QPushButton { font-weight: bold; background: #2d7d46; color: white;"
                                   " border-radius: 6px; padding: 6px 18px; }"
                                   "QPushButton:disabled { background: #666; color: #ccc; }")
        self.try_btn.setToolTip("Saves the script and opens it like any other tool: run it, pin it as an app")
        for b in (self.cheat_btn, self.save_btn, self.save_as_btn, self.editor_btn):
            bottom.addWidget(b)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.try_btn)
        lay.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.refresh)
        self.editor.textChanged.connect(self._changed)
        self.new_btn.clicked.connect(lambda: self.new_from_template(self.template_box.currentText()))
        self.open_btn.clicked.connect(self._open_dialog)
        self.save_btn.clicked.connect(self.save)
        self.save_as_btn.clicked.connect(self.save_as)
        self.editor_btn.clicked.connect(self.open_in_editor)
        self.cheat_btn.clicked.connect(self._cheat)
        self.try_btn.clicked.connect(self._try)
        self._loading = False

    # ---------------------------------------------------------------- loading
    def new_from_template(self, name: str) -> None:
        if not self._ok_to_leave():
            return
        filename, source = ws.TEMPLATES.get(name, ws.TEMPLATES[ws.DEFAULT_TEMPLATE])
        self.path = ws.new_script_path(filename)
        self._set_text(source)
        self.path.write_text(source, encoding="utf-8")
        self._dirty = False
        self._show_name()
        self.refresh()
        self.status.setText("Saved a copy in your Workshop folder.")

    def open_file(self, path: str) -> None:
        if not self._ok_to_leave():
            return
        p = Path(path).expanduser()
        self.path = p
        self._set_text(p.read_text(encoding="utf-8", errors="replace"))
        self._dirty = False
        self._show_name()
        self.refresh()
        self.status.setText("")

    def _open_dialog(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Open a script", str(ws.workshop_dir()), "Python (*.py *.pyw)")
        if f:
            self.open_file(f)

    def _set_text(self, text: str) -> None:
        self._loading = True
        self.editor.setPlainText(text)
        self._loading = False

    def _show_name(self) -> None:
        self.name_label.setText(f"  {self.path.name}{' •' if self._dirty else ''}" if self.path else "  (not saved)")

    # ---------------------------------------------------------------- live preview
    def _changed(self) -> None:
        if self._loading:
            return
        self._dirty = True
        self._show_name()
        self._timer.start()

    def refresh(self) -> None:
        source = self.editor.toPlainText()
        name = self.path.name if self.path else "workshop.py"
        try:
            self.report = ws.analyze_text(source, name)
        except Exception as e:  # noqa: BLE001  half-typed code must never crash the window
            self.report = None
            self.hint_view.setHtml(f"<p>⚠️ Couldn't read that yet: {html.escape(type(e).__name__)}: {html.escape(str(e))}</p>")
            return
        old = self.form.values() if self.form else {}
        self.form = FormView(self.report.inputs)
        self.form.set_values(old)
        self.scroll.setWidget(self.form)
        items = ws.hints(self.report, source)
        self.hint_view.setHtml("".join(
            f"<p>{HINT_ICON[h.kind]} {html.escape(h.text)}</p>" for h in items)
            or "<p>✅ Nothing to fix.</p>")
        self.try_btn.setEnabled(self.report.can_run and bool(source.strip()))

    # ---------------------------------------------------------------- saving
    def save(self) -> bool:
        if self.path is None:
            return self.save_as()
        try:
            self.path.write_text(self.editor.toPlainText(), encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, "Couldn't save", f"{e}")
            return False
        self._dirty = False
        self._show_name()
        self.status.setText(f"Saved {self.path}")
        return True

    def save_as(self) -> bool:
        start = str(self.path) if self.path else str(ws.workshop_dir() / "script.py")
        f, _ = QFileDialog.getSaveFileName(self, "Save script as", start, "Python (*.py)")
        if not f:
            return False
        self.path = Path(f if f.endswith((".py", ".pyw")) else f + ".py")
        return self.save()

    def _ok_to_leave(self) -> bool:
        if not self._dirty or not self.editor.toPlainText().strip():
            return True
        if self.path is not None:
            self.save()        # it already lives in a file: keep it current instead of asking
            return True
        r = QMessageBox.question(self, "Unsaved script", "Save this script first?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                 | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Cancel:
            return False
        return self.save() if r == QMessageBox.StandardButton.Yes else True

    def leave(self) -> bool:
        """Called when going Home: saves a file that already has a name."""
        return self._ok_to_leave()

    def _try(self) -> None:
        if self.path is None and not self.save_as():
            return
        if not self.save():
            return
        self.try_it.emit(str(self.path))

    def open_in_editor(self) -> None:
        if self.path is None and not self.save_as():
            return
        self.save()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path)))

    def _cheat(self) -> None:
        rows = "".join(f"<tr><td><code>{html.escape(a)}</code></td><td>→ {html.escape(b)}</td></tr>"
                       for a, b in ws.CHEAT_SHEET)
        self.hint_view.setHtml(f"<p><b>What makes what</b></p><table cellpadding='4'>{rows}</table>")
