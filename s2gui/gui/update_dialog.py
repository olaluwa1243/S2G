"""🔄 Check for updates: the window, and the quiet once-a-day check behind the Home banner."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
                               QPushButton, QTextBrowser, QVBoxLayout)

from .. import __version__, updates
from . import store


class Checker(QObject):
    """Runs updates.check() off the UI thread."""
    done = Signal(object)    # updates.Release
    failed = Signal(str)

    def start(self) -> None:
        def work():
            try:
                rel = updates.check()
            except updates.UpdateError as e:
                self.failed.emit(str(e))
                return
            except Exception as e:  # noqa: BLE001  never crash the app over an update check
                self.failed.emit(f"{type(e).__name__}: {e}")
                return
            store.set_setting("last_update_check", time.time())
            self.done.emit(rel)
        threading.Thread(target=work, daemon=True).start()


def auto_check_enabled() -> bool:
    return bool(store.setting("auto_update_check", True))


def auto_check_due() -> bool:
    return auto_check_enabled() and updates.due(store.setting("last_update_check"))


class UpdateDialog(QDialog):
    progressed = Signal(int, int)
    installed = Signal(object)   # Path or Exception

    def __init__(self, parent=None, release: Optional[updates.Release] = None):
        super().__init__(parent)
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(520)
        self.release: Optional[updates.Release] = None
        lay = QVBoxLayout(self)
        self.headline = QLabel()
        self.headline.setStyleSheet("font-size: 17px; font-weight: bold;")
        self.headline.setWordWrap(True)
        lay.addWidget(self.headline)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setOpenExternalLinks(True)
        lay.addWidget(self.detail)
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        self.notes.setMinimumHeight(180)
        self.notes.hide()
        lay.addWidget(self.notes, 1)

        self.how = QLabel()
        self.how.setWordWrap(True)
        self.how.hide()
        lay.addWidget(self.how)
        self.cmd_row = QHBoxLayout()
        self.cmd = QLineEdit()
        self.cmd.setReadOnly(True)
        self.copy_btn = QPushButton("📋 Copy")
        self.copy_btn.clicked.connect(self._copy)
        self.cmd_row.addWidget(self.cmd, 1)
        self.cmd_row.addWidget(self.copy_btn)
        lay.addLayout(self.cmd_row)
        self.progress = QProgressBar()
        self.progress.hide()
        lay.addWidget(self.progress)

        self.auto = QCheckBox("Check automatically once a day")
        self.auto.setChecked(auto_check_enabled())
        self.auto.toggled.connect(lambda on: store.set_setting("auto_update_check", on))
        lay.addWidget(self.auto)

        row = QHBoxLayout()
        self.again_btn = QPushButton("↻ Check again")
        self.again_btn.clicked.connect(self.check)
        self.page_btn = QPushButton("🌐 Release page")
        self.page_btn.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl(self.release.url if self.release else updates.RELEASES)))
        self.install_btn = QPushButton("⬇ Download && install")
        self.install_btn.setStyleSheet("QPushButton { font-weight: bold; background: #2d7d46; color: white;"
                                       " padding: 6px 14px; border-radius: 5px; }")
        self.install_btn.clicked.connect(self._install)
        self.restart_btn = QPushButton("↻ Restart S2G")
        self.restart_btn.clicked.connect(self._restart)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(self.again_btn)
        row.addWidget(self.page_btn)
        row.addStretch(1)
        row.addWidget(self.install_btn)
        row.addWidget(self.restart_btn)
        row.addWidget(close)
        lay.addLayout(row)

        self.progressed.connect(self._on_progress)
        self.installed.connect(self._on_installed)
        self._show_cmd(False)
        self.install_btn.hide()
        self.restart_btn.hide()
        if release is not None:
            self.show_release(release)
        else:
            self.check()

    # ------------------------------------------------------------------ states
    def check(self) -> None:
        self.headline.setText("Checking for updates…")
        self.detail.setText(f"You have S2G {__version__}.")
        self.notes.hide()
        self._show_cmd(False)
        self.install_btn.hide()
        self.again_btn.setEnabled(False)
        self.checker = Checker(self)
        self.checker.done.connect(self.show_release)
        self.checker.failed.connect(self.show_error)
        self.checker.start()

    def show_error(self, msg: str) -> None:
        self.again_btn.setEnabled(True)
        self.headline.setText("Couldn't check for updates")
        self.detail.setText(f"{msg}<br><br>You have S2G {__version__}.")

    def show_release(self, rel: updates.Release) -> None:
        self.release = rel
        self.again_btn.setEnabled(True)
        if not rel.newer:
            self.headline.setText("✅ You're up to date")
            self.detail.setText(f"S2G {__version__} is the latest version.")
            self.notes.hide()
            return
        store.set_setting("update_available", rel.version)
        self.headline.setText(f"✨ S2G {rel.version} is out")
        when = f" It came out on {rel.published}." if rel.published else ""
        self.detail.setText(f"You have {__version__}.{when}")
        if rel.notes:
            self.notes.setMarkdown("### What's new\n\n" + rel.notes)
            self.notes.show()
        kind = updates.install_kind()
        if kind == "appimage" and rel.appimage_url:
            self.install_btn.show()
            self.detail.setText(self.detail.text() + " One click: S2G downloads the new AppImage and "
                                "swaps it in. Your apps and settings stay.")
        elif kind == "appimage":
            self.detail.setText(self.detail.text() + " Download the new AppImage from the release page.")
        elif kind == "windows":
            self.install_btn.setText("⬇ Update now")
            self.install_btn.show()
            self.detail.setText(self.detail.text() + " One click: S2G downloads the installer, closes, "
                                "updates itself and opens again. Your apps and settings stay.")
        elif kind in ("pipx", "pip") and updates.upgrade_argv(kind):
            self.install_btn.setText("⬇ Update now")
            self.install_btn.show()
            self.detail.setText(self.detail.text() + " One click: S2G updates itself, then you restart it. "
                                "Your apps and settings stay.")
            how = {"pipx": "Or in a terminal:", "pip": "Or in a terminal:"}[kind]
            self.how.setText(how)
            self.cmd.setText(updates.update_command(kind))
            self._show_cmd(True)
        else:
            how = {"git": "You're running from a source checkout. Update it with:",
                   "pipx": "You installed with pipx. Update with:",
                   "pip": "Update with:"}[kind]
            self.how.setText(how)
            self.cmd.setText(updates.update_command(kind))
            self._show_cmd(True)

    def _show_cmd(self, on: bool) -> None:
        self.how.setVisible(on)
        self.cmd.setVisible(on)
        self.copy_btn.setVisible(on)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.cmd.text())
        self.copy_btn.setText("✔ Copied")

    # ------------------------------------------------------------------ AppImage install
    def _install(self) -> None:
        rel = self.release
        kind = updates.install_kind()
        if rel and kind == "windows":
            self._install_windows(rel)
            return
        if rel and kind in ("pipx", "pip"):
            self.install_btn.setEnabled(False)
            self.again_btn.setEnabled(False)
            self.progress.setMaximum(0)
            self.progress.show()
            self.headline.setText(f"Updating to S2G {rel.version}…")

            def run_pip():
                try:
                    self.installed.emit(updates.run_upgrade(kind))
                except Exception as e:  # noqa: BLE001
                    self.installed.emit(e)
            threading.Thread(target=run_pip, daemon=True).start()
            return
        target = Path(os.environ.get("APPIMAGE", ""))
        if not rel or not rel.appimage_url or not target.is_file():
            return
        self.install_btn.setEnabled(False)
        self.again_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.headline.setText(f"Downloading S2G {rel.version}…")

        def work():
            try:
                self.installed.emit(updates.replace_appimage(
                    rel.appimage_url, target, rel.appimage_size,
                    progress=lambda d, t: self.progressed.emit(d, t)))
            except Exception as e:  # noqa: BLE001
                self.installed.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _install_windows(self, rel) -> None:
        """Download the installer, hand over to a helper script, quit. Falls back to the download page."""
        if not rel.windows_url:
            QDesktopServices.openUrl(QUrl(rel.url))
            return
        self.install_btn.setEnabled(False)
        self.again_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.headline.setText(f"Downloading S2G {rel.version}…")

        def work():
            try:
                self.installed.emit(updates.download_installer(
                    rel.windows_url, progress=lambda d, t: self.progressed.emit(d, t)))
            except Exception as e:  # noqa: BLE001
                self.installed.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _windows_handoff(self, installer: Path) -> None:
        try:
            updates.launch_windows_update(installer)
        except Exception as e:  # noqa: BLE001
            self.install_btn.setEnabled(True)
            self.headline.setText("S2G couldn't start the update")
            self.detail.setText(f"{e}<br><br>Opening the download page instead, run the installer from there.")
            QDesktopServices.openUrl(QUrl(self.release.windows_url or self.release.url))
            return
        store.set_setting("update_available", None)
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()

    def _on_progress(self, done: int, total: int) -> None:
        if total:
            self.progress.setMaximum(total)
            self.progress.setValue(done)
            self.progress.setFormat(f"{done / 1e6:.0f} of {total / 1e6:.0f} MB")
        else:
            self.progress.setMaximum(0)

    def _on_installed(self, result) -> None:
        self.progress.hide()
        self.again_btn.setEnabled(True)
        if isinstance(result, Exception):
            self.install_btn.setEnabled(True)
            self.headline.setText("The update didn't install")
            self.detail.setText(str(result).replace("\n", "<br>"))
            if updates.install_kind() == "windows" and self.release:
                self.detail.setText(self.detail.text() + "<br><br>You can also download the installer "
                                    "from the release page and run it.")
            return
        if updates.install_kind() == "windows" and isinstance(result, Path):
            self.headline.setText("Installing… S2G will close and reopen")
            self._windows_handoff(result)
            return
        self.install_btn.hide()
        self.restart_btn.show()
        store.set_setting("update_available", None)
        self.headline.setText(f"✅ S2G {self.release.version} is installed")
        self.detail.setText("Restart S2G to start using it.")

    def _restart(self) -> None:
        appimage = os.environ.get("APPIMAGE")
        if appimage:
            subprocess.Popen([appimage, "gui"], start_new_session=True)
        else:
            subprocess.Popen([sys.executable, "-m", "s2gui", "gui"], start_new_session=True)
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()
