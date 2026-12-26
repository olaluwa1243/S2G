"""Did a step that "worked" actually find anything? A step can exit 0 and still have scanned zero hosts or
written an empty file. This turns that into a plain-words warning so a chain never claims a win on nothing."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

# things tools print when they ran fine and found nothing
EMPTY_OUTPUT = [
    (re.compile(r"\(0 hosts up\)", re.I), "it found no live hosts (nmap says 0 hosts up)"),
    (re.compile(r"\b0 IP addresses?\b", re.I), "it scanned 0 hosts"),
    (re.compile(r"\b0 hosts? (?:scanned|up|found)\b", re.I), "it found 0 hosts"),
    (re.compile(r"\bno (?:results?|hosts?|subdomains?|records?|open ports?) (?:were )?found\b", re.I), "it reported no results"),
    (re.compile(r"\b(?:found|discovered)\s+0\s+(?:results?|hosts?|subdomains?|records?|urls?|emails?)\b", re.I), "it found nothing"),
    (re.compile(r"🔀 0 \w+ →"), "the converter found nothing to pass on"),
]
MAX_READ = 5_000_000


def _empty_file(path: Path) -> Optional[bool]:
    """True if the file holds nothing useful, False if it holds something, None if we can't tell."""
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return True
    if size > MAX_READ:
        return False
    try:
        from . import convert
        text = convert.read_text(path)
    except Exception:
        return None            # binary or unreadable: don't guess
    text = text.strip()
    if not text:
        return True
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return False
        return data in (None, [], {}, "", 0)
    return False


def assess(status: str, files: list[str], output: str = "") -> str:
    """A short reason if a step that finished OK looks empty, else ''."""
    if status != "ok":
        return ""
    for rx, why in EMPTY_OUTPUT:
        if rx.search(output or ""):
            return why
    results = [Path(f) for f in files if Path(f).name not in ("chain.log", "run.json")
               and not Path(f).name.startswith("report.")]
    if results:
        verdicts = [_empty_file(p) for p in results]
        if verdicts and all(v is True for v in verdicts):
            names = ", ".join(p.name for p in results[:2])
            return f"what it wrote ({names}) is empty"
    return ""
