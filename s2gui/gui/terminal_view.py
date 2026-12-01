"""A small terminal panel: draws what the script prints, sends what you type.

pyte (a pure-Python VT100/xterm emulator) keeps the screen state; this widget
paints it and turns key presses into the bytes a terminal would send.
"""
from __future__ import annotations

from typing import Callable, Optional

import pyte
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

DECCKM = 1 << 5  # "application cursor keys": arrows send ESC O A instead of ESC [ A (pyte stores private modes << 5)

BG = QColor("#0d1117")
FG = QColor("#e6edf3")
CURSOR = QColor("#3fb768")
# pyte color names -> readable on the dark background
PALETTE = {
    "black": "#484f58", "red": "#ff7b72", "green": "#3fb950", "brown": "#d29922", "yellow": "#d29922",
    "blue": "#58a6ff", "magenta": "#bc8cff", "cyan": "#39c5cf", "white": "#b1bac4",
    "brightblack": "#6e7681", "brightred": "#ffa198", "brightgreen": "#56d364", "brightbrown": "#e3b341",
    "brightyellow": "#e3b341", "brightblue": "#79c0ff", "brightmagenta": "#d2a8ff", "brightcyan": "#56d4dd",
    "brightwhite": "#ffffff",
}

KEYS = {
    Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r", Qt.Key.Key_Backspace: b"\x7f",
    Qt.Key.Key_Tab: b"\t", Qt.Key.Key_Escape: b"\x1b",
    Qt.Key.Key_Home: b"\x1b[H", Qt.Key.Key_End: b"\x1b[F",
    Qt.Key.Key_Insert: b"\x1b[2~", Qt.Key.Key_Delete: b"\x1b[3~",
    Qt.Key.Key_PageUp: b"\x1b[5~", Qt.Key.Key_PageDown: b"\x1b[6~",
    Qt.Key.Key_F1: b"\x1bOP", Qt.Key.Key_F2: b"\x1bOQ", Qt.Key.Key_F3: b"\x1bOR", Qt.Key.Key_F4: b"\x1bOS",
    Qt.Key.Key_F5: b"\x1b[15~", Qt.Key.Key_F6: b"\x1b[17~", Qt.Key.Key_F7: b"\x1b[18~",
    Qt.Key.Key_F8: b"\x1b[19~", Qt.Key.Key_F9: b"\x1b[20~", Qt.Key.Key_F10: b"\x1b[21~",
    Qt.Key.Key_F11: b"\x1b[23~", Qt.Key.Key_F12: b"\x1b[24~",
}
ARROWS = {Qt.Key.Key_Up: b"A", Qt.Key.Key_Down: b"B", Qt.Key.Key_Right: b"C", Qt.Key.Key_Left: b"D"}


class _Screen(pyte.HistoryScreen):
    """pyte screen whose replies (cursor-position reports etc.) go back to the script.
    prompt_toolkit and others ask the terminal where the cursor is and wait for the answer."""

    def __init__(self, cols: int, rows: int, reply: Callable[[str], None]):
        super().__init__(cols, rows, history=5000, ratio=0.25)
        self._reply = reply
        self.title_text = ""

    def write_process_input(self, data: str) -> None:
        self._reply(data)

    def resize(self, lines=None, columns=None) -> None:
        """Shrink like a real terminal does.

        pyte always cuts rows off the top (and only inside the scroll region a
        full-screen app set), which loses a prompt sitting at the top or the last
        line a curses app printed at the bottom. Instead: drop the blank rows under
        the cursor first, and only then move top rows into the scrollback.
        """
        lines = lines or self.lines
        if lines < self.lines:
            excess = self.lines - lines
            blank_below = 0
            for y in range(self.lines - 1, self.cursor.y, -1):
                row = self.buffer[y]
                if any(row[x].data.strip() for x in range(self.columns)):
                    break
                blank_below += 1
            from_top = max(0, excess - blank_below)
            self.set_margins()
            if from_top:
                for y in range(from_top):
                    self.history.top.append(self.buffer[y])
                kept = [self.buffer[y] for y in range(from_top, self.lines)]
                self.buffer.clear()
                for i, row in enumerate(kept):
                    self.buffer[i] = row
                self.cursor.y -= from_top
            for y in [y for y in self.buffer if y >= lines]:
                del self.buffer[y]
            self.cursor.y = max(0, min(self.cursor.y, lines - 1))
            self.lines = lines
            self.dirty.update(range(lines))
        super().resize(lines, columns)  # grows rows, and handles columns
        self.set_margins()

    def set_title(self, param: str) -> None:
        super().set_title(param)
        self.title_text = param


def color(name: str, default: QColor) -> QColor:
    if not name or name == "default":
        return default
    if name in PALETTE:
        return QColor(PALETTE[name])
    if len(name) == 6:
        try:
            int(name, 16)
            return QColor("#" + name)
        except ValueError:
            pass
    return default


def key_bytes(key: int, mods: Qt.KeyboardModifier, text: str, app_cursor: bool) -> Optional[bytes]:
    """What a terminal sends for this key press (None: nothing)."""
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    if key in ARROWS:
        return (b"\x1bO" if app_cursor and not ctrl else b"\x1b[1;5" if ctrl else b"\x1b[") + ARROWS[key]
    if key == Qt.Key.Key_Backtab:
        return b"\x1b[Z"
    if key in KEYS:
        return KEYS[key]
    if ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        return bytes([key - Qt.Key.Key_A + 1])  # Ctrl+C -> \x03, Ctrl+D -> \x04 ...
    if ctrl and key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_Backslash, Qt.Key.Key_BracketRight):
        return bytes([0x1b + (key - Qt.Key.Key_BracketLeft)])
    if ctrl and key == Qt.Key.Key_Space:
        return b"\x00"
    if text:
        data = text.encode("utf-8")
        return b"\x1b" + data if alt else data
    return None


class TerminalView(QWidget):
    """Shows a pyte screen. Emits `typed` with bytes for the script and `resized` (cols, rows)."""

    typed = Signal(bytes)
    resized = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        f = QFont("monospace")
        f.setStyleHint(QFont.StyleHint.Monospace)
        f.setPointSize(10)
        self.setFont(f)
        self.fm = QFontMetrics(f)
        self.cw = max(1, self.fm.horizontalAdvance("M"))
        self.ch = max(1, self.fm.height())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setMinimumSize(self.cw * 20, self.ch * 5)
        self.setToolTip("Click and type. Ctrl+Shift+C copies, Ctrl+Shift+V pastes, mouse wheel scrolls back.")
        self.cols, self.rows = 100, 30
        self.screen = _Screen(self.cols, self.rows, self._reply)
        self.stream = pyte.Stream(self.screen)
        self.scrolled = 0  # pages scrolled back
        self._repaint = QTimer(self, singleShot=True, interval=16)  # at most ~60 redraws/s
        self._repaint.timeout.connect(self.update)
        self.live = False  # keystrokes only go out while a script runs

    # ---------------------------------------------------------------- data in
    def reset(self) -> None:
        self.screen.reset()
        self.scrolled = 0
        self.update()

    def feed(self, text: str) -> None:
        if self.scrolled:
            self._scroll_to_bottom()
        self.stream.feed(text)
        if not self._repaint.isActive():
            self._repaint.start()

    def _reply(self, data: str) -> None:
        if self.live:
            self.typed.emit(data.encode("utf-8"))

    def plain_text(self) -> str:
        """Everything on screen plus scrollback, as plain text (Copy/Save output)."""
        def line(row) -> str:
            return "".join(row[x].data for x in range(self.cols)).rstrip()
        top = [line(r) for r in self.screen.history.top]
        shown = [line(self.screen.buffer[y]) for y in range(self.rows)]
        bottom = [line(r) for r in self.screen.history.bottom]
        lines = top + shown + bottom
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)

    # ---------------------------------------------------------------- size
    def resizeEvent(self, e) -> None:
        cols = max(20, self.width() // self.cw)
        rows = max(5, self.height() // self.ch)
        if (cols, rows) != (self.cols, self.rows):
            self.cols, self.rows = cols, rows
            self.screen.resize(rows, cols)
            self.resized.emit(cols, rows)
        super().resizeEvent(e)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG)
        base = p.font()
        bold = QFont(base)
        bold.setBold(True)
        ascent = self.fm.ascent()
        buf = self.screen.buffer
        for y in range(self.rows):
            row = buf[y]
            x = 0
            while x < self.cols:
                c = row[x]
                fg, bg = color(c.fg, FG), color(c.bg, BG)
                if c.bold and c.fg in PALETTE and not c.fg.startswith("bright"):
                    fg = color("bright" + c.fg, fg)
                if c.reverse:
                    fg, bg = bg, fg
                # group runs of identically styled cells into one draw call
                run = [c.data]
                x2 = x + 1
                while x2 < self.cols:
                    d = row[x2]
                    if (d.fg, d.bg, d.bold, d.reverse, d.underscore, d.italics) != \
                            (c.fg, c.bg, c.bold, c.reverse, c.underscore, c.italics):
                        break
                    run.append(d.data)
                    x2 += 1
                rect = QRect(x * self.cw, y * self.ch, (x2 - x) * self.cw, self.ch)
                if bg != BG:
                    p.fillRect(rect, bg)
                text = "".join(run)
                if text.strip():
                    f = QFont(bold if c.bold else base)
                    f.setUnderline(bool(c.underscore))
                    f.setItalic(bool(c.italics))
                    p.setFont(f)
                    p.setPen(fg)
                    for i, ch in enumerate(run):  # per cell, so wide/odd glyphs can't drift the grid
                        if ch.strip():
                            p.drawText((x + i) * self.cw, y * self.ch + ascent, ch)
                x = x2
        cur = self.screen.cursor
        if not self.scrolled and not cur.hidden and self.live:
            r = QRect(cur.x * self.cw, cur.y * self.ch, self.cw, self.ch)
            if self.hasFocus():
                p.fillRect(r, CURSOR)
                ch = buf[cur.y][cur.x].data if cur.x < self.cols else " "
                if ch.strip():
                    p.setFont(base)
                    p.setPen(BG)
                    p.drawText(r.x(), r.y() + ascent, ch)
            else:
                p.setPen(CURSOR)
                p.drawRect(r.adjusted(0, 0, -1, -1))
        if self.scrolled:
            p.setPen(QColor("#d29922"))
            p.setFont(base)
            p.drawText(self.rect().adjusted(0, 2, -8, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                       "↑ scrolled back (type or scroll down to return)")
        p.end()

    # ---------------------------------------------------------------- input
    def keyPressEvent(self, e: QKeyEvent) -> None:
        mods = e.modifiers()
        ctrl_shift = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        if (mods & ctrl_shift) == ctrl_shift and e.key() == Qt.Key.Key_C:
            QApplication.clipboard().setText(self.plain_text())
            return
        if (mods & ctrl_shift) == ctrl_shift and e.key() == Qt.Key.Key_V:
            self.paste(QApplication.clipboard().text())
            return
        if (mods & Qt.KeyboardModifier.ShiftModifier) and e.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self._page(e.key() == Qt.Key.Key_PageUp)
            return
        data = key_bytes(e.key(), mods, e.text(), DECCKM in self.screen.mode)
        if data and self.live:
            if self.scrolled:
                self._scroll_to_bottom()
            self.typed.emit(data)
            return
        super().keyPressEvent(e)

    def paste(self, text: str) -> None:
        if text and self.live:
            self.typed.emit(text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8"))

    def inputMethodEvent(self, e) -> None:  # accented letters, emoji pickers, CJK input
        if e.commitString() and self.live:
            self.typed.emit(e.commitString().encode("utf-8"))

    def focusNextPrevChild(self, nxt: bool) -> bool:
        return False  # Tab belongs to the script (completion), not to Qt's focus chain

    def focusInEvent(self, e) -> None:
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self.update()
        super().focusOutEvent(e)

    # ---------------------------------------------------------------- scrollback
    def wheelEvent(self, e: QWheelEvent) -> None:
        self._page(e.angleDelta().y() > 0)

    def _page(self, up: bool) -> None:
        if up:
            if self.screen.history.top:
                self.screen.prev_page()
                self.scrolled += 1
        elif self.scrolled:
            self.screen.next_page()
            self.scrolled -= 1
        self.update()

    def _scroll_to_bottom(self) -> None:
        while self.scrolled:
            self.screen.next_page()
            self.scrolled -= 1
