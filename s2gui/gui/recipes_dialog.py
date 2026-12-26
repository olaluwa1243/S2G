"""📖 Recipes: pick a ready-made chain, point each step at one of your saved apps, add it."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import chains as ch
from .. import recipes
from . import store

CHOOSE = "— choose one of your apps —"


class SlotRow(QWidget):
    """One tool step: which of your saved apps does it, and which field takes the input."""

    def __init__(self, slot: recipes.Slot, apps: list[dict], parent=None):
        super().__init__(parent)
        self.slot, self.apps = slot, apps
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        lab = QLabel(f"<b>{slot.label}</b>")
        lab.setMinimumWidth(190)
        self.app = QComboBox()
        self.app.addItem(CHOOSE)
        for a in apps:
            self.app.addItem(f"{a.get('icon', '🧩')} {a['name']}", a["name"])
        self.field = QComboBox()
        self.field.setToolTip("The field of that app that receives the input")
        self.note = QLabel("")
        self.note.setProperty("role", "muted")
        row.addWidget(lab)
        row.addWidget(self.app, 2)
        row.addWidget(QLabel("input →"))
        row.addWidget(self.field, 1)
        row.addWidget(self.note)
        guess = recipes.guess_app(slot, apps)
        if guess:
            self.app.setCurrentIndex(1 + [a["id"] for a in apps].index(guess["id"]))
        self.app.currentIndexChanged.connect(self._app_changed)
        self._app_changed()

    def app_name(self) -> str:
        return self.app.currentData() or ""

    def _app_changed(self) -> None:
        self.field.clear()
        name = self.app_name()
        if not name:
            self.note.setText("")
            return
        app = next(a for a in self.apps if a["name"] == name)
        try:
            names, outs = recipes.fields_of(app)
        except Exception as e:
            self.note.setText(f"⚠️ can't read it ({e})")
            return
        can = set(recipes.input_fields(app, self.slot.in_value))
        ins = [n for n in names if n not in outs and n in can]
        self.field.addItems(ins)
        g = recipes.guess_in_field(self.slot, names, outs)
        if g:
            self.field.setCurrentText(g)
            self.note.setText("✓ matched")
        else:
            self.note.setText("⚠️ no obvious input, so this may be the wrong tool")
            self.note.setToolTip("None of this tool's text or file fields looks like the input this step needs "
                                 f"({', '.join(self.slot.in_aliases[:4])}…). Pick a field only if you know the tool takes it, "
                                 "or get a fitting tool from the Tool shelf.")
            self.field.setCurrentIndex(-1)

    def choice(self) -> dict:
        return {"app": self.app_name(), "in": self.field.currentText()}


class RecipesDialog(QDialog):
    saved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("📖 Recipes")
        self.resize(980, 600)
        self.items = recipes.load()
        self.apps = store.apps()
        self.rows: list[SlotRow] = []
        outer = QHBoxLayout(self)
        self.list = QListWidget()
        self.list.setFixedWidth(250)
        for r in self.items:
            it = QListWidgetItem(f"{r.icon}  {r.name}")
            it.setToolTip(r.about)
            self.list.addItem(it)
        outer.addWidget(self.list)
        self.right = QVBoxLayout()
        outer.addLayout(self.right, 1)
        self.title = QLabel("")
        self.title.setProperty("role", "title")
        self.about = QLabel("")
        self.about.setWordWrap(True)
        self.about.setProperty("role", "muted")
        self.right.addWidget(self.title)
        self.right.addWidget(self.about)
        self.right.addSpacing(8)
        self.flow = QLabel("")
        self.flow.setWordWrap(True)
        self.right.addWidget(self.flow)
        self.slots_box = QVBoxLayout()
        self.right.addLayout(self.slots_box)
        self.empty = QLabel("")
        self.empty.setWordWrap(True)
        self.right.addWidget(self.empty)
        self.right.addStretch(1)
        self.problems = QLabel("")
        self.problems.setWordWrap(True)
        self.right.addWidget(self.problems)
        nm = QHBoxLayout()
        nm.addWidget(QLabel("Name it:"))
        self.name = QLineEdit()
        nm.addWidget(self.name, 1)
        self.right.addLayout(nm)
        btns = QHBoxLayout()
        self.shelf = QPushButton("🧰 Get tools from the Tool shelf")
        self.add = QPushButton("＋ Add to my chains")
        self.add.setProperty("primary", True)
        close = QPushButton("Close")
        btns.addWidget(self.shelf)
        btns.addStretch(1)
        btns.addWidget(close)
        btns.addWidget(self.add)
        self.right.addLayout(btns)
        self.list.currentRowChanged.connect(self.show_recipe)
        self.add.clicked.connect(self.add_chain)
        close.clicked.connect(self.close)
        self.shelf.clicked.connect(self._shelf)
        if self.items:
            self.list.setCurrentRow(0)

    def _shelf(self) -> None:
        p = self.parent()
        if p is not None and hasattr(p, "home"):
            self.close()
            p.home.shelf_btn.click()

    def current(self) -> Optional[recipes.Recipe]:
        i = self.list.currentRow()
        return self.items[i] if 0 <= i < len(self.items) else None

    def show_recipe(self, _i: int = 0) -> None:
        r = self.current()
        while self.slots_box.count():
            w = self.slots_box.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        self.problems.setText("")
        if not r:
            return
        self.title.setText(f"{r.icon}  {r.name}")
        self.about.setText(r.about)
        self.name.setText(r.name)
        parts = []
        for s in r.steps:
            parts.append("🔀 " + s["convert"] if "convert" in s else s.get("label") or s["role"])
        self.flow.setText("  →  ".join(parts))
        if not self.apps:
            self.empty.setText("You have no saved apps yet. Add tools from the Tool shelf, pin them as apps, then come back.")
        else:
            self.empty.setText("Pick which of your apps does each step. S2G matches the fields for you.")
        for sl in r.slots:
            row = SlotRow(sl, self.apps)
            self.rows.append(row)
            self.slots_box.addWidget(row)
        self.add.setEnabled(bool(self.apps))

    def add_chain(self) -> None:
        r = self.current()
        if not r:
            return
        choice = {row.slot.role: row.choice() for row in self.rows}
        fit = recipes.fit(r, choice, self.name.text().strip())
        if fit.problems:
            self.problems.setText("⚠️ " + "\n⚠️ ".join(fit.problems))
            return
        name = fit.chain["name"]
        same = [c for c in store.chains() if c["name"].lower() == name.lower()]
        if same:
            if QMessageBox.question(self, "Already there", f"You already have a chain called “{name}”. Replace it?") \
                    != QMessageBox.StandardButton.Yes:
                return
            for c in same:
                store.remove_chain(c["id"])
        store.add_chain(ch.from_dict(fit.chain).to_dict())
        self.problems.setText(f"✅ Added “{name}” to your chains. Find it on Home.")
        self.saved.emit()
