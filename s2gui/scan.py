"""Folder scan: find every runnable tool in a folder. Reads code, never runs it.

A folder like ~/tools usually holds two kinds of things:
- projects (a cloned repo, anything with pyproject.toml / requirements.txt / .git): one tool each,
  its best entry script, with the other candidates kept as alternatives
- loose scripts: each one that has a main block or takes input is its own tool
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .analyzer import analyze
from .analyzer.deps import ORIGIN_FILE
from .analyzer.report import Report
from .intake import SKIP_DIRS, Entry, find_entries

PROJECT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", ".git", ORIGIN_FILE)
EXTRA_SKIP = {"tests", "test", "testing", "examples", "example", "samples", "benchmarks", "migrations",
              "fixtures", "lib", "libs", "vendor", "third_party", "Lib", "Scripts"}
MAX_DEPTH = 4
MAX_TOOLS = 150
MAX_DIRS = 4000


@dataclass
class Tool:
    path: Path                         # the script to run
    name: str
    score: int
    reasons: list[str]
    project: Optional[Path] = None     # set when it's the entry of a project folder
    others: list[Entry] = field(default_factory=list)
    report: Optional[Report] = None
    error: str = ""                    # couldn't be analyzed

    @property
    def ready(self) -> bool:
        return self.report is not None and self.report.can_run and self.report.runs_on_its_own

    @property
    def problem(self) -> str:
        """Why it won't run, in one line ('' if it will)."""
        if self.error:
            return self.error
        r = self.report
        if r is None:
            return "couldn't read it"
        for b in r.bugs:
            if b.blocking:
                return b.message
        if not r.runs_on_its_own:
            return "only defines functions, nothing runs"
        return ""

    def where(self, root: Path) -> str:
        try:
            return str(self.path.relative_to(root))
        except ValueError:
            return str(self.path)


@dataclass
class ScanResult:
    root: Path
    tools: list[Tool]
    files_seen: int = 0
    seconds: float = 0.0
    truncated: bool = False


def is_project(d: Path) -> bool:
    return any((d / m).exists() for m in PROJECT_MARKERS)


COLLECTION_MIN = 6


def looks_like_collection(d: Path) -> bool:
    """A repo that is a shelf of separate scripts (one folder each), not one program.

    Not a package (no pyproject/setup/__init__), and at least COLLECTION_MIN subfolders that
    each hold their own loose .py files."""
    if any((d / m).exists() for m in ("pyproject.toml", "setup.py", "setup.cfg", "__init__.py")):
        return False
    n = 0
    try:
        subs = [x for x in d.iterdir() if x.is_dir() and not x.is_symlink()]
    except OSError:
        return False
    for sub in subs:
        if _skip_dir(sub.name) or _is_venv(sub) or (sub / "__init__.py").exists():
            continue
        try:
            if any(f.suffix == ".py" for f in sub.iterdir() if f.is_file()):
                n += 1
        except OSError:
            continue
        if n >= COLLECTION_MIN:
            return True
    return False


def _project_name(d: Path) -> str:
    """A downloaded repo's folder is 'owner__repo__ref'; its name is the repo's."""
    try:
        info = json.loads((d / ORIGIN_FILE).read_text())
        repo = str(info.get("title") or "").split("/")[-1].split("@")[0].split(" ")[0]
        if repo:
            return repo
    except (OSError, ValueError):
        pass
    parts = d.name.split("__")
    return parts[1] if len(parts) == 3 and parts[1] else d.name


def _is_venv(d: Path) -> bool:
    return (d / "pyvenv.cfg").exists() or (d / "bin" / "activate").exists() or (d / "Scripts" / "activate.bat").exists()


def _skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name in EXTRA_SKIP or name.startswith(".") or name.endswith(".egg-info")


def scan_folder(root: Path | str, log: Callable[[str], None] = lambda s: None,
                analyze_tools: bool = True, cancel=None) -> ScanResult:
    t0 = time.time()
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"{root} isn't a folder")
    tools: list[Tool] = []
    files_seen = 0
    truncated = False

    def add_project(d: Path) -> None:
        name = _project_name(d)
        entries = find_entries(d, name)
        if entries and entries[0].score > 0:
            best = entries[0]
            tools.append(Tool(best.path, name, best.score, best.reasons, project=d,
                              others=[e for e in entries[1:6] if e.score > 0]))

    if is_project(root) and not looks_like_collection(root):
        add_project(root)
        files_seen = sum(1 for _ in root.rglob("*.py"))
    else:
        dirs_seen = 0
        for cur, dirnames, filenames in os.walk(root):
            if cancel is not None and cancel.is_set():
                break
            here = Path(cur)
            depth = len(here.relative_to(root).parts)
            dirs_seen += 1
            if dirs_seen > MAX_DIRS:
                truncated = True
                break
            keep = []
            for dn in sorted(dirnames):
                sub = here / dn
                if _skip_dir(dn) or sub.is_symlink() or _is_venv(sub):
                    continue
                if is_project(sub):
                    log(f"📦 {sub.relative_to(root)}")
                    add_project(sub)
                    files_seen += sum(1 for _ in sub.rglob("*.py"))
                    continue  # a project is one tool: don't look inside it again
                if depth + 1 <= MAX_DEPTH:
                    keep.append(dn)
            dirnames[:] = keep
            py = [f for f in filenames if f.endswith(".py")]
            files_seen += len(py)
            if py:
                for e in find_entries(here, "", recursive=False):
                    if e.score > 0 and not (here / "__init__.py").exists():
                        tools.append(Tool(e.path, e.path.stem, e.score, e.reasons))
            if len(tools) >= MAX_TOOLS:
                truncated = True
                break

    tools = tools[:MAX_TOOLS]
    _unique_names(tools)
    if analyze_tools:
        for i, t in enumerate(tools, 1):
            if cancel is not None and cancel.is_set():
                break
            log(f"🔎 {i}/{len(tools)} {t.name}")
            try:
                t.report = analyze(str(t.path))
            except Exception as e:  # a script S2G can't even read shouldn't stop the scan
                t.error = f"couldn't analyze it ({type(e).__name__})"
    tools.sort(key=lambda t: (not t.ready, -t.score, t.name.lower()))
    return ScanResult(root, tools, files_seen, time.time() - t0, truncated)


def _unique_names(tools: list[Tool]) -> None:
    seen: dict[str, int] = {}
    for t in tools:
        k = t.name.lower()
        if k in seen:
            seen[k] += 1
            parent = t.path.parent.name
            t.name = f"{t.name} ({parent})" if parent and parent.lower() != k else f"{t.name} {seen[k]}"
        else:
            seen[k] = 1


def short_problem(t: Tool, max_len: int = 70) -> str:
    """The first sentence of why it won't run."""
    p = t.problem.split(". ")[0].rstrip(".")
    return p if len(p) <= max_len else p[:max_len - 1] + "…"


def summary(t: Tool) -> str:
    """'argparse · 7 inputs · 📦 2 packages' for lists."""
    r = t.report
    if r is None:
        return t.error or "not analyzed"
    bits = [r.interface if r.interface != "none" else "no inputs"]
    n = len(r.inputs)
    if n:
        bits.append(f"{n} input" + ("s" if n != 1 else ""))
    if r.pip_packages:
        bits.append(f"📦 {len(r.pip_packages)} package" + ("s" if len(r.pip_packages) != 1 else ""))
    return " · ".join(bits)
