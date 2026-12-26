"""S2G main window: Home → Script (report + form) → Run."""
from __future__ import annotations

import html
import time
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..analyzer import Report, analyze
from ..analyzer.deps import IMPORT_TO_PIP
from ..intake import origin_of
from ..runner import MissingValueError, build_plan
from . import store
from .form import FormView
from .run_view import RunView
from .sandbox_panel import SandboxPanel
from .apps import AppsGrid, PinDialog, guess_icon, suggest_name
from .chains import ChainsGrid
from .. import osinfo
from .. import sandbox as sb
from ..runner import results as rs
from ..runner.output import strip_ansi
from .workers import EnvWorker, FetchWorker, RunBridge, ToolInstallWorker

RISK = {"low": ("🟢 Low risk", "#1f6f3f"), "medium": ("🟡 Medium risk", "#7a5a12"),
        "high": ("🔴 High risk", "#8b2c2c"), "critical": ("⛔ Critical risk", "#5c0f0f")}
SEV_ICON = {"low": "🟢", "medium": "🟡", "high": "🔴", "critical": "⛔",
            "error": "❌", "warning": "⚠️", "info": "ℹ️"}


# ====================================================================== home
class HomePage(QWidget):
    def __init__(self, open_cb, fetch_cb=None, parent=None, scan_cb=None):
        super().__init__(parent)
        self.open_cb = open_cb
        self.fetch_cb = fetch_cb
        self.scan_cb = scan_cb
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 30, 40, 30)

        self.top_space = QWidget()   # pushes everything to the middle while Home is still empty
        lay.addWidget(self.top_space, 1)
        title = QLabel("What do you want to run?")
        title.setProperty("role", "title")
        sub = QLabel("Open any command line tool or script and get a form for it. No terminal needed.")
        sub.setProperty("role", "muted")
        for w_ in (title, sub):
            w_.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(8)
        self.update_banner = QPushButton()
        self.update_banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_banner.setStyleSheet("QPushButton { background: #1f6f3f; color: white; border-radius: 6px;"
                                         " padding: 6px 14px; font-weight: bold; }")
        self.update_banner.clicked.connect(self._open_updates)
        self.update_banner.hide()
        lay.addWidget(self.update_banner, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(20)

        self.open_btn = QPushButton("📂  Open a tool…")
        self.open_btn.setMinimumHeight(52)
        self.open_btn.setProperty("primary", True)
        self.open_btn.clicked.connect(self._pick)
        lay.addWidget(self.open_btn)

        drop_row = QHBoxLayout()
        drop = QLabel("…or drag a script, program or folder anywhere onto this window, or")
        drop.setProperty("role", "muted")
        self.scan_btn = QPushButton("📁 Scan a folder for tools…")
        self.scan_btn.setFlat(True)
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_btn.clicked.connect(self._pick_folder)
        drop_row.addStretch(1)
        drop_row.addWidget(drop)
        drop_row.addWidget(self.scan_btn)
        self.workshop_btn = QPushButton("🛠️ Workshop")
        self.workshop_btn.setFlat(True)
        self.workshop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.workshop_btn.setToolTip("Write your own script and watch its form appear as you type")
        drop_row.addWidget(self.workshop_btn)
        self.shelf_btn = QPushButton("🧰 Tool shelf")
        self.shelf_btn.setFlat(True)
        self.shelf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shelf_btn.setToolTip("Well-known open source tools you can add in one click")
        drop_row.addWidget(self.shelf_btn)
        drop_row.addStretch(1)
        lay.addLayout(drop_row)

        link_row = QHBoxLayout()
        self.link = QLineEdit()
        self.link.setPlaceholderText("…or paste a GitHub link: a repo, a script, or a gist")
        self.link.setMinimumHeight(38)
        self.link.setClearButtonEnabled(True)
        self.link.returnPressed.connect(self._fetch)
        self.get_btn = QPushButton("⬇  Get it")
        self.get_btn.setMinimumHeight(38)
        self.get_btn.clicked.connect(self._fetch)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setMinimumHeight(38)
        self.cancel_btn.hide()
        link_row.addWidget(self.link, 1)
        link_row.addWidget(self.get_btn)
        link_row.addWidget(self.cancel_btn)
        lay.addLayout(link_row)
        self.fetch_status = QLabel("Downloads are checked before anything runs.")
        self.fetch_status.setProperty("role", "muted")
        self.fetch_status.setWordWrap(True)
        self.fetch_status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.fetch_status)
        lay.addSpacing(10)

        self.apps_label = QLabel("Your apps")
        self.apps_label.setProperty("role", "h2")
        lay.addWidget(self.apps_label)
        self.apps = AppsGrid()
        lay.addWidget(self.apps)
        lay.addSpacing(6)

        self.chains_row = QWidget()
        crow = QHBoxLayout(self.chains_row)
        crow.setContentsMargins(0, 0, 0, 0)
        self.chains_label = QLabel("Your chains")
        self.chains_label.setProperty("role", "h2")
        self.chain_new_btn = QPushButton("＋ New chain")
        self.chain_new_btn.setFlat(True)
        self.chain_new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chain_new_btn.setToolTip("Link your saved apps: one runs, its file goes to the next. AI can draft it for you.")
        self.chain_n8n_btn = QPushButton("⚡ Automate with n8n")
        self.chain_n8n_btn.setFlat(True)
        self.chain_n8n_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chain_n8n_btn.setToolTip("Set up free n8n and let it run your chains on a schedule")
        self.chain_n8n_btn.clicked.connect(lambda: self._n8n())
        crow.addWidget(self.chains_label)
        crow.addWidget(self.chain_new_btn)
        crow.addWidget(self.chain_n8n_btn)
        self.chain_hint = QLabel("Run your saved apps one after another, passing results along. "
                                 "Describe it in plain English and AI drafts it.")
        self.chain_hint.setProperty("role", "muted")
        crow.addWidget(self.chain_hint)
        crow.addStretch(1)
        lay.addWidget(self.chains_row)
        self.chains = ChainsGrid()
        lay.addWidget(self.chains)
        lay.addSpacing(6)
        self.chain_new_btn.clicked.connect(lambda: self.new_chain())
        self.chains.open_chain.connect(self.open_chain)
        self.chains.edit_chain.connect(lambda i: self.new_chain(i))
        self.chains.changed.connect(self.refresh)

        self.recent_label = QLabel("Recent scripts")
        self.recent_label.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.recent_label)
        self.recent = QListWidget()
        self.recent.setStyleSheet("QListWidget::item { padding: 6px 4px; }")
        self.recent.itemActivated.connect(lambda it: self.open_cb(it.data(Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.recent, 1)
        self.bottom_space = QWidget()
        lay.addWidget(self.bottom_space, 1)
        ok, why = sb.availability()
        frow = QHBoxLayout()
        self.foot = foot = QLabel(f"v{__version__}  ·  " + ("sandbox ready (bubblewrap)" if ok else f"no sandbox: {why}"))
        foot.setStyleSheet("color: #888; font-size: 11px;")
        self.ai_btn = QPushButton()
        self.ai_btn.setFlat(True)
        self.ai_btn.setStyleSheet("color: #888; font-size: 11px;")
        self.ai_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ai_btn.clicked.connect(self._ai_settings)
        self.theme_btn = QPushButton()
        self.about_btn = QPushButton("ℹ️ About")
        self.update_btn = QPushButton("🔄 Update")
        self.update_btn.setToolTip("Check for a new version of S2G")
        self.update_btn.clicked.connect(self._open_updates)
        self.feedback_btn = QPushButton("💬 Feedback")
        self.n8n_btn = QPushButton("⚡ n8n")
        self.n8n_btn.setToolTip("Set up free n8n automation and let it run your chains")
        self.n8n_btn.clicked.connect(self._n8n)
        try:
            from .. import trigger
            trigger.autostart()
        except Exception:
            pass
        for b in (self.theme_btn, self.about_btn, self.feedback_btn, self.update_btn, self.n8n_btn):
            b.setFlat(True)
            b.setStyleSheet("color: #888; font-size: 11px;")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.setToolTip("Switch between following your system, light and dark")
        self.theme_btn.clicked.connect(self._cycle_theme)
        self.about_btn.clicked.connect(self._about)
        self.feedback_btn.setToolTip("Report a bug, suggest an idea, or say thanks")
        self.feedback_btn.clicked.connect(self._feedback)
        self._theme_label()
        frow.addWidget(foot)
        frow.addStretch(1)
        frow.addWidget(self.ai_btn)
        frow.addWidget(self.n8n_btn)
        frow.addWidget(self.update_btn)
        frow.addWidget(self.theme_btn)
        frow.addWidget(self.feedback_btn)
        frow.addWidget(self.about_btn)
        lay.addLayout(frow)
        self._ai_label()

    def _theme_label(self) -> None:
        from . import theme
        from . import icons
        mode = theme.current()
        self.theme_btn.setText(theme.LABELS[mode])
        icons.set_icon(self.theme_btn, theme.THEME_ICON[mode], "muted", 14)

    def _cycle_theme(self) -> None:
        from PySide6.QtWidgets import QApplication
        from . import theme
        theme.cycle(QApplication.instance())
        self._theme_label()

    def show_update(self, version: str | None) -> None:
        """The green "new version" pill under the title. None hides it."""
        from .. import updates
        if version and updates.is_newer(version):
            self.update_banner.setText(f"✨ S2G {version} is out · see what's new")
            self.update_banner.show()
            self.update_btn.setText(f"🔄 Update to {version}")
            self.update_btn.setStyleSheet("color: #3fb950; font-size: 11px; font-weight: bold;")
        else:
            self.update_banner.hide()
            self.update_btn.setText("🔄 Update")
            self.update_btn.setStyleSheet("color: #888; font-size: 11px;")

    def _open_updates(self) -> None:
        from .update_dialog import UpdateDialog
        UpdateDialog(self, release=getattr(self, "latest_release", None)).exec()
        self.show_update(store.setting("update_available"))

    def check_updates_quietly(self) -> None:
        """Once a day, in the background. Silent unless there's something new."""
        from .update_dialog import Checker, auto_check_due, auto_check_enabled
        if auto_check_enabled():
            self.show_update(store.setting("update_available"))  # remembered from the last check
        if not auto_check_due():
            return
        self._checker = Checker(self)
        self._checker.done.connect(self._update_found)   # a method, so it runs on the UI thread
        self._checker.start()

    def _update_found(self, rel) -> None:
        self.latest_release = rel
        store.set_setting("update_available", rel.version if rel.newer else None)
        self.show_update(rel.version if rel.newer else None)

    def _feedback(self) -> None:
        from .feedback_dialog import FeedbackDialog
        FeedbackDialog(self).exec()

    def _n8n(self) -> None:
        from .n8n_dialog import N8nDialog
        N8nDialog(self).exec()

    def _about(self) -> None:
        from .dialogs import AboutDialog
        AboutDialog(self).exec()

    def _ai_label(self) -> None:
        from .. import ai
        cfg = ai.load()
        self.ai_btn.setText(f"🤖 AI: {cfg.describe()}" if cfg.provider else "🤖 Set up AI crash explanations")

    def _ai_settings(self) -> None:
        from .ai_settings import AISettings
        AISettings(self).exec()
        self._ai_label()

    def new_chain(self, edit_id: str | None = None) -> None:
        from .chains import BuilderDialog
        d = BuilderDialog(self, edit_id)
        d.saved.connect(self.refresh)
        d.exec()

    def open_recipes(self) -> None:
        from .recipes_dialog import RecipesDialog
        d = RecipesDialog(self.window())
        d.saved.connect(self.refresh)
        d.exec()

    def open_chain(self, chain_id: str) -> None:
        from .chains import RunChainDialog
        d = RunChainDialog(chain_id, self)
        d.changed.connect(self.refresh)
        d.exec()

    def refresh(self) -> None:
        self.apps.refresh()
        self.apps_label.setVisible(bool(store.apps()))
        has_chains = bool(store.chains())
        self.chains.refresh()
        self.chains_row.setVisible(bool(store.apps()) or has_chains)
        self.chain_hint.setVisible(not has_chains)
        self.recent.clear()
        items = store.recent()
        self.recent_label.setVisible(bool(items))
        self.recent.setVisible(bool(items))
        empty = not items and not store.apps() and not has_chains
        self.top_space.setVisible(empty)
        self.bottom_space.setVisible(empty)
        for p in items:
            origin = origin_of(Path(p)) if Path(p).exists() else None
            where = f"from {origin.get('title', origin.get('url'))}" if origin else str(Path(p).parent)
            it = QListWidgetItem(f"{Path(p).name}   ·   {where}")
            it.setData(Qt.ItemDataRole.UserRole, p)
            self.recent.addItem(it)

    def _fetch(self) -> None:
        text = self.link.text().strip()
        if text and self.fetch_cb and self.get_btn.isEnabled():
            self.fetch_cb(text)

    def set_fetching(self, on: bool, status: str = "", error: bool = False) -> None:
        self.get_btn.setEnabled(not on)
        self.link.setReadOnly(on)
        self.cancel_btn.setVisible(on)
        self.open_btn.setEnabled(not on)
        if status:
            self.fetch_status.setText(status)
        self.fetch_status.setStyleSheet(
            f"color: {'#f85149' if error else 'gray'}; font-size: 12px; padding: 4px;")

    def _pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Scan which folder?", str(Path.home()))
        if d and self.scan_cb:
            self.scan_cb(d)

    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open a tool", str(Path.home()),
                                              "Tools (*.py *.pyw *.js *.jar *.php);;All files (*)")
        if path:
            self.open_cb(path)


class EntryPicker(QDialog):
    """"Which script do you want to run?" for repos with more than one candidate."""

    def __init__(self, fetched, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Pick the script to run")
        self.resize(640, 420)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{html.escape(fetched.source.title)}</b> has {len(fetched.entries)} Python "
                      "scripts that look runnable. Best guess is selected.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.list = QListWidget()
        for e in fetched.entries:
            why = f"   ·  {', '.join(e.reasons)}" if e.reasons else ""
            it = QListWidgetItem(f"{e.rel(fetched.folder)}{why}")
            it.setData(Qt.ItemDataRole.UserRole, str(e.path))
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        lay.addWidget(self.list, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def chosen(self) -> Optional[str]:
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None


# ====================================================================== script
def report_html(r: Report) -> str:
    e = html.escape
    out = []
    label, color = RISK[r.risk_level]
    ready = "✅ Ready to run" if r.can_run else "❌ Can't run as-is"
    out.append(f"<div style='background:{color};color:white;padding:8px;border-radius:6px'>"
               f"<b>{ready}</b> &nbsp;·&nbsp; <b>{label}</b></div>")

    kind = {"argparse": "command-line options", "optparse": "command-line options (optparse)", "click": "command-line options (click)",
            "typer": "command-line options (typer)", "sys.argv": "command-line values",
            "input": "questions it asks while running", "constants": "settings at the top of the file",
            "gui": "its own window (S2G will just launch it)", "none": "no inputs"}.get(r.interface, r.interface)
    if r.options_from:
        kind += f" (read from {r.options_from}, this file just starts it)"
    out.append(f"<p><b>How it takes input:</b> {e(kind)}<br>"
               f"<b>Needs Python:</b> {e(r.min_python)} or newer</p>")

    if r.interactive:
        out.append("<p><b>⌨️ Interactive:</b> " + e("; ".join(r.interactive)) +
                   ". <i>It runs in S2G's built-in terminal so you can type into it.</i></p>")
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
        self.pin_btn = QPushButton("📌 Pin as app")
        self.pin_btn.setToolTip("Save this script with its current settings as an app on Home")
        top.addWidget(self.pin_btn)
        self.help_btn = QPushButton("📖 Help && manual")
        self.help_btn.setToolTip("Its --help output and its man page (or a manual S2G writes from the code)")
        top.addWidget(self.help_btn)
        self.reload_btn = QPushButton("↻ Re-check")
        self.reload_btn.setToolTip("Analyze the file again (if you edited it)")
        top.addWidget(self.reload_btn)
        self.edit_btn = QPushButton("🛠️ Edit in Workshop")
        self.edit_btn.setToolTip("Open this script in the Workshop and see the form change as you edit")
        top.addWidget(self.edit_btn)
        lay.addLayout(top)
        self.origin = QLabel()
        self.origin.setWordWrap(True)
        self.origin.setOpenExternalLinks(True)
        self.origin.setStyleSheet("background: #1d3b57; color: white; padding: 6px 10px; border-radius: 6px;")
        self.origin.hide()
        lay.addWidget(self.origin)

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

        self.sandbox = SandboxPanel()
        rl.addWidget(self.sandbox)
        self.trust = QCheckBox()
        self.trust.toggled.connect(self._update_run_enabled)
        rl.addWidget(self.trust)
        self.run_btn = QPushButton("▶  Run")
        self.run_btn.setMinimumHeight(48)
        self.run_btn.setStyleSheet("QPushButton { font-size: 16px; font-weight: bold; background: #2d7d46;"
                                   " color: white; border-radius: 6px; }"
                                   "QPushButton:disabled { background: #666; color: #ccc; }")
        self.pty_box = QCheckBox("Built-in terminal (type into it: arrow keys, Tab, menus)")
        self.pty_box.setToolTip("Runs the script in a real terminal inside S2G instead of the plain output view. "
                                "Turned on automatically for tools that need it.")
        self.pty_box.setVisible(not osinfo.IS_WINDOWS)   # needs a Unix pseudo-terminal
        rl.addWidget(self.pty_box)
        rl.addWidget(self.run_btn)
        self.term_btn = QPushButton("⌨  Run in terminal")
        self.term_btn.setToolTip("Opens it in a separate window of your own terminal app (qterminal, gnome-terminal...).")
        self.term_btn.setText("⧉  Open in my terminal app")
        self.term_btn.setStyleSheet("QPushButton { padding: 6px; }")
        rl.addWidget(self.term_btn)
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
        self.pty_box.setChecked(bool(r.interactive) and not osinfo.IS_WINDOWS)
        self.scroll.setWidget(self.form)

        origin = origin_of(p)
        saved_perms = store.permissions(r.script)
        perms = sb.Permissions.from_dict(saved_perms) if saved_perms else \
            sb.default_permissions(r, downloaded=bool(origin))
        self.sandbox.load(perms, sb.suggest(r), sb.project_folder(p), downloaded=bool(origin))
        if origin:
            url = html.escape(origin.get("url", ""))
            self.origin.setText(f"⬇️ Downloaded from <a style='color:#9cd0ff' href='{url}'>{url}</a>"
                                f" on {html.escape(origin.get('fetched_at', '?'))}. "
                                "Code from the internet: read the report on the left before running."
                                + "".join(f"<br>⚠️ {html.escape(n)}" for n in origin.get("notes", [])))
            self.path.setText("  " + html.escape(origin.get("title", "")))
        self.origin.setVisible(bool(origin))
        # internet code with anything risky needs an explicit "I trust this"
        risky = r.risk_level in ("high", "critical") or (bool(origin) and r.risk_level == "medium")
        self.trust.setVisible(risky)
        self.trust.setChecked(False)
        self.trust.setText("I understand the risks above and I trust where this script came from"
                           if risky else "")
        self.blocked.setText("" if r.can_run else
                             "This script has problems that stop it from running (see ❌ on the left).")
        self._update_run_enabled()

    def _update_run_enabled(self) -> None:
        r = self.report
        ok = bool(r and r.can_run and (not self.trust.isVisibleTo(self) or self.trust.isChecked()))
        self.run_btn.setEnabled(ok)
        self.term_btn.setEnabled(ok)


# ====================================================================== window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("S2G: Script to GUI")
        self.resize(1180, 780)
        self.setAcceptDrops(True)

        self.stack = QStackedWidget()
        self.home = HomePage(self.open_script, self.fetch_link, scan_cb=self.scan_folder)
        self.home.cancel_btn.clicked.connect(self.cancel_fetch)
        self.fetcher: Optional[FetchWorker] = None
        self.script = ScriptPage()
        self.runner = RunView()
        from .workshop import WorkshopPage
        self.workshop = WorkshopPage()
        for w in (self.home, self.script, self.runner, self.workshop):
            self.stack.addWidget(w)
        self._build_shell()
        self.home.workshop_btn.clicked.connect(lambda: self.open_workshop())
        self.home.shelf_btn.clicked.connect(self.open_shelf)
        self.script.edit_btn.clicked.connect(self._edit_current)
        self.workshop.home_btn.clicked.connect(self._leave_workshop)
        self.workshop.try_it.connect(self.open_script)

        self.script.home_btn.clicked.connect(self.go_home)
        self.script.reload_btn.clicked.connect(lambda: self.open_script(self.script.report.script))
        self.script.pin_btn.clicked.connect(self.pin_current)
        self.script.help_btn.clicked.connect(self.show_help)
        self.home.apps.open_app.connect(self.open_app)
        self.home.apps.run_app.connect(lambda i: self.open_app(i, run=True))
        self.current_app: Optional[str] = None
        self.script.run_btn.clicked.connect(self.start_run)
        self.script.term_btn.clicked.connect(lambda: self.start_run(terminal=True))
        self.runner.back_clicked.connect(lambda: self.stack.setCurrentWidget(self.script))
        self.runner.again_clicked.connect(self.start_run)
        self.runner.stop_clicked.connect(self.stop_run)
        self.runner.send_text.connect(lambda t, m: self.bridge and self.bridge.send(t, mask=m))
        self.runner.end_input.connect(lambda: self.bridge and self.bridge.end_input())
        self.runner.install_clicked.connect(self.install_and_rerun)
        self.runner.tool_install_clicked.connect(self.install_tool)
        self.runner.allow_clicked.connect(self.allow_and_rerun)
        self.runner.explain_clicked.connect(self.explain_crash)
        self.last_result = None

        self.env_worker: Optional[EnvWorker] = None
        self.bridge: Optional[RunBridge] = None
        self.plan = None
        self.go_home()

    # ---------------------------------------------------------------- shell
    def _build_shell(self) -> None:
        """Sidebar on the left, pages on the right. The footer buttons live in the sidebar now."""
        from PySide6.QtGui import QIcon, QKeySequence, QShortcut
        from PySide6.QtWidgets import QFrame
        from . import ICON
        h = self.home
        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("sidebar")
        bar.setFixedWidth(224)
        col = QVBoxLayout(bar)
        col.setContentsMargins(12, 16, 12, 12)
        col.setSpacing(2)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QIcon(str(ICON)).pixmap(30, 30))
        name = QLabel("S2G")
        name.setStyleSheet("font-size: 20px; font-weight: 700;")
        brand.addWidget(logo)
        brand.addSpacing(6)
        brand.addWidget(name)
        brand.addStretch(1)
        col.addLayout(brand)
        col.addSpacing(14)

        def nav(text: str, tip: str, fn, key: str = "") -> QPushButton:
            b = QPushButton(text)
            b.setToolTip(tip + (f"  ({key})" if key else ""))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False: fn())
            col.addWidget(b)
            if key:
                QShortcut(QKeySequence(key), self, activated=fn)
            return b

        self.nav_home = nav("🏠  Home", "Your apps and chains", self.go_home, "Ctrl+H")
        self.nav_open = nav("📂  Open a tool", "Pick a script or program", h.open_btn.click, "Ctrl+O")
        self.nav_chain = nav("🔗  New chain", "Link saved apps together", lambda: h.new_chain(), "Ctrl+N")
        self.nav_recipes = nav("📖  Recipes", "Ready-made chains for your tools", h.open_recipes)
        self.nav_auto = nav("⚡  Automation", "Set up n8n and let it run your chains", h._n8n)
        self.nav_work = nav("🛠  Workshop", "Write a script and watch its form appear", h.workshop_btn.click)
        self.nav_shelf = nav("🧰  Tool shelf", "Well-known open source tools, one click", h.shelf_btn.click)
        self.nav_scan = nav("📁  Scan a folder", "Find tools in a folder", h.scan_btn.click)
        for b in (h.scan_btn, h.workshop_btn, h.shelf_btn):
            b.hide()                         # still there for code and tests; the sidebar owns them now
        col.addStretch(1)
        for b in (h.ai_btn, h.update_btn, h.theme_btn, h.feedback_btn, h.about_btn):
            b.setParent(bar)
            b.setStyleSheet("")
            b.setFlat(False)
            b.setProperty("quiet", True)
            col.addWidget(b)
        h.n8n_btn.hide()
        h.foot.setParent(bar)
        h.foot.setProperty("role", "muted")
        h.foot.setStyleSheet("font-size: 11px; padding: 6px 12px;")
        h.foot.setWordWrap(True)
        col.addWidget(h.foot)
        row.addWidget(bar)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.setMinimumSize(860, 600)
        self.stack.currentChanged.connect(self._sync_nav)

    def _sync_nav(self, *_a) -> None:
        on = self.stack.currentWidget() is self.home
        self.nav_home.setProperty("active", on)
        st = self.nav_home.style()
        st.unpolish(self.nav_home)
        st.polish(self.nav_home)

    # ---------------------------------------------------------------- navigation
    def go_home(self) -> None:
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)

    def open_shelf(self):
        from .shelf_dialog import ShelfDialog
        d = ShelfDialog(self)
        d.add_tool.connect(self.fetch_link)
        self.shelf_dialog = d
        d.open()
        return d

    def open_workshop(self, path: Optional[str] = None) -> None:
        if path:
            self.workshop.open_file(path)
        elif not self.workshop.editor.toPlainText().strip():
            self.workshop.new_from_template(self.workshop.template_box.currentText())
        self.stack.setCurrentWidget(self.workshop)

    def _edit_current(self) -> None:
        if self.script.report is not None:
            self.open_workshop(str(self.script.report.script))

    def _leave_workshop(self) -> None:
        if self.workshop.leave():
            self.go_home()

    def scan_folder(self, folder: str) -> "ScanDialog":
        from .scan_dialog import ScanDialog
        d = ScanDialog(folder, self)
        d.open_script.connect(self.open_script)
        d.pinned.connect(lambda n: (self.home.refresh(),
                                    self.statusBar().showMessage(f"📌 Pinned {n} app(s) to Home", 4000)))
        self.scan_dialog = d
        d.open()
        return d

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
        mine = store.apps_for(path)
        if not any(a["id"] == self.current_app for a in mine):
            self.current_app = mine[0]["id"] if len(mine) == 1 else None
        self._update_pin()
        self.script.edit_btn.setVisible(report.runtime == "python")
        self.stack.setCurrentWidget(self.script)

    # ---------------------------------------------------------------- saved apps
    def _update_pin(self) -> None:
        a = store.app(self.current_app) if self.current_app else None
        self.script.pin_btn.setText(f"📌 {a['icon']} {a['name']}" if a else "📌 Pin as app")
        self.script.pin_btn.setToolTip("This is a saved app. Click to pin another copy with different settings."
                                       if a else "Save this script with its current settings as an app on Home")

    def pin_current(self) -> None:
        r = self.script.report
        if not r:
            return
        origin = origin_of(Path(r.script))
        name = suggest_name(r.script, origin)
        if store.apps_for(r.script):
            name += f" ({len(store.apps_for(r.script)) + 1})"
        d = PinDialog(name, guess_icon(r, name), self)
        if not d.exec():
            return
        values = self.script.form.values() if self.script.form else {}
        secret = self.script.form.secret_fields() if self.script.form else set()
        a = store.add_app(r.script, d.name.text(), d.icon, values, self.script.sandbox.permissions().to_dict(),
                          trusted=self.script.trust.isVisibleTo(self.script) and self.script.trust.isChecked(),
                          secret_fields=secret)
        self.current_app = a["id"]
        self._update_pin()
        self.statusBar().showMessage(f"📌 Pinned \"{a['name']}\" to Home", 4000)

    def open_app(self, app_id: str, run: bool = False) -> None:
        a = store.app(app_id)
        if not a:
            return
        if not Path(a["script"]).is_file():
            QMessageBox.warning(self, "Script missing",
                                f"\"{a['name']}\" points to a script that isn't there anymore:\n{a['script']}\n\n"
                                "Right-click the app on Home to unpin it.")
            return
        # the app's settings become this script's current settings, then open as usual
        st_vals = {**store.saved_values(a["script"]), **(a.get("values") or {})}
        store.save_values(a["script"], st_vals, set())
        if a.get("perms"):
            store.save_permissions(a["script"], a["perms"])
        self.current_app = app_id
        self.open_script(a["script"])
        if a.get("trusted") and self.script.trust.isVisibleTo(self.script):
            self.script.trust.setChecked(True)
        if run:
            if self.script.run_btn.isEnabled():
                self.start_run()
            else:
                self.statusBar().showMessage("Can't run it straight away: check the form first.", 5000)

    # ---------------------------------------------------------------- GitHub intake
    def fetch_link(self, link: str) -> None:
        if self.fetcher and self.fetcher.isRunning():
            return
        self.home.set_fetching(True, "Connecting…")
        self.fetcher = FetchWorker(link, parent=self)
        self.fetcher.log.connect(lambda line: self.home.fetch_status.setText(line.strip()))
        self.fetcher.done.connect(self._fetched)
        self.fetcher.error.connect(self._fetch_failed)
        self.fetcher.start()

    def cancel_fetch(self) -> None:
        if self.fetcher and self.fetcher.isRunning():
            self.fetcher.cancel.set()
            self.home.fetch_status.setText("Cancelling…")

    def _fetch_failed(self, msg: str) -> None:
        if msg:
            self.home.set_fetching(False, "❌ " + msg, error=True)
        else:
            self.home.set_fetching(False, "Cancelled.")

    def _fetched(self, got) -> None:
        self.home.set_fetching(False, f"✅ Got {got.source.title}. Saved in {got.folder}")
        self.home.link.clear()
        from ..scan import looks_like_collection
        if not got.obvious and looks_like_collection(got.folder):
            # a shelf of separate scripts: show them all, instead of asking for one file
            self.home.fetch_status.setText(f"✅ Got {got.source.title}: it's a collection, showing every tool in it…")
            self.scan_folder(str(got.folder))
            return
        path = got.best.path if got.obvious else self.pick_entry(got)
        if path:
            self.open_script(str(path))

    def pick_entry(self, got) -> Optional[str]:
        """Separate method so tests can answer it."""
        dlg = EntryPicker(got, self)
        return dlg.chosen() if dlg.exec() == QDialog.DialogCode.Accepted else None

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for url in ev.mimeData().urls():
            if url.isLocalFile():
                f = url.toLocalFile()
                if Path(f).is_dir():
                    self.scan_folder(f)  # a dropped folder: find the tools in it
                else:
                    self.open_script(f)
                break
            if url.scheme() in ("http", "https"):  # a link dragged from the browser
                self.stack.setCurrentWidget(self.home)
                self.home.link.setText(url.toString())
                self.fetch_link(url.toString())
                break

    # ---------------------------------------------------------------- help
    def show_help(self) -> None:
        """📖 window: the man page shows right away; --help needs the script's environment first."""
        from .help_dialog import HelpDialog
        from ..runner import manual
        r = self.script.report
        if not r:
            return
        old = getattr(self, "help_dialog", None)
        if old is not None and old.report is r and old.isVisible():
            old.raise_()
            old.activateWindow()
            return
        dlg = self.help_dialog = HelpDialog(r, self)
        dlg.show()
        if not dlg.has_help:
            return
        if not r.can_run:
            dlg.set_help("This script has problems that stop it from running (see ❌ on the report), "
                         "so its --help can't be shown. The Manual tab still works.", ok=False)
            return
        if self.script.trust.isVisibleTo(self.script) and not self.script.trust.isChecked():
            dlg.set_help("Getting --help means running the script. Tick \"I trust where this script came from\" "
                         "on the script screen first (read the risks), then open Help again.\n\n"
                         "The Manual tab works without running anything.", ok=False)
            return
        perms = self.script.sandbox.permissions()
        project = sb.project_folder(Path(r.script))
        worker = EnvWorker(r, extra=store.extra_packages(r.script), parent=dlg)
        worker.log.connect(dlg.log)
        worker.blocked.connect(lambda m: dlg.set_help("⛔ " + m, ok=False))
        worker.error.connect(lambda m: dlg.set_help("Couldn't prepare the script: " + m, ok=False))

        def ready(env) -> None:
            if not env.ok:
                dlg.set_help("Couldn't set up this script: " + env.error, ok=False)
                return
            try:
                plan = manual.help_plan(r)
            except Exception as e:  # noqa: BLE001
                dlg.set_help(f"Couldn't build the --help command: {e}", ok=False)
                return
            chunks: list[str] = []
            bridge = RunBridge(env.python, plan, timeout=30, parent=dlg,
                               sandbox=perms, project=project)
            bridge.output.connect(lambda t, _s: chunks.append(t))
            bridge.finished.connect(lambda res: dlg.set_help(
                strip_ansi("".join(chunks)), ok=res.success and not res.crash))
            dlg._bridge = bridge  # keep it alive
            bridge.start()

        worker.done.connect(ready)
        dlg._worker = worker
        worker.start()

    # ---------------------------------------------------------------- running
    def start_run(self, terminal: bool = False) -> None:
        self._in_terminal = terminal
        self._pty = self.script.pty_box.isChecked() and not terminal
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
        perms = self.script.sandbox.permissions()
        store.save_permissions(r.script, perms.to_dict())
        app = store.app(self.current_app) if self.current_app else None
        if app and app["script"] == r.script:   # an app remembers how you last ran it
            secret = form.secret_fields()
            store.update_app(app["id"], values={k: v for k, v in values.items()
                                                if k not in secret and v not in (None, "")},
                             perms=perms.to_dict(),
                             trusted=app.get("trusted") or (self.script.trust.isVisibleTo(self.script)
                                                            and self.script.trust.isChecked()))
        # files picked in the form are allowed for this run (not saved)
        rd, wr = sb.form_paths(r, values)
        self.run_perms = sb.Permissions.from_dict(perms.to_dict())
        self.run_perms.read += [x for x in rd if x not in self.run_perms.read]
        self.run_perms.write += [x for x in wr if x not in self.run_perms.write]
        self.run_project = sb.project_folder(Path(r.script), self.plan.cwd)

        self.runner.reset(Path(r.script).name, terminal=self._pty)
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
            from .. import toolhints
            for t in env.missing_tools:
                if toolhints.install_argv(t):
                    self.runner.offer_tool_install(t, toolhints.WINGET[t][1])
                    break
            notes.append("Missing system tools (the script may fail without them):<br>" + "<br>".join(
                f"• <b>{html.escape(t)}</b>: <code>{html.escape(h)}</code>" for t, h in env.missing_tools.items()))
        if env.vulnerabilities:
            notes.append("Installed packages with known security issues:<br>" + "<br>".join(
                f"• {html.escape(v.package)} {html.escape(v.version)}: {html.escape(', '.join(v.ids[:3]))}"
                for v in env.vulnerabilities))
        self._pending_notes = notes
        for n in self.plan.notes:
            self.runner.setup_log("ℹ️  " + n)
        self.runner.setup_log(self.run_perms.summary(self.run_project))
        if getattr(self, "_in_terminal", False):
            self._open_in_terminal(env)
            return
        self.runner.console.write("─" * 60 + "\n", "setup")

        self.bridge = RunBridge(env.python, self.plan, parent=self,
                                sandbox=self.run_perms, project=self.run_project,
                                pty=self._pty, size=self.runner.term_size())
        self.bridge.output.connect(self.runner.script_output)
        if self._pty:
            self.runner.attach_terminal(self.bridge.write, self.bridge.resize)
        else:
            self.bridge.waiting.connect(self.runner.set_waiting)
        self.bridge.finished.connect(self._finished)
        self.runner.set_phase("running")
        # remember what the folders looked like, so the result (new/changed files) can be shown after
        self._watch = rs.watch_dirs(self.run_project, self.plan.cwd, self.run_perms.write)
        self._before = rs.snapshot(self._watch)
        self.bridge.start()

    def _open_in_terminal(self, env) -> None:
        """Same command, same sandbox, but in the user's own terminal window."""
        from ..runner import ScriptRun
        from ..runner.terminal import NoTerminalError, find_terminal, open_in_terminal
        run = ScriptRun(env.python, self.plan, sandbox=self.run_perms, project=self.run_project)
        cmd, run_env = run.command(terminal=True)
        name = Path(self.plan.script).name
        try:
            open_in_terminal(cmd, run_env, Path(self.plan.cwd), name,
                             cleanup=Path(run._scratch) if run._scratch else None)
        except (NoTerminalError, OSError) as e:
            self.runner.show_result("bad", "Couldn't open a terminal", html.escape(str(e)))
            return
        term = Path(find_terminal()[0]).name
        notes = "<br><br>".join(getattr(self, "_pending_notes", []))
        body = (f"It's running in a <b>{html.escape(term)}</b> window now. Type into it like any terminal; "
                "the window stays open when it finishes so you can read the output.")
        if self.plan.answers:
            body += "<br><br>Answers you filled in for its questions aren't typed in for you there: answer them in the window."
        if self.run_perms.enabled:
            body += "<br><br>🛡️ Still sandboxed, with the same permissions as a normal run."
        self.runner.show_result("good", "⌨ Opened in your terminal", body + (f"<br><br>{notes}" if notes else ""))
        self.runner.console.write(f"▶ {self.plan.preview}\n(running in {term}: output shows there, not here)\n",
                                  "setup")

    def _record_app_run(self, res, head) -> None:
        app = store.app(self.current_app) if self.current_app else None
        if not app or not self.script.report or app["script"] != self.script.report.script:
            return
        if res.stopped_by_user:
            status = "stopped"
        elif res.blocked is not None:
            status = "blocked"
        elif not res.success:
            status = "crash"
        elif "reported a problem" in self.runner.banner.text() or "blocked its internet" in self.runner.banner.text():
            status = "warn"
        else:
            status = "ok"
        store.update_app(app["id"], last_run=time.time(), last_status=status,
                         last_headline=head if status in ("ok", "stopped", "warn") else None)

    def _finished(self, res) -> None:
        self.runner.flush_errors()
        self.runner.last_meta = {
            "when": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(getattr(res, "seconds", 0) or 0, 1),
            "exit_code": getattr(res, "exit_code", None)}
        self.runner.autosave()
        notes = "<br><br>".join(getattr(self, "_pending_notes", []))
        # the result, not just the output: files it made/changed + its own summary line
        changed = rs.changes(getattr(self, "_before", {}), rs.snapshot(getattr(self, "_watch", [])))
        self.runner.show_files(changed)
        missing = rs.missing_outputs(self.script.report, self.script.form.values(), self.plan.cwd, changed) \
            if self.script.report and self.script.form else []
        if missing and not res.blocked:
            why = ("Some scripts only write their results when they finish, so stopping early "
                   "can leave it unwritten." if res.stopped_by_user else
                   "The script didn't write it. It may have had nothing to save.")
            miss = "<br>".join(f"⚠️ <b>{html.escape(sb._tilde(pth))}</b> ({html.escape(lbl)}) wasn't created."
                               for lbl, pth in missing)
            notes = miss + "<br>" + why + ("<br><br>" + notes if notes else "")
        head = rs.headline((res.output or "") + "\n" + (res.errors or ""))
        if head and (res.success or res.stopped_by_user):
            line = f"📊 <b>{html.escape(head)}</b>"
            notes = line + ("<br><br>" + notes if notes else "")
        details = res.errors
        if res.stopped_by_user:
            self.runner.show_result("stopped", f"⏹ Stopped after {res.seconds:.1f}s", notes, details)
        elif res.success and res.blocked is not None:
            self.runner.offer_allow("network", "", "🌐 Allow internet and run again")
            body = html.escape(res.blocked.message) + "<br>If you trust this script, allow it below."
            if notes:
                body += "<br><br>" + notes
            self.runner.show_result("warn", f"🛡️ Finished in {res.seconds:.1f}s, but the sandbox "
                                            "blocked its internet", body, details)
        elif res.success and not any(not c.is_log for c in changed) and \
                (gripe := rs.complaint((res.output or "") + "\n" + (res.errors or ""))):
            body = (f"It exited normally, but its last words were:<br><code>{html.escape(gripe)}</code><br>"
                    "Check the form (a path or value it didn't like?) and run again.")
            if notes:
                body += "<br><br>" + notes
            self.runner.show_result("warn", f"⚠️ Finished in {res.seconds:.1f}s, but the script "
                                            "reported a problem", body, details)
        elif res.success:
            self.runner.show_result("good", f"✅ Finished in {res.seconds:.1f}s", notes, details)
        elif res.blocked is not None:
            b = res.blocked
            label = {"network": "🌐 Allow internet and run again",
                     "read": f"📖 Allow reading {sb._tilde(b.path)} and run again",
                     "write": f"✏️ Allow changing {sb._tilde(b.path)} and run again"}[b.kind]
            self.runner.offer_allow(b.kind, b.path, label)
            body = html.escape(b.message) + "<br>The sandbox did its job. If you trust this script, allow it below."
            if notes:
                body += "<br><br>" + notes
            self.runner.show_result("warn", "🛡️ Blocked by the sandbox", body, details)
        else:
            body = ""
            if res.crash:
                c = res.crash
                from ..analyzer.deps import _local_modules
                from ..runner.crash import is_local_module, localize
                local = _local_modules(Path(self.script.report.script))
                localize(c, local)
                where = f" (line {c.line})" if c.line else ""
                body = f"<b>What happened{where}:</b> {html.escape(c.explanation)}"
                if c.suggestion:
                    body += f"<br><b>Try this:</b> {html.escape(c.suggestion)}"
                if c.error_type.endswith(("ModuleNotFoundError", "ImportError")) and \
                        not is_local_module(c, local):
                    m = re.search(r"'([^']+)'", c.detail)
                    if m:
                        mod = m.group(1).split(".")[0]
                        self.runner.offer_install(IMPORT_TO_PIP.get(mod, mod))
            else:
                body = f"The script exited with code {res.exit_code}."
            if notes:
                body += "<br><br>" + notes
            if self.script.report.runtime == "python":
                self.runner.show_result("bad", "💥 The script crashed", body, details)
            else:
                body = (f"The program stopped with exit code {res.exit_code}. That's often just it "
                        "telling you an option is missing or wrong, so check the output below.")
                if notes:
                    body += "<br><br>" + notes
                self.runner.show_result("warn", "⚠️ The program exited with an error", body, details)
            self.last_result = res
            self.runner.offer_explain()
        self._record_app_run(res, head)

    def explain_crash(self) -> None:
        from .. import ai
        from .workers import ExplainWorker
        res, r = self.last_result, self.script.report
        if res is None or r is None:
            return
        cfg = ai.load()
        if not cfg.ready:
            from .ai_settings import AISettings
            if not AISettings(self).exec():
                return
            self.home._ai_label()
            cfg = ai.load()
            if not cfg.ready:
                return
        form = self.script.form
        secrets = tuple(str(v) for k, v in (form.values() if form else {}).items()
                        if form and k in form.secret_fields() and v)
        args = dict(script=r.script, command=self.plan.preview if self.plan else "", errors=res.errors or "",
                    output=res.output or "", crash=res.crash, report=r, secrets=secrets,
                    sandboxed=bool(self.run_perms.enabled) if getattr(self, "run_perms", None) else None)
        self.runner.ai_busy(cfg.describe())
        self.explainer = ExplainWorker(cfg, args, self)
        self.explainer.done.connect(lambda t: self.runner.ai_answer(t, cfg.describe()))
        self.explainer.error.connect(self.runner.ai_failed)
        self.explainer.start()

    def stop_run(self) -> None:
        if self.bridge and self.bridge.running:
            self.runner.status.setText("Stopping…")
            self.bridge.stop()

    def allow_and_rerun(self, kind: str, path: str) -> None:
        self.script.sandbox.allow(kind, path)
        self.start_run()

    def install_and_rerun(self, pkg: str) -> None:
        if self.script.report and pkg:
            store.add_extra_package(self.script.report.script, pkg)
            self.start_run()

    def install_tool(self, tool: str) -> None:
        if not tool:
            return
        self.runner.tool_btn.setEnabled(False)
        self.runner.status.setText(f"⬇ Installing {tool}… this can take a few minutes. Windows may ask permission.")
        self.tool_worker = ToolInstallWorker(tool, self)
        self.tool_worker.done.connect(self.runner.tool_install_done)
        self.tool_worker.start()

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
        if self.fetcher and self.fetcher.isRunning():
            self.fetcher.cancel.set()
            self.fetcher.wait(3000)
        ev.accept()
