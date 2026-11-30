"""AI settings: which AI explains crashes, its key, model and address."""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout)

from .. import ai


class TestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, cfg: ai.AIConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self) -> None:
        try:
            ai.test(self.cfg)
            self.done.emit(True, "✅ It works, the AI answered.")
        except ai.AIError as e:
            self.done.emit(False, f"❌ {e}")
        except Exception as e:
            self.done.emit(False, f"❌ {type(e).__name__}: {e}")


class AISettings(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI crash explanations")
        self.setMinimumWidth(520)
        self.worker = None
        cfg = ai.load()
        lay = QVBoxLayout(self)
        intro = QLabel("When a script crashes, S2G can ask an AI to explain it in plain English and say "
                       "how to fix it. Only the error, a few lines of code near it and the command are sent, "
                       "with passwords and keys masked. Nothing is sent unless you click "
                       "<b>Explain with AI</b>.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        form = QFormLayout()
        self.provider = QComboBox()
        for name, (label, *_rest) in ai.PROVIDERS.items():
            self.provider.addItem(label, name)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_key = QCheckBox("show")
        self.show_key.toggled.connect(lambda on: self.key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        krow = QHBoxLayout()
        krow.addWidget(self.key, 1)
        krow.addWidget(self.show_key)
        self.model = QLineEdit()
        self.url = QLineEdit()
        self.key_label = QLabel("API key")
        form.addRow("AI", self.provider)
        form.addRow(self.key_label, krow)
        form.addRow("Model", self.model)
        form.addRow("Address", self.url)
        lay.addLayout(form)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: gray; font-size: 12px;")
        lay.addWidget(self.hint)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        row = QHBoxLayout()
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setToolTip("Forget the AI settings and key")
        self.remove_btn.clicked.connect(self.remove)
        self.test_btn = QPushButton("Test")
        self.test_btn.clicked.connect(self.test)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        row.addWidget(self.test_btn)
        row.addWidget(cancel)
        row.addWidget(self.save_btn)
        lay.addLayout(row)

        self.provider.currentIndexChanged.connect(self._provider_changed)
        if cfg.provider in ai.PROVIDERS:
            self.provider.setCurrentIndex(list(ai.PROVIDERS).index(cfg.provider))
        self._provider_changed()
        self.key.setText(cfg.api_key)
        self.model.setText(cfg.model)
        self.url.setText(cfg.base_url)
        self.remove_btn.setEnabled(bool(cfg.provider))

    def _provider_changed(self) -> None:
        name = self.provider.currentData()
        label, url, model, needs_key = ai.PROVIDERS[name]
        self.model.setPlaceholderText(f"{model} (default)")
        self.url.setPlaceholderText(f"{url} (default)")
        self.key.setEnabled(needs_key)
        self.key_label.setEnabled(needs_key)
        self.show_key.setEnabled(needs_key)
        env = ai.KEY_ENV.get(name, "")
        self.key.setPlaceholderText(f"paste your key, or leave empty to use ${env}" if needs_key else
                                    "not needed")
        self.hint.setText({
            "anthropic": "Get a key at console.anthropic.com → API keys.",
            "openai": "Get a key at platform.openai.com. Works with any OpenAI-style service too "
                      "(Groq, OpenRouter, LM Studio...): put its address in Address.",
            "ollama": "Free and offline. Install Ollama, then run: ollama pull llama3.2",
        }[name])
        self.status.clear()

    def config(self) -> ai.AIConfig:
        return ai.AIConfig(self.provider.currentData(), self.key.text().strip(),
                           self.model.text().strip(), self.url.text().strip())

    def save(self) -> None:
        cfg = self.config()
        if not cfg.ready:
            self.status.setText("⚠️ This AI needs an API key.")
            return
        ai.save(cfg)
        self.accept()

    def remove(self) -> None:
        ai.clear()
        self.key.clear()
        self.model.clear()
        self.url.clear()
        self.status.setText("🗑️ Removed. Explanations are off until you save new settings.")
        self.remove_btn.setEnabled(False)

    def test(self) -> None:
        cfg = self.config()
        if not cfg.ready:
            self.status.setText("⚠️ This AI needs an API key.")
            return
        self.status.setText("⏳ Asking the AI…")
        self.test_btn.setEnabled(False)
        self.worker = TestWorker(cfg, self)
        self.worker.done.connect(self._tested)
        self.worker.start()

    def _tested(self, ok: bool, msg: str) -> None:
        self.status.setText(msg)
        self.test_btn.setEnabled(True)

    def done(self, r: int) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.wait(2000)
        super().done(r)
