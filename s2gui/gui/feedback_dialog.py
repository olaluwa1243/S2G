"""💬 Feedback window: tell the maker what broke, what you'd like, or that it helped."""
from __future__ import annotations

import threading

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from .. import feedback as fbm


class FeedbackDialog(QDialog):
    sent = Signal(object)  # None on success, or an error message

    def __init__(self, parent=None, kind: str = "bug"):
        super().__init__(parent)
        self.setWindowTitle("Send feedback")
        self.setMinimumSize(540, 460)
        lay = QVBoxLayout(self)
        head = QLabel("<div style='font-size:17px;font-weight:bold'>Tell us what you think 💬</div>"
                      "<div style='color:gray'>Bugs, ideas, or a quick thanks. It goes straight to the maker "
                      "of S2G and every message gets read.</div>")
        head.setWordWrap(True)
        lay.addWidget(head)

        self.kind = QComboBox()
        for key, label in fbm.KINDS.items():
            self.kind.addItem(label, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))
        self.kind.currentIndexChanged.connect(self._placeholder)
        lay.addWidget(self.kind)
        self.message = QPlainTextEdit()
        lay.addWidget(self.message, 1)
        self.reply = QLineEdit()
        self.reply.setPlaceholderText("Your email (optional, only if you'd like a reply)")
        lay.addWidget(self.reply)
        self.info_box = QCheckBox("Include system info (S2G version, Python, desktop: no personal data)")
        self.info_box.setChecked(True)
        lay.addWidget(self.info_box)

        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        row = QHBoxLayout()
        self.send_btn = QPushButton("➤ Send")
        self.send_btn.setStyleSheet("QPushButton { font-weight: bold; background: #2d7d46; color: white;"
                                    " padding: 6px 16px; border-radius: 5px; }"
                                    "QPushButton:disabled { background: rgba(128,128,128,0.3); }")
        self.send_btn.setToolTip(f"Sends it straight to {fbm.EMAIL}")
        self.send_btn.clicked.connect(self._send)
        self.send_btn.setVisible(fbm.can_send_directly())
        self.mail_btn = QPushButton("✉ Email it")
        self.mail_btn.setToolTip(f"Opens your email app with a message to {fbm.EMAIL}, ready to send")
        self.mail_btn.clicked.connect(self._mail)
        self.gh_btn = QPushButton("🐙 Post on GitHub")
        self.gh_btn.setToolTip("Opens a pre-filled GitHub issue in your browser")
        self.gh_btn.clicked.connect(self._github)
        self.copy_btn = QPushButton("📋 Copy")
        self.copy_btn.setToolTip(f"Copy the message, to paste into any email to {fbm.EMAIL}")
        self.copy_btn.clicked.connect(self._copy)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for b in (self.mail_btn, self.gh_btn, self.copy_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        foot = QLabel(f"<span style='color:gray;font-size:11px'>Or write to <a href='mailto:{fbm.EMAIL}'>"
                      f"{fbm.EMAIL}</a> yourself.</span>")
        foot.setOpenExternalLinks(True)
        lay.addWidget(foot)
        self.sent.connect(self._on_sent)
        self._placeholder()

    def _placeholder(self) -> None:
        self.message.setPlaceholderText({
            "bug": "What happened, and what did you expect? Which tool were you running?",
            "idea": "What would make S2G better for you?",
            "praise": "What did S2G help you with?",
        }.get(self.kind.currentData(), "What's on your mind?"))

    def feedback(self) -> fbm.Feedback:
        info = ""
        if self.info_box.isChecked():
            from .dialogs import system_info
            info = "\n".join(ln for ln in system_info().splitlines() if not ln.startswith("Data:"))
        return fbm.Feedback(self.kind.currentData(), self.message.toPlainText(), self.reply.text().strip(), info)

    def _checked(self):
        fb = self.feedback()
        try:
            fb.validate()
        except fbm.FeedbackError as e:
            self._say(str(e), bad=True)
            return None
        return fb

    def _say(self, text: str, bad: bool = False) -> None:
        self.status.setStyleSheet(f"color: {'#f85149' if bad else '#3fb950'};")
        self.status.setText(text)

    # ------------------------------------------------------------------ routes
    def _send(self) -> None:
        fb = self._checked()
        if not fb:
            return
        self.send_btn.setEnabled(False)
        self._say("Sending…")

        def work():
            try:
                fbm.send(fb)
                self.sent.emit(None)
            except fbm.FeedbackError as e:
                self.sent.emit(str(e))
            except Exception as e:  # noqa: BLE001
                self.sent.emit(f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _on_sent(self, err) -> None:
        self.send_btn.setEnabled(True)
        if err:
            self._say(err, bad=True)
            return
        self.message.clear()
        self._say("✅ Sent. Thank you! 🙏")

    def _mail(self) -> None:
        fb = self._checked()
        if fb:
            ok = QDesktopServices.openUrl(QUrl(fbm.mailto_url(fb)))
            self._say("Opened your email app: press send there. 🙏" if ok else
                      f"No email app found. Use 📋 Copy and send it to {fbm.EMAIL}.", bad=not ok)

    def _github(self) -> None:
        fb = self._checked()
        if fb:
            QDesktopServices.openUrl(QUrl(fbm.issue_url(fb)))
            self._say("Opened GitHub in your browser: press Submit there. 🙏")

    def _copy(self) -> None:
        fb = self.feedback()
        QGuiApplication.clipboard().setText(f"To: {fbm.EMAIL}\nSubject: {fb.subject}\n\n{fb.body()}")
        self._say(f"Copied. Paste it into an email to {fbm.EMAIL}.")
