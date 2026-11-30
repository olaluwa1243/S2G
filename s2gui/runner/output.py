"""Cleans up what the user sees from stderr.

- Tracebacks are hidden live (the crash translator explains them at the end,
  and the raw text stays available behind "Show technical details").
- Python's own noise that isn't the script's fault (getpass echo warnings) is dropped.
Everything else on stderr (real warnings, progress bars) still shows.
"""
from __future__ import annotations

NOISE = (
    "GetPassWarning: Can not control echo on the terminal",
    "Warning: Password input may be echoed.",
    "passwd = fallback_getpass(prompt, stream)",
)
TB_START = "Traceback (most recent call last)"


class StderrFilter:
    def __init__(self) -> None:
        self._pending = ""      # incomplete last line
        self.hiding = False     # inside a traceback: hide everything after it
        self.hidden = ""        # what we hid (for the details view)

    def feed(self, text: str) -> str:
        """Returns the part of `text` that should be shown right now."""
        if self.hiding:
            self.hidden += text
            return ""
        data = self._pending + text
        lines = data.split("\n")
        self._pending = lines.pop()  # may be a partial line
        shown = []
        for i, line in enumerate(lines):
            if TB_START in line:
                self.hiding = True
                self.hidden += "\n".join(lines[i:]) + "\n" + self._pending
                self._pending = ""
                break
            if any(n in line for n in NOISE):
                continue
            shown.append(line + "\n")
        out = "".join(shown)
        # partial lines that are clearly not tracebacks (e.g. progress bars with \r) show immediately
        if not self.hiding and self._pending and "\r" in self._pending:
            out += self._pending
            self._pending = ""
        return out

    def take_pending(self) -> str:
        """The script is waiting for input: a held-back partial line is its prompt, show it."""
        if self.hiding or not self._pending:
            return ""
        if TB_START.startswith(self._pending.strip()) or any(n in self._pending for n in NOISE):
            return ""
        out, self._pending = self._pending, ""
        return out

    def flush(self) -> str:
        if self.hiding:
            self.hidden += self._pending
            self._pending = ""
            return ""
        rest, self._pending = self._pending, ""
        if TB_START in rest:
            self.hidden += rest
            return ""
        return "" if any(n in rest for n in NOISE) else rest
