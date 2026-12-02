"""Workshop mode, the logic: starter scripts and the hints that sit next to the live form.

No Qt in here, so it is easy to test. The window is s2gui/gui/workshop.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .analyzer import Report, analyze_source
from .envbuilder import data_dir

ARGPARSE_BASIC = '''"""Say hello. A first S2G tool: every option below becomes a field in the form."""
import argparse


def main():
    parser = argparse.ArgumentParser(description="Say hello to someone")
    parser.add_argument("name", help="Who to greet")
    parser.add_argument("--times", type=int, default=1, help="How many times")
    parser.add_argument("--shout", action="store_true", help="Use capital letters")
    args = parser.parse_args()
    for _ in range(args.times):
        msg = f"Hello, {args.name}!"
        print(msg.upper() if args.shout else msg)


if __name__ == "__main__":
    main()
'''

ARGPARSE_FILES = '''"""Count the lines in a file. Shows file pickers, dropdowns, numbers and checkboxes."""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Summarise a text file")
    parser.add_argument("input_file", help="The file to read")
    parser.add_argument("--output-dir", help="Where to save the summary")
    parser.add_argument("--mode", choices=["lines", "words", "chars"], default="lines",
                        help="What to count")
    parser.add_argument("--limit", type=int, default=0, help="Stop after this many lines (0 = all)")
    parser.add_argument("--verbose", action="store_true", help="Print every line as it is read")
    args = parser.parse_args()

    text = Path(args.input_file).read_text(errors="replace").splitlines()
    if args.limit:
        text = text[: args.limit]
    if args.verbose:
        print("\\n".join(text))
    counts = {"lines": len(text), "words": sum(len(t.split()) for t in text),
              "chars": sum(len(t) for t in text)}
    print(f"{args.mode}: {counts[args.mode]}")
    if args.output_dir:
        out = Path(args.output_dir) / "summary.txt"
        out.write_text(f"{args.mode}: {counts[args.mode]}\\n")
        print(f"Saved {out}")


if __name__ == "__main__":
    main()
'''

CLICK_TEMPLATE = '''"""A small click tool."""
import click


@click.command()
@click.argument("name")
@click.option("--times", default=1, help="How many times")
@click.option("--style", type=click.Choice(["plain", "loud"]), default="plain", help="How to say it")
def main(name, times, style):
    """Greet someone."""
    for _ in range(times):
        msg = f"Hello, {name}!"
        click.echo(msg.upper() if style == "loud" else msg)


if __name__ == "__main__":
    main()
'''

TYPER_TEMPLATE = '''"""A small typer tool."""
import typer


def main(name: str, times: int = 1, shout: bool = False):
    """Greet someone."""
    for _ in range(times):
        msg = f"Hello, {name}!"
        print(msg.upper() if shout else msg)


if __name__ == "__main__":
    typer.run(main)
'''

QUESTIONS_TEMPLATE = '''"""A tool that asks questions with input(). S2G turns each question into a field."""
name = input("What is your name? ")
age = int(input("How old are you? "))
print(f"Nice to meet you, {name}. Next year you will be {age + 1}.")
'''

TEMPLATES: dict[str, tuple[str, str]] = {
    "Simple options (argparse)": ("hello.py", ARGPARSE_BASIC),
    "Files, dropdowns and numbers (argparse)": ("summary.py", ARGPARSE_FILES),
    "click": ("greet_click.py", CLICK_TEMPLATE),
    "typer": ("greet_typer.py", TYPER_TEMPLATE),
    "Questions (input)": ("questions.py", QUESTIONS_TEMPLATE),
}
DEFAULT_TEMPLATE = "Simple options (argparse)"

CHEAT_SHEET = [
    ("choices=[...]", "a dropdown"),
    ("type=int or type=float", "a number box"),
    ('action="store_true"', "a checkbox"),
    ("a name ending in _file, _path or _dir", "a file or folder picker"),
    ("a name like password, token or api_key", "a hidden (masked) field"),
    ("help=\"...\"", "the explanation shown under the field"),
    ("parser.add_argument_group(...)", "a collapsible section"),
    ("required=True / no default", "a field the form insists on"),
]


@dataclass
class Hint:
    kind: str     # warn | info | tip
    text: str


def workshop_dir() -> Path:
    p = data_dir() / "workshop"
    p.mkdir(parents=True, exist_ok=True)
    return p


def new_script_path(filename: str) -> Path:
    """A path for a new script that doesn't overwrite one that is already there."""
    base = workshop_dir()
    stem, suffix = Path(filename).stem, Path(filename).suffix or ".py"
    p = base / f"{stem}{suffix}"
    n = 2
    while p.exists():
        p = base / f"{stem}-{n}{suffix}"
        n += 1
    return p


def analyze_text(source: str, name: str = "workshop.py") -> Report:
    return analyze_source(source, name)


def hints(report: Report, source: str) -> list[Hint]:
    """What the analyzer found, in words a script writer can act on."""
    out: list[Hint] = []
    for b in report.bugs:
        where = f"line {b.line}: " if b.line else ""
        out.append(Hint("warn", f"{where}{b.message}"))
    if not report.bugs or report.can_run:
        if not report.inputs:
            out.append(Hint("tip", "S2G found no options, so the form is empty. Add argparse, click or "
                            "typer options (see the first template) and each one becomes a field."))
        else:
            kinds = ", ".join(f"{n} {w}" for w, n in _count(report))
            out.append(Hint("info", f"Found {len(report.inputs)} field(s) from {report.interface}: {kinds}."))
        for f in report.inputs:
            if f.source in ("argparse", "click", "typer") and not f.help and f.value_type != "bool":
                name = f.flag or f.name
                out.append(Hint("tip", f"'{name}' has no help text. Add help=\"...\" so people know what to enter."))
            elif f.source in ("argparse", "click", "typer") and not f.help:
                out.append(Hint("tip", f"'{f.flag or f.name}' has no help text, so its checkbox has no explanation."))
    pkgs = report.pip_packages
    if pkgs:
        out.append(Hint("info", "S2G will install these for the tool: " + ", ".join(pkgs) + "."))
    if report.system_tools:
        out.append(Hint("info", "It also needs these programs on the computer: " + ", ".join(report.system_tools) + "."))
    for s in report.security:
        out.append(Hint("info", f"Risk check ({s.severity}): {s.message}"))
    if report.inputs and re.search(r"input\(", source) and report.interface != "input":
        out.append(Hint("tip", "This script mixes options with input() questions. Pick one style so the form stays simple."))
    return _merge(out)


def _merge(items: list[Hint]) -> list[Hint]:
    """The same message found in several places shows once, with a count."""
    order: dict[tuple[str, str], int] = {}
    for h in items:
        order[(h.kind, h.text)] = order.get((h.kind, h.text), 0) + 1
    return [Hint(k, t + (f" ({n} places)" if n > 1 else "")) for (k, t), n in order.items()]


def _count(report: Report) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for f in report.inputs:
        counts[f.widget] = counts.get(f.widget, 0) + 1
    return sorted(((w, n) for w, n in counts.items()), key=lambda x: -x[1])
