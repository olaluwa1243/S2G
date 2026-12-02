"""Builds the form from the analyzer's InputFields."""
from __future__ import annotations

import re
import shlex
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)

from ..analyzer.commands import active_paths, is_active
from ..analyzer.report import InputField

from ..analyzer.inputs import is_output


class FieldEditor(QWidget):
    """One input: the right widget for the field, plus value()/set_value()."""

    changed = Signal()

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
            self.check.toggled.connect(lambda _: self.changed.emit())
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
            self.combo.currentIndexChanged.connect(lambda _: self.changed.emit())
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
        self.edit.textChanged.connect(lambda _: self.changed.emit())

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
        if is_output(f):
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


class _Section:
    """One collapsible block of options (an argparse group / optparse OptionGroup)."""

    def __init__(self, title: str, names: list[str], button: QToolButton, panel: QWidget, form: QFormLayout):
        self.title, self.names, self.button, self.panel, self.form = title, names, button, panel, form
        self.saved_open: Optional[bool] = None  # state before a search took over


class FormView(QWidget):
    """All the fields, grouped by where they come from.

    Long option lists are tamed one of two ways:
      * the script groups its options (argparse groups, optparse OptionGroups):
        one collapsible section per group, like the tool's own --help;
      * no groups: essentials up top, the rest under "More options".
    Big forms also get a search box that filters every row.
    """

    GROUPS = [
        ("options", "Options", "The settings this tool accepts."),
        ("questions", "Questions the script will ask",
         "Fill these in now, or leave them empty and answer while it runs."),
        ("settings", "Settings inside the script",
         "Values written at the top of the script. Changes only apply to this run, your file isn't modified."),
    ]

    COLLAPSE_OVER = 6   # only hide extras when there are more than this many options
    SEARCH_OVER = 20    # show the search box past this many fields (or whenever there are sections)
    MAIN = "Main"       # options declared outside any group

    def __init__(self, fields: list[InputField], parent=None):
        super().__init__(parent)
        self.fields = fields
        self.editors: dict[str, FieldEditor] = {}
        self.advanced: set[str] = set()
        self.more_button: Optional[QToolButton] = None
        self.more_panel: Optional[QWidget] = None
        self.sections: dict[str, _Section] = {}
        self.search: Optional[QLineEdit] = None
        self.search_info: Optional[QLabel] = None
        self._rows: dict[str, tuple[QFormLayout, QLabel]] = {}
        self._fold_saved: Optional[bool] = None
        self._hits: Optional[set[str]] = None  # rows matching the search, None when not searching
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        opts = [f for f in fields if f.source not in ("input()", "constant")]
        if len(fields) > self.SEARCH_OVER or use_sections(opts, self.COLLAPSE_OVER):
            self.search = QLineEdit()
            self.search.setPlaceholderText(f"🔍 Find an option ({len(fields)})… try a word like proxy, output, thread")
            self.search.setClearButtonEnabled(True)
            self.search.textChanged.connect(self.filter)
            outer.addWidget(self.search)
            self.search_info = QLabel()
            self.search_info.setStyleSheet("color: gray;")
            self.search_info.setVisible(False)
            outer.addWidget(self.search_info)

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
            if key == "options" and use_sections(buckets[key], self.COLLAPSE_OVER):
                self._build_sections(v, buckets[key])
            else:
                self._build_flat(v, buckets[key], fold=key == "options")
            outer.addWidget(box)

        for ed in self.editors.values():
            ed.changed.connect(self._refresh_counts)
        self._active: set[str] = {""}
        if any(f.selector for f in fields):   # options of a subcommand show only while it's picked
            for f in fields:
                if f.selector and f.name in self.editors:
                    self.editors[f.name].changed.connect(self._apply_commands)
            self._apply_commands()
        self._refresh_counts()

        if not fields:
            empty = QLabel("This script doesn't take any inputs. Just press Run.")
            empty.setStyleSheet("color: gray; padding: 12px;")
            outer.addWidget(empty)
        outer.addStretch()

    # ---------------------------------------------------------------- building
    def _build_flat(self, v: QVBoxLayout, fields: list[InputField], fold: bool) -> None:
        main, extra = split_main(fields, self.COLLAPSE_OVER) if fold else (fields, [])
        form = self._make_form()
        for f in main:
            self._add_row(form, f)
        v.addLayout(form)
        if not extra:
            return
        self.advanced = {f.name for f in extra}
        btn = self._fold_button(f"More options ({len(extra)})")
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

    def _build_sections(self, v: QVBoxLayout, fields: list[InputField]) -> None:
        order: list[str] = []
        by: dict[str, list[InputField]] = {}
        for f in fields:
            t = f.section or self.MAIN
            if t not in by:
                by[t] = []
                order.append(t)
            by[t].append(f)
        if self.MAIN in by:  # loose options (-v, --version...) and anything required go first
            order.remove(self.MAIN)
            order.insert(0, self.MAIN)
        # open blocks with a must-fill field; otherwise the first real group (sqlmap: Target),
        # not the loose -v/--version flags
        must = {t for t in order if any(f.required for f in by[t])}
        if not must:
            must = {next((t for t in order if t != self.MAIN), order[0])}
        for title in order:
            btn = self._fold_button(title)
            panel = QWidget()
            pf = self._make_form()
            pf.setContentsMargins(18, 0, 0, 6)
            panel.setLayout(pf)
            for f in by[title]:
                self._add_row(pf, f)
            sec = _Section(title, [f.name for f in by[title]], btn, panel, pf)
            self.sections[title] = sec
            btn.toggled.connect(lambda on, t=title: self.set_section_open(t, on))
            v.addWidget(btn)
            v.addWidget(panel)
            panel.setVisible(False)
            if title in must:
                btn.setChecked(True)

    @staticmethod
    def _fold_button(text: str) -> QToolButton:
        btn = QToolButton()
        btn.setCheckable(True)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setArrowType(Qt.ArrowType.RightArrow)
        btn.setText(text)
        btn.setStyleSheet("QToolButton { border: none; font-weight: bold; padding: 4px 0; }")
        return btn

    @staticmethod
    def _make_form() -> QFormLayout:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        return form

    def _add_row(self, form: QFormLayout, f: InputField) -> None:
        label = f.label + (" *" if f.required and f.source not in ("input()",) else "")
        lab = QLabel(label)
        self._rows[f.name] = (form, lab)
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

    # ---------------------------------------------------------------- subcommands
    def _cmd_ok(self, name: str) -> bool:
        f = next((x for x in self.fields if x.name == name), None)
        return f is None or is_active(f, self._active)

    def _apply_commands(self) -> None:
        """Show the options of the chosen subcommand(s), hide the rest."""
        self._active = active_paths(self.fields, self.values())
        for name, (form, lab) in self._rows.items():
            form.setRowVisible(lab, self._cmd_ok(name) and (self._hits is None or name in self._hits))
        self._refresh_counts()

    # ---------------------------------------------------------------- "More options" fold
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
        self._refresh_counts()

    # ---------------------------------------------------------------- sections
    def section_of(self, name: str) -> Optional[str]:
        return next((t for t, s in self.sections.items() if name in s.names), None)

    def is_open(self, title: str) -> bool:
        return self.sections[title].button.isChecked()

    def set_section_open(self, title: str, on: bool) -> None:
        sec = self.sections[title]
        if sec.button.isChecked() != on:
            sec.button.setChecked(on)  # re-enters via toggled
            return
        sec.panel.setVisible(on)
        sec.button.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)

    def _open_for(self, names: set[str]) -> None:
        for n in names:
            t = self.section_of(n)
            if t:
                self.set_section_open(t, True)
        if names & self.advanced:
            self.set_expanded(True)

    def _refresh_counts(self) -> None:
        """Header text: how many options a block holds, and how many you've changed."""
        vals = self.values()
        custom = {n for n, ed in self.editors.items() if _is_custom(ed.f, vals.get(n))}
        for sec in self.sections.values():
            n = len(sec.names)
            k = len(custom & set(sec.names))
            count = f"{len(self._hits & set(sec.names))} of {n}" if self._hits is not None else \
                f"{n} option{'s' if n != 1 else ''}"
            sec.button.setText(f"{sec.title}  ·  {count}"
                               + (f"  ·  {k} set" if k else ""))
        if self.more_button:
            if self.expanded():
                self.more_button.setText("Fewer options")
            else:
                shown = {n for n in self.advanced if self._cmd_ok(n)}
                k = len(custom & shown)
                self.more_button.setText(f"More options ({len(shown)})" + (f" · {k} set" if k else ""))

    # ---------------------------------------------------------------- search
    def filter(self, text: str) -> int:
        """Show only rows matching every word of `text`. Returns how many match."""
        words = text.lower().split()
        hits = set()
        for f in self.fields:
            if f.name not in self._rows or not self._cmd_ok(f.name):
                continue
            hay = " ".join(str(x) for x in (f.label, f.name, f.flag or "", f.help or "", f.section or "")).lower()
            if all(w in hay for w in words):
                hits.add(f.name)
        for name, (form, lab) in self._rows.items():
            form.setRowVisible(lab, name in hits and self._cmd_ok(name))

        searching = bool(words)
        self._hits = hits if searching else None
        for sec in self.sections.values():
            if searching:
                if sec.saved_open is None:
                    sec.saved_open = sec.button.isChecked()
                found = bool(hits & set(sec.names))
                sec.button.setVisible(found)
                self.set_section_open(sec.title, found)
                if not found:
                    sec.panel.setVisible(False)
            else:
                sec.button.setVisible(True)
                if sec.saved_open is not None:
                    self.set_section_open(sec.title, sec.saved_open)
                    sec.saved_open = None
        if self.more_button:
            if searching:
                if self._fold_saved is None:
                    self._fold_saved = self.expanded()
                self.set_expanded(bool(hits & self.advanced))
                self.more_button.setVisible(bool(hits & self.advanced))
            else:
                self.more_button.setVisible(True)
                if self._fold_saved is not None:
                    self.set_expanded(self._fold_saved)
                    self._fold_saved = None
        if self.search_info:
            self.search_info.setVisible(searching)
            self.search_info.setText(f"{len(hits)} match{'es' if len(hits) != 1 else ''}"
                                     if hits else "No option matches that. Try another word.")
        self._refresh_counts()
        return len(hits)

    # ---------------------------------------------------------------- values
    def values(self) -> dict[str, Any]:
        return {name: ed.value() for name, ed in self.editors.items()}

    def set_values(self, values: dict[str, Any]) -> None:
        touched = set()
        for k, v in values.items():
            if k in self.editors:
                self.editors[k].set_value(v)
                if _is_custom(self.editors[k].f, v):
                    touched.add(k)
        if any(f.selector for f in self.fields):
            self._apply_commands()
        self._open_for(touched)
        self._refresh_counts()

    def secret_fields(self) -> set[str]:
        return {n for n, e in self.editors.items() if e.f.widget == "password"}

    def highlight(self, names: set[str]) -> None:
        for n, ed in self.editors.items():
            ed.mark_error(n in names)
        if names and self.search and self.search.text():
            self.search.clear()  # don't let a filter hide the field we're pointing at
        self._open_for(names)


def use_sections(fields: list[InputField], limit: int) -> bool:
    """Group into sections when the script itself groups its options and the list is long."""
    named = {f.section for f in fields if f.section}
    return len(fields) > limit and len(named) >= 2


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
