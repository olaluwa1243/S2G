"""What a run actually produced: files it made or changed, and its own summary line.

The console shows the *output* (everything printed along the way). This module finds the
*result*: the files you ran the script for, and the one line that says how it went.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .output import strip_ansi

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "env", "node_modules", ".mypy_cache",
             ".pytest_cache", ".tox", ".idea", ".vscode", "site-packages", ".s2g"}
SKIP_FILES = {".s2g-origin.json"}
MAX_FILES = 30000           # don't crawl forever on a huge folder
TEXT_EXT = {".txt", ".csv", ".tsv", ".json", ".jsonl", ".log", ".md", ".xml", ".yaml", ".yml",
            ".html", ".htm", ".ini", ".cfg", ".out", ".list", ".lst", ".dorks", ".sql", ".srt"}
LOG_NAMES = re.compile(r"(\.log$|\.log\.\d+$|^nohup\.out$)", re.I)

Snapshot = dict[str, tuple[float, int]]


@dataclass
class Change:
    path: str
    kind: str          # new | changed
    size: int
    is_log: bool = False

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def snapshot(dirs: Iterable[Path]) -> Snapshot:
    """mtime + size of every file under the given folders (skipping caches and venvs)."""
    snap: Snapshot = {}
    seen_roots = set()
    for root in dirs:
        root = Path(root)
        try:
            root = root.resolve()
        except OSError:
            continue
        if not root.is_dir() or str(root) in seen_roots:
            continue
        seen_roots.add(str(root))
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".s2g")]
            for f in filenames:
                if f in SKIP_FILES or f.startswith((".s2g_run_", "_s2g_run_")) or f.endswith(".pyc"):
                    continue
                p = os.path.join(dirpath, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                snap[p] = (st.st_mtime, st.st_size)
                if len(snap) >= MAX_FILES:
                    return snap
    return snap


def changes(before: Snapshot, after: Snapshot) -> list[Change]:
    """Files that appeared or changed. Real results first, logs last, newest first."""
    out = []
    for p, (mt, size) in after.items():
        old = before.get(p)
        if old is None:
            kind = "new"
        elif old != (mt, size):
            kind = "changed"
        else:
            continue
        out.append(Change(p, kind, size, bool(LOG_NAMES.search(os.path.basename(p)))))
    out.sort(key=lambda c: (c.is_log, -after[c.path][0]))
    return out


# ---------------------------------------------------------------- the summary line
_LOG_PREFIX = re.compile(
    r"^\s*(\d{4}-\d\d-\d\d[ T][\d:,.]+(Z|[+-]\d\d:?\d\d)?\s*)?(\[[^\]]*\]\s*)*(INFO|DEBUG|WARNING|ERROR)?[:\s\]-]*", re.I)
_SUMMARY = re.compile(
    r"\b(total|found|done|saved|wrote|written|created|exported|downloaded|processed|complete[d]?|"
    r"finished|results?|matches|hits|scanned|converted|resized|generated|success(?:ful)?)\b", re.I)
_NUMBER = re.compile(r"\d")
_DONE_START = re.compile(r"^(all\s+)?(completed?|finished|done|success(ful(ly)?)?)\b", re.I)
_NOISE = re.compile(r"\b(sleeping|requesting|traceback|error|exception|warning|timestamp)\b", re.I)


def headline(output: str, max_len: int = 110) -> Optional[str]:
    """The script's own 'how it went' line, e.g. 'Total URLs found ...: 0'. None if unclear."""
    lines = [strip_ansi(x).strip() for x in output.replace("\r", "\n").splitlines()]
    lines = [x for x in lines if x][-40:]
    for line in reversed(lines):
        text = _LOG_PREFIX.sub("", line).strip(" -:=*#>")
        if len(text) < 4 or _NOISE.search(text):
            continue
        if _SUMMARY.search(text) and _NUMBER.search(text):
            return text if len(text) <= max_len else text[:max_len - 1] + "…"
    for line in reversed(lines[-8:]):  # no counts anywhere: settle for a plain "Completed ..." line
        text = _LOG_PREFIX.sub("", line).strip(" -:=*#>")
        if len(text) >= 8 and _DONE_START.search(text) and not _NOISE.search(text):
            return text if len(text) <= max_len else text[:max_len - 1] + "…"
    return None


# ---------------------------------------------------------------- previews
def is_text(path: str) -> bool:
    p = Path(path)
    if p.suffix.lower() in TEXT_EXT or LOG_NAMES.search(p.name):
        return True
    if p.suffix:
        return False
    try:  # no extension: sniff
        chunk = p.read_bytes()[:2048]
    except OSError:
        return False
    return b"\0" not in chunk


def preview(path: str, max_lines: int = 60, max_bytes: int = 200_000) -> Optional[str]:
    """First lines of a text result (JSON pretty-printed). None for binary files."""
    if not is_text(path):
        return None
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes)
    except OSError:
        return None
    text = data.decode("utf-8", errors="replace")
    if path.lower().endswith(".json"):
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
    lines = text.splitlines()
    more = len(lines) - max_lines
    shown = "\n".join(lines[:max_lines])
    if more > 0:
        shown += f"\n… {more} more line{'s' if more != 1 else ''}"
    return shown


def count_lines(path: str) -> Optional[int]:
    if not is_text(path):
        return None
    try:
        with open(path, "rb") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return None


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def watch_dirs(project: Path, cwd: Optional[Path], extra: Iterable[str] = ()) -> list[Path]:
    """Where a run can leave results: its project/working folder plus folders it may write."""
    dirs = [Path(project)]
    if cwd:
        dirs.append(Path(cwd))
    for x in extra:
        p = Path(x).expanduser()
        dirs.append(p if p.is_dir() else p.parent)
    # skip big generic places: scanning all of $HOME would be slow and noisy
    home = Path.home().resolve()
    out = []
    for d in dirs:
        try:
            d = d.resolve()
        except OSError:
            continue
        if d in (home, Path("/")) or d in out:
            continue
        out.append(d)
    return out


def missing_outputs(report, values: dict, cwd: Optional[Path],
                    changed: Optional[list] = None) -> list[tuple[str, str]]:
    """Output files filled in the form that this run never wrote: [(label, path)].
    An old file from a previous run that wasn't touched counts as not written."""
    from ..analyzer.inputs import SAVE_WORDS
    from .command import expand_home
    values = expand_home(report, values)
    touched = {os.path.realpath(c.path) for c in (changed or [])}
    out = []
    for f in report.inputs:
        v = values.get(f.name)
        if not v or not isinstance(v, str) or f.widget not in ("file", "folder", "text"):
            continue
        if not SAVE_WORDS.search(f.name):
            continue
        p = Path(v).expanduser()
        if not p.is_absolute() and cwd:
            p = Path(cwd) / p
        if not p.exists() or (changed is not None and p.is_file()
                              and os.path.realpath(p) not in touched):
            out.append((f.label, str(p)))
    return out


_COMPLAINT = re.compile(
    r"^(error\b|usage:|specify\b|please (provide|specify|enter|give|supply)|invalid\b|missing\b|"
    r"could ?n[o']t\b|can ?n[o']t\b|cannot\b|no such\b|not found\b|failed\b|unable to\b|"
    r"you must\b|must (provide|specify)\b)|\berror:", re.I)


def complaint(output: str) -> Optional[str]:
    """A script that exits 'successfully' after only printing an error (bad input, missing file).
    Returns that line, or None."""
    lines = [strip_ansi(x).strip() for x in output.replace("\r", "\n").splitlines()]
    lines = [x for x in lines if x]
    if not lines or len(lines) > 25:
        return None  # long runs did real work; one error line among many isn't the story
    last = _LOG_PREFIX.sub("", lines[-1]).strip()
    return last[:160] if _COMPLAINT.search(last) else None
