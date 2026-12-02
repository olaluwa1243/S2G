"""The "🛡️ Sandbox" box on the script screen: on/off, internet, extra folders."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

from .. import sandbox as sb


class SandboxPanel(QGroupBox):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__("Sandbox", parent)
        self.perms = sb.Permissions()
        self.project: Optional[Path] = None
        lay = QVBoxLayout(self)
        lay.setSpacing(4)

        self.enable = QCheckBox("Keep this script in a sandbox")
        self.enable.toggled.connect(self._on_toggle)
        lay.addWidget(self.enable)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: gray; font-size: 11px;")
        lay.addWidget(self.status)

        self.options = QWidget()
        ol = QVBoxLayout(self.options)
        ol.setContentsMargins(18, 0, 0, 0)
        ol.setSpacing(2)
        self.net = QCheckBox("Allow internet")
        self.dbus = QCheckBox("Allow Bluetooth && system services")
        self.display = QCheckBox("Allow it to open windows")
        self.reasons: dict[str, QLabel] = {}
        for key, box in (("network", self.net), ("dbus", self.dbus), ("display", self.display)):
            box.toggled.connect(self._sync)
            why = QLabel()
            why.setStyleSheet("color: gray; font-size: 11px; margin-left: 22px;")
            why.setWordWrap(True)
            self.reasons[key] = why
            ol.addWidget(box)
            ol.addWidget(why)

        row = QHBoxLayout()
        self.folders = QLabel()
        self.folders.setWordWrap(True)
        self.folders.setStyleSheet("font-size: 11px;")
        self.add_btn = QToolButton()
        self.add_btn.setText("+ Folder")
        self.add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.add_btn)
        menu.addAction("Let it read a folder…", lambda: self._add("read"))
        menu.addAction("Let it read and change a folder…", lambda: self._add("write"))
        self.add_btn.setMenu(menu)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setFlat(True)
        self.clear_btn.clicked.connect(self._clear)
        row.addWidget(self.folders, 1)
        row.addWidget(self.add_btn)
        row.addWidget(self.clear_btn)
        ol.addLayout(row)
        lay.addWidget(self.options)

    # ---------------------------------------------------------------- load / read
    def load(self, perms: sb.Permissions, suggestion: sb.Suggestion, project: Path, downloaded: bool) -> None:
        self.perms = sb.Permissions.from_dict(perms.to_dict())
        self.project = project
        ok, why = sb.availability()
        for w in (self.enable, self.net, self.dbus, self.display):
            w.blockSignals(True)
        self.enable.setEnabled(ok)
        self.enable.setChecked(ok and self.perms.enabled)
        self.net.setChecked(self.perms.network)
        self.dbus.setChecked(self.perms.dbus)
        self.display.setChecked(self.perms.display)
        for w in (self.enable, self.net, self.dbus, self.display):
            w.blockSignals(False)

        hints = {"network": suggestion.network, "dbus": suggestion.dbus, "display": suggestion.display}
        for key, box in (("network", self.net), ("dbus", self.dbus), ("display", self.display)):
            reason = hints[key]
            self.reasons[key].setText("Suggested: " + "; ".join(reason) if reason else "")
            self.reasons[key].setVisible(bool(reason))
            # the rarer switches only show when they matter
            if key != "network":
                box.setVisible(bool(reason) or box.isChecked())
        if not ok:
            tail = "" if "full access" in why else " Scripts run with your full permissions."
            self.status.setText(f"Sandbox unavailable: {why.rstrip('. ')}.{tail}")
            self.status.setStyleSheet("color: #d29922; font-size: 11px;")
        else:
            self.status.setStyleSheet("color: gray; font-size: 11px;")
            self._status_text(downloaded)
        self._sync()

    def _status_text(self, downloaded: bool = False) -> None:
        if not sb.available():
            return
        if self.enable.isChecked():
            where = sb._tilde(self.project) if self.project else "its folder"
            self.status.setText(f"It only sees {where} and a throwaway home folder. "
                                "Your files, passwords and other projects stay hidden.")
        else:
            self.status.setText("Off: the script can see and change everything you can."
                                + (" Not recommended for downloaded code." if downloaded else ""))

    def permissions(self) -> sb.Permissions:
        p = sb.Permissions.from_dict(self.perms.to_dict())
        p.enabled = self.enable.isChecked() and sb.available()
        p.network = self.net.isChecked()
        p.dbus = self.dbus.isChecked()
        p.display = self.display.isChecked()
        return p

    def allow(self, kind: str, path: str = "") -> None:
        """Called by "Allow … and run again" after a blocked run."""
        if kind == "network":
            self.net.setChecked(True)
        elif kind in ("read", "write") and path:
            lst = self.perms.write if kind == "write" else self.perms.read
            if path not in lst:
                lst.append(path)
            if kind == "write" and path in self.perms.read:
                self.perms.read.remove(path)
        self._sync()

    # ---------------------------------------------------------------- UI helpers
    def _on_toggle(self, _on: bool) -> None:
        self._status_text()
        self._sync()

    def _sync(self) -> None:
        on = self.enable.isChecked()
        self.options.setEnabled(on)
        self.options.setVisible(on)
        items = [f"📖 {sb._tilde(p)}" for p in self.perms.read] + \
                [f"✏️ {sb._tilde(p)}" for p in self.perms.write]
        self.folders.setText("Extra folders: " + ", ".join(items) if items else
                             "<span style='color:gray'>Files you pick in the form are allowed automatically.</span>")
        self.clear_btn.setVisible(bool(items))
        self.changed.emit()

    def _add(self, kind: str) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a folder", str(Path.home()))
        if path:
            self.allow(kind, path)

    def _clear(self) -> None:
        self.perms.read.clear()
        self.perms.write.clear()
        self._sync()
