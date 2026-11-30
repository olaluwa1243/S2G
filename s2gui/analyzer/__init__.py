"""S2G analyzer: read a Python script, report what it needs, what's broken and what's risky.

    from s2gui.analyzer import analyze
    report = analyze("script.py")
    report.inputs, report.pip_packages, report.bugs, report.security, report.risk_level
"""
from __future__ import annotations

import ast
from pathlib import Path

from . import follow, bugs, deps, inputs, security
from .astutil import attach_parents
from .report import Dependency, Finding, InputField, Report

__all__ = ["analyze", "analyze_source", "Report", "InputField", "Finding", "Dependency"]


def analyze(path: str | Path) -> Report:
    path = Path(path)
    source = path.read_text(encoding="utf-8", errors="replace")
    return analyze_source(source, path)


def analyze_source(source: str, path: str | Path = "script.py") -> Report:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the script's own warnings aren't ours to print
        return _analyze(source, Path(path))


def _analyze(source: str, path: Path) -> Report:
    report = Report(script=str(path))
    lines = source.splitlines()

    # 1. Can Python even read it? If not, still do a best-effort security scan.
    syntax_problem = bugs.syntax_check(source)
    if syntax_problem:
        report.bugs.append(syntax_problem)
        report.security = security.scan_text(source)
        return report

    tree = ast.parse(source)
    attach_parents(tree)

    # 2. What does it need from the user?
    report.interface, report.inputs, report.runs_on_its_own = inputs.detect(tree)
    if not report.runs_on_its_own:
        report.bugs.append(Finding(
            "nothing-runs", "warning",
            "This file only defines functions and never calls them, so running it will do nothing. "
            "It's probably meant to be imported by another script.",
        ))

    # 3. What needs installing?
    report.dependencies, report.system_tools, typo = deps.detect(tree, path)
    report.security += typo

    # 2b. A thin wrapper ("from tool import __main__; __main__.main()"): the options live in
    # the project's own code. Follow the imports to find them.
    flaggy = any(f.source in ("argparse", "optparse", "click", "typer") for f in report.inputs)
    relative = any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree))
    if not flaggy and (relative or any(d.kind == "local" for d in report.dependencies)) and path.is_file():
        hit = follow.find_options(path, inputs.flag_options)
        if hit:
            src, iface, opts = hit
            prompts = [f for f in report.inputs if f.source == "input()" and not inputs.is_confirm(f)]
            report.interface, report.inputs = iface, opts + prompts
            try:
                report.options_from = str(src.relative_to(deps.project_root(path)))
            except ValueError:
                report.options_from = src.name
            report.runs_on_its_own = True
            report.bugs = [b for b in report.bugs if b.category != "nothing-runs"]

    # 4. Bugs
    report.min_python = bugs.min_python(tree)
    local = {d.import_name for d in report.dependencies if d.kind == "local"}
    for b in bugs.pyflakes_findings(source, lines):
        if b.category == "unused-import" and b.message.split(" ")[0].split(".")[0] in local:
            b.message = b.message.replace(" It still gets installed, which wastes time.", "")
        report.bugs.append(b)
    report.bugs += bugs.environment_findings(tree, lines, report.interface)

    # 5. Security
    report.security += security.scan(tree, lines)
    return report
