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


# ---------------------------------------------------------------- terminal escape codes
import re as _re

_SEQ = _re.compile(
    r"\x1b\[(?P<csi>[0-9;:?<=>]*)(?P<final>[@-~])"     # colors, cursor moves, clears
    r"|\x1b\](?P<osc>.*?)(?:\x07|\x1b\\)"               # hyperlinks (OSC 8), window titles
    r"|\x1b[@-Z\\^_]",                                  # other two-byte codes
    _re.S)

_PARTIAL = _re.compile(r"\x1b(\[[0-9;:?<=>]*|\].*)?", _re.S)  # an escape code that isn't finished yet

ANSI_COLORS = {  # readable on both dark and light backgrounds
    30: "#8b949e", 31: "#f85149", 32: "#3fb950", 33: "#d29922",
    34: "#58a6ff", 35: "#bc8cff", 36: "#39c5cf", 37: None,
    90: "#8b949e", 91: "#ff7b72", 92: "#56d364", 93: "#e3b341",
    94: "#79c0ff", 95: "#d2a8ff", 96: "#56d4dd", 97: None,
}


def _xterm256(n: int):
    if n < 16:
        return ANSI_COLORS.get(30 + n if n < 8 else 82 + n)
    if n < 232:
        n -= 16
        steps = [0, 95, 135, 175, 215, 255]
        return "#%02x%02x%02x" % (steps[n // 36], steps[n // 6 % 6], steps[n % 6])
    g = 8 + (n - 232) * 10
    return "#%02x%02x%02x" % (g, g, g)


class AnsiStream:
    """Turns raw terminal output into (text, color, bold) pieces.

    Colors become real colors, hyperlinks keep their visible text, and every
    other control code (cursor moves, titles, clears) is dropped instead of
    showing up as junk like "]8;;https://...". Codes split across two reads
    are held until the rest arrives.
    """

    def __init__(self):
        self.color = None
        self.bold = False
        self._pending = ""

    def feed(self, text: str) -> list[tuple[str, object, bool]]:
        text = self._pending + text
        self._pending = ""
        cut = text.rfind("\x1b")
        if cut != -1 and _PARTIAL.fullmatch(text[cut:]) and len(text) - cut < 2048:
            self._pending, text = text[cut:], text[:cut]  # rest of this code is still on its way
        out: list[tuple[str, object, bool]] = []
        pos = 0
        for m in _SEQ.finditer(text):
            if m.start() > pos:
                out.append((text[pos:m.start()], self.color, self.bold))
            pos = m.end()
            if m.group("final") == "m":
                self._sgr(m.group("csi"))
        if pos < len(text):
            out.append((text[pos:], self.color, self.bold))
        return [(t.replace("\x1b", ""), c, b) for t, c, b in out if t]

    def flush(self) -> list[tuple[str, object, bool]]:
        rest, self._pending = self._pending, ""
        return [(_SEQ.sub("", rest).replace("\x1b", ""), self.color, self.bold)] if rest else []

    def _sgr(self, params: str) -> None:
        codes = [int(p) if p.isdigit() else 0 for p in params.replace(":", ";").split(";")] if params else [0]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                self.color, self.bold = None, False
            elif c == 1:
                self.bold = True
            elif c == 22:
                self.bold = False
            elif c == 39:
                self.color = None
            elif c in ANSI_COLORS:
                self.color = ANSI_COLORS[c]
            elif c == 38 and i + 2 < len(codes) and codes[i + 1] == 5:
                self.color = _xterm256(codes[i + 2])
                i += 2
            elif c == 38 and i + 4 < len(codes) and codes[i + 1] == 2:
                self.color = "#%02x%02x%02x" % tuple(max(0, min(255, v)) for v in codes[i + 2:i + 5])
                i += 4
            elif c == 48 and i + 1 < len(codes):  # backgrounds: skip their arguments
                i += 2 if codes[i + 1] == 5 else 4 if codes[i + 1] == 2 else 0
            i += 1


def strip_ansi(text: str) -> str:
    return "".join(t for t, _, _ in AnsiStream().feed(text)) if "\x1b" in text else text
