"""Builds the form from the analyzer's InputFields."""
from __future__ import annotations

import re
import shlex
from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)

from ..analyzer.report import InputField

_SAVE_WORDS = re.compile(r"(output|out_|_out|dest|save|export|target)", re.I)


class FieldEditor(QWidget):
    """One input: the right widget for the field, plus value()/set_value()."""

    def __init__(self, f: InputField, parent=None):
        super().__init__(parent)
        self.f = f
        self.edit: Optional[QLineEdit] = None
        self.check: Optional[QCheckBox] = None
        self.combo: Optional[QComboBox] = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        if f.widget == "checkbox":
            self.check = QCheckBox("Yes")
            self.check.setChecked(bool(f.default))
            lay.addWidget(self.check)
            lay.addStretch()
            return

        if f.widget == "dropdown" and f.choices:
            self.combo = QComboBox()
            if not f.required:
                default = f" ({f.default})" if f.default not in (None, "") else ""
                self.combo.addItem(f"Script default{default}", None)
            for c in f.choices:
                self.combo.addItem(str(c), c)
            if f.default in f.choices and not f.required:
                pass  # "Script default" already covers it
            lay.addWidget(self.combo, 1)
            self.combo.currentIndexChanged.connect(lambda _: self.mark_error(False))
            return

        self.edit = QLineEdit()
        if f.widget == "password":
            self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        if f.value_type == "int":
            self.edit.setValidator(QIntValidator())
        elif f.value_type == "float":
            v = QDoubleValidator()
            v.setNotation(QDoubleValidator.Notation.StandardNotation)
            self.edit.setValidator(v)

        if f.source == "constant":
            self.edit.setText("" if f.default is None else str(f.default))
        elif f.default not in (None, ""):
            self.edit.setPlaceholderText(f"Leave empty to use: {f.default}")
        elif f.source == "input()":
            self.edit.setPlaceholderText("Optional: fill now, or answer while it runs")
        elif f.multiple:
            self.edit.setPlaceholderText("Separate multiple values with spaces")
        lay.addWidget(self.edit, 1)
        self.edit.textChanged.connect(lambda _: self.mark_error(False))

        if f.widget in ("file", "folder"):
            btn = QPushButton("Browse…")
            btn.clicked.connect(self._browse)
            lay.addWidget(btn)

    # ---------------------------------------------------------------- browsing
    def _browse(self) -> None:
        f = self.f
        start = self.edit.text() if self.edit else ""
        if f.widget == "folder":
            path = QFileDialog.getExistingDirectory(self, f"Choose: {f.label}", start)
            if path:
                self.edit.setText(path)
            return
        if f.multiple:
            paths, _ = QFileDialog.getOpenFileNames(self, f"Choose: {f.label}", start)
            if paths:
                self.edit.setText(" ".join(shlex.quote(p) for p in paths))
            return
        if _SAVE_WORDS.search(f.name):
            path, _ = QFileDialog.getSaveFileName(self, f"Save as: {f.label}", start)
        else:
            path, _ = QFileDialog.getOpenFileName(self, f"Choose: {f.label}", start)
        if path:
            self.edit.setText(path)

    # ---------------------------------------------------------------- values
    def value(self) -> Any:
        if self.check is not None:
            return self.check.isChecked()
        if self.combo is not None:
            return self.combo.currentData()
        text = self.edit.text().strip() if self.edit else ""
        if text == "":
            return None
        if self.f.value_type == "int":
            try:
                return int(text)
            except ValueError:
                return text  # build_plan will complain with a friendly message
        if self.f.value_type == "float":
            try:
                return float(text.replace(",", "."))
            except ValueError:
                return text
        return text

    def set_value(self, v: Any) -> None:
        if v is None:
            return
        if self.check is not None:
            self.check.setChecked(bool(v))
        elif self.combo is not None:
            i = self.combo.findData(v)
            if i >= 0:
                self.combo.setCurrentIndex(i)
        elif self.edit is not None:
            self.edit.setText(" ".join(map(str, v)) if isinstance(v, list) else str(v))

    def mark_error(self, on: bool) -> None:
        target = self.edit or self.combo
        if target is not None:
            target.setStyleSheet("border: 2px solid #d9534f;" if on else "")


class FormView(QWidget):
    """All the fields, grouped by where they come from."""

    GROUPS = [
        ("options", "Options", "The settings this tool accepts."),
        ("questions", "Questions the script will ask",
         "Fill these in now, or leave them empty and answer while it runs."),
        ("settings", "Settings inside the script",
         "Values written at the top of the script. Changes only apply to this run, your file isn't modified."),
    ]

    COLLAPSE_OVER = 6  # only hide extras when there are more than this many options

    def __init__(self, fields: list[InputField], parent=None):
        super().__init__(parent)
        self.editors: dict[str, FieldEditor] = {}
        self.advanced: set[str] = set()
        self.more_button: Optional[QToolButton] = None
        self.more_panel: Optional[QWidget] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        buckets: dict[str, list[InputField]] = {"options": [], "questions": [], "settings": []}
        for f in fields:
            key = "questions" if f.source == "input()" else "settings" if f.source == "constant" else "options"
            buckets[key].append(f)

        for key, title, hint in self.GROUPS:
            if not buckets[key]:
                continue
            box = QGroupBox(title)
            v = QVBoxLayout(box)
            h = QLabel(hint)
            h.setWordWrap(True)
            h.setStyleSheet("color: gray;")
            v.addWidget(h)
            main, extra = (split_main(buckets[key], self.COLLAPSE_OVER) if key == "options"
                           else (buckets[key], []))
            form = self._make_form()
            for f in main:
                self._add_row(form, f)
            v.addLayout(form)
            if extra:
                self.advanced = {f.name for f in extra}
                btn = QToolButton()
                btn.setCheckable(True)
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                btn.setArrowType(Qt.ArrowType.RightArrow)
                btn.setText(f"More options ({len(extra)})")
                btn.setStyleSheet("QToolButton { border: none; font-weight: bold; padding: 4px 0; }")
                panel = QWidget()
                pf = self._make_form()
                pf.setContentsMargins(0, 0, 0, 0)
                panel.setLayout(pf)
                for f in extra:
                    self._add_row(pf, f)
                panel.setVisible(False)
                btn.toggled.connect(self.set_expanded)
                v.addWidget(btn)
                v.addWidget(panel)
                self.more_button, self.more_panel = btn, panel
            outer.addWidget(box)

        if not fields:
            empty = QLabel("This script doesn't take any inputs. Just press Run.")
            empty.setStyleSheet("color: gray; padding: 12px;")
            outer.addWidget(empty)
        outer.addStretch()

    @staticmethod
    def _make_form() -> QFormLayout:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        return form

    def _add_row(self, form: QFormLayout, f: InputField) -> None:
        label = f.label + (" *" if f.required and f.source not in ("input()",) else "")
        lab = QLabel(label)
        if f.help and f.help.strip() != f.label:
            lab.setToolTip(f.help)
        if f.source == "input()" and f.multiple:
            note = QLabel("Asked repeatedly while it runs. You'll answer in the console.")
            note.setStyleSheet("color: gray;")
            form.addRow(lab, note)
            return
        ed = FieldEditor(f)
        self.editors[f.name] = ed
        cell = QWidget()
        cl = QVBoxLayout(cell)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(2)
        cl.addWidget(ed)
        if f.help and f.help.strip().rstrip(":?> ") != f.label:
            hl = QLabel(f.help)
            hl.setWordWrap(True)
            hl.setStyleSheet("color: gray; font-size: 11px;")
            cl.addWidget(hl)
        form.addRow(lab, cell)

    # ---------------------------------------------------------------- collapse
    def expanded(self) -> bool:
        return bool(self.more_button and self.more_button.isChecked())

    def set_expanded(self, on: bool) -> None:
        if not self.more_panel or not self.more_button:
            return
        if self.more_button.isChecked() != on:
            self.more_button.setChecked(on)  # re-enters via toggled
            return
        self.more_panel.setVisible(on)
        self.more_button.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        n = len(self.advanced)
        self.more_button.setText("Fewer options" if on else f"More options ({n})")

    def values(self) -> dict[str, Any]:
        return {name: ed.value() for name, ed in self.editors.items()}

    def set_values(self, values: dict[str, Any]) -> None:
        touched = False
        for k, v in values.items():
            if k in self.editors:
                self.editors[k].set_value(v)
                if k in self.advanced and _is_custom(self.editors[k].f, v):
                    touched = True
        if touched:
            self.set_expanded(True)

    def secret_fields(self) -> set[str]:
        return {n for n, e in self.editors.items() if e.f.widget == "password"}

    def highlight(self, names: set[str]) -> None:
        for n, ed in self.editors.items():
            ed.mark_error(n in names)
        if names & self.advanced:
            self.set_expanded(True)


def _is_custom(f: InputField, v: Any) -> bool:
    """True when a saved value differs from what the script would do anyway."""
    if v is None or v == "" or v == []:
        return False
    if f.widget == "checkbox":
        return bool(v) != bool(f.default)
    return v != f.default


def split_main(fields: list[InputField], limit: int) -> tuple[list[InputField], list[InputField]]:
    """Split options into (always shown, tucked under "More options").

    Shown: required fields, positionals, and text-like fields with no default
    (the things you actually have to think about). Everything with a sensible
    default goes under More options, but only when there are enough fields
    for the form to feel long.
    """
    if len(fields) <= limit:
        return fields, []

    def essential(f: InputField) -> bool:
        if f.required or f.position is not None:
            return True
        if f.widget in ("checkbox", "dropdown"):
            return False
        return f.default in (None, "")

    main = [f for f in fields if essential(f)]
    if not main:
        main = fields[:3]
    extra = [f for f in fields if f not in main]
    if len(extra) < 3:  # not worth a fold for one or two fields
        return fields, []
    return main, extra
