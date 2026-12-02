"""Help for a script: its own --help output, its man page, or a manual S2G writes from the analysis.

Three sources, best first:
  1. --help   : what the script itself prints (argparse/optparse/click/typer all have it)
  2. man page : one shipped in the project (man/tool.1, docs/tool.8...) or installed on the
                system under the same name, but only if it really documents THIS tool
                (a script called test.py must not show the manual of /usr/bin/test)
  3. generated: every option S2G found, grouped by section, with types and defaults
"""
from __future__ import annotations

import dataclasses
import gzip
import html
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from ..analyzer.report import Report
from .command import Plan, build_plan

HELP_INTERFACES = {"argparse", "optparse", "click", "typer", "help"}
MAN_SECTIONS = ("1", "8", "6")
_OVERSTRIKE = re.compile(r".\x08")   # nroff bold/underline: "X\bX", "_\bX"


def has_help(report: Report) -> bool:
    """True when the script answers --help (instead of, say, starting to ask questions)."""
    return report.interface in HELP_INTERFACES


def help_plan(report: Report, workdir: Optional[Path] = None) -> Plan:
    """The script's normal run plan, with just --help as its arguments (no required fields needed)."""
    plan = build_plan(dataclasses.replace(report, inputs=[]), {}, workdir)
    plan.args = ["--help"]
    plan.answers = []
    plan.preview = (plan.preview + " --help").strip()
    return plan


# ------------------------------------------------------------------ man pages
def names(report: Report) -> list[str]:
    """Names the tool could have a man page under: sqlmap.py -> sqlmap; pkg/__main__.py -> pkg."""
    p = Path(report.script)
    out = [p.stem]
    if p.stem in ("__main__", "main", "cli", "app", "run"):
        out.insert(0, p.parent.name)
    return [n.lower() for n in dict.fromkeys(out) if n and not n.startswith("_")]


def project_pages(report: Report) -> list[Path]:
    """Man page files shipped with the project, next to the script or in man/ doc/ docs/."""
    script = Path(report.script).resolve()
    wanted = set(names(report))
    found: list[Path] = []
    for base in (script.parent, script.parent.parent):
        for sub in ("", "man", "doc", "docs", "man1", "man/man1", "share/man/man1"):
            d = base / sub if sub else base
            if not d.is_dir():
                continue
            for f in sorted(d.iterdir()):
                stem = f.name[:-3] if f.name.endswith(".gz") else f.name
                name, _, sect = stem.rpartition(".")
                if f.is_file() and name.lower() in wanted and sect[:1] in MAN_SECTIONS and f not in found:
                    found.append(f)
    return found


def _clean(text: str) -> str:
    return _OVERSTRIKE.sub("", text).replace("‐", "-")


def render_man(target: str, width: int = 100, local: bool = False) -> str:
    """Plain text of a man page (installed name, or a file with local=True). "" if man can't."""
    man = shutil.which("man")
    if not man:
        return ""
    env = {**os.environ, "MANWIDTH": str(width), "MANPAGER": "cat", "PAGER": "cat",
           "MAN_KEEP_FORMATTING": "0", "LC_ALL": os.environ.get("LC_ALL") or "C.UTF-8"}
    cmd = [man, "-l", target] if local else [man, target]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20,
                           errors="replace", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return _clean(r.stdout) if r.returncode == 0 else ""


def _flags(report: Report) -> list[str]:
    return [f.flag for f in report.inputs if f.flag and f.flag.startswith("-")]


def documents(text: str, report: Report) -> bool:
    """Does this man page describe this script? Its options have to show up in it."""
    flags = [f for f in _flags(report) if f not in ("-h", "--help")]
    if not text.strip():
        return False
    if not flags:  # nothing to compare: only trust a page that names the tool itself
        return any(re.search(rf"\b{re.escape(n)}\b", text[:400], re.I) for n in names(report))
    hits = sum(1 for f in flags if re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", text))
    return hits >= min(3, len(flags)) or hits / len(flags) >= 0.3


@dataclasses.dataclass
class ManPage:
    title: str     # "sqlmap(1)"
    where: str     # "installed on your system" / "shipped with the project: man/tool.1"
    text: str


def find_man(report: Report, width: int = 100) -> Optional[ManPage]:
    """The best real man page for this tool, or None."""
    for f in project_pages(report):
        text = render_man(str(f), width, local=True)
        if text and documents(text, report):
            name = f.name[:-3] if f.name.endswith(".gz") else f.name
            base, _, sect = name.rpartition(".")
            try:
                rel = f.relative_to(Path(report.script).resolve().parent.parent)
            except ValueError:
                rel = f
            return ManPage(f"{base}({sect})", f"shipped with the project: {rel}", text)
    for n in names(report):
        text = render_man(n, width)
        if text and documents(text, report):
            return ManPage(f"{n}(1)", "installed on your system", text)
    return None


def read_page_file(path: Path) -> str:
    """Raw roff source of a page (for tests and debugging)."""
    data = path.read_bytes()
    return (gzip.decompress(data) if path.suffix == ".gz" else data).decode("utf-8", "replace")


# ------------------------------------------------------------------ generated
def _option_names(f) -> str:
    if f.flag:
        return f.flag
    return f"<{f.label or f.name}>"


def _value_hint(f) -> str:
    if f.value_type == "bool" or f.value_type == "flagchoice":
        return ""
    if f.choices:
        return "{" + ",".join(str(c) for c in f.choices) + "}"
    return {"int": "NUMBER", "float": "NUMBER"}.get(f.value_type, {
        "file": "FILE", "folder": "FOLDER", "password": "SECRET"}.get(f.widget, "VALUE"))


def synopsis(report: Report) -> str:
    name = names(report)[0] if names(report) else Path(report.script).stem
    parts = [name]
    for f in report.inputs:
        if f.source in ("input()", "constant"):
            continue
        if f.flag is None:
            tok = f"<{f.label or f.name}>" + ("..." if f.multiple else "")
            parts.append(tok if f.required else f"[{tok}]")
    if any(f.flag for f in report.inputs):
        parts.append("[OPTIONS]")
    return " ".join(parts)


def generated_manual(report: Report) -> str:
    """An HTML manual built from what S2G understood about the script."""
    e = html.escape
    name = names(report)[0] if names(report) else Path(report.script).stem
    out = [f"<h2>{e(name)}</h2>",
           "<p style='color:gray'>This tool has no man page, so S2G wrote this one from its code.</p>",
           f"<h3>SYNOPSIS</h3><pre>{e(synopsis(report))}</pre>"]
    cli = [f for f in report.inputs if f.source not in ("input()", "constant")]
    prompts = [f for f in report.inputs if f.source == "input()"]
    consts = [f for f in report.inputs if f.source == "constant"]

    def entry(f) -> str:
        hint = _value_hint(f)
        head = e(_option_names(f) + (" " + hint if hint and f.flag else ""))
        bits = []
        if f.help:
            bits.append(e(f.help))
        elif f.label:
            bits.append(e(f.label))
        if f.value_type == "flagchoice" and f.flag_map:
            bits.append("One of: " + ", ".join(f"<code>{e(str(k))}</code> ({e(str(v))})"
                                               for k, v in f.flag_map.items()))
        tags = []
        if f.required and f.source != "input()":
            tags.append("required")
        if f.multiple or f.repeat:
            tags.append("can take several values")
        if f.default not in (None, "", False) and f.value_type != "bool":
            tags.append(f"default: {e(str(f.default))}")
        if tags:
            bits.append("<i>" + "; ".join(tags) + "</i>")
        return f"<dt><b><code>{head}</code></b></dt><dd>{'<br>'.join(bits) or '&nbsp;'}</dd>"

    pos = [f for f in cli if f.flag is None]
    if pos:
        out.append("<h3>ARGUMENTS</h3><dl>" + "".join(entry(f) for f in pos) + "</dl>")
    sections: dict[str, list] = {"OPTIONS": []}   # ungrouped options first, like argparse
    for f in cli:
        if f.flag:
            sections.setdefault(f.section or "OPTIONS", []).append(f)
    for title, fields in sections.items():
        if not fields:
            continue
        out.append(f"<h3>{e(title.upper())}</h3><dl>" + "".join(entry(f) for f in fields) + "</dl>")
    if prompts:
        out.append("<h3>QUESTIONS IT ASKS WHILE RUNNING</h3><dl>" + "".join(entry(f) for f in prompts) + "</dl>")
    if consts:
        out.append("<h3>SETTINGS AT THE TOP OF THE SCRIPT</h3><dl>"
                   + "".join(entry(f) for f in consts) + "</dl>")
    if not report.inputs:
        out.append("<p>It doesn't take any options: it just runs.</p>")
    if report.pip_packages:
        out.append("<h3>NEEDS</h3><p>" + ", ".join(f"<code>{e(p)}</code>" for p in report.pip_packages) + "</p>")
    if report.system_tools:
        out.append("<h3>SYSTEM TOOLS</h3><p>" + ", ".join(f"<code>{e(t)}</code>" for t in report.system_tools)
                   + "</p>")
    out.append(f"<h3>FILE</h3><p><code>{e(str(report.script))}</code></p>")
    return "\n".join(out)
