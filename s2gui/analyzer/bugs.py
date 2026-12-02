"""Finds problems that stop a script from running, or will likely break it.

"error"   + blocking=True  -> won't run, we stop and explain
"warning"                  -> will probably break, we warn
"info"                     -> harmless, just tidy-up notes
"""
from __future__ import annotations

import ast
import re
import sys
from typing import Optional

from .astutil import build_import_map, literal, parent, resolve, src_line
from .report import Finding
from .. import osinfo

_WIN_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_USER_PATH = re.compile(r"^(/home/[^/]+/|/Users/[^/]+/)")
LINUX_ONLY_MODULES = {"fcntl", "termios", "pty", "pwd", "grp", "resource", "syslog"}
LINUX_ONLY_CALLS = {"os.fork", "os.getuid", "os.geteuid", "os.getgid", "os.getpgid", "os.killpg", "os.setsid",
                    "os.chown"}
WINDOWS_ONLY_MODULES = {"winreg", "msvcrt", "winsound", "_winapi", "win32api", "win32con",
                        "win32gui", "win32com", "pythoncom", "wmi"}


# ---------------------------------------------------------------- syntax / py2
def syntax_check(source: str) -> Optional[Finding]:
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, "<script>", "exec")
        return None
    except SyntaxError as e:
        line = (e.text or "").strip()
        msg = str(e.msg)
        if re.match(r"\s*print\s+[^(=]", line) or "Missing parentheses in call to 'print'" in msg:
            return Finding("python2", "error",
                           "This script is written for Python 2, which is no longer supported. "
                           "It uses the old `print \"...\"` style. It needs converting to Python 3 before it can run.",
                           e.lineno, line, blocking=True)
        if re.search(r"except\s+\w+\s*,\s*\w+\s*:", line):
            return Finding("python2", "error",
                           "This script uses Python 2 error-handling syntax (`except Error, e:`). "
                           "It needs converting to Python 3.", e.lineno, line, blocking=True)
        return Finding("syntax", "error",
                       f"There's a typo-level mistake in the code ({msg}) so Python can't even start it.",
                       e.lineno, line, blocking=True)


# ---------------------------------------------------------------- min python
def min_python(tree: ast.AST) -> str:
    need = (3, 0)

    def bump(v):
        nonlocal need
        need = max(need, v)

    for n in ast.walk(tree):
        if isinstance(n, ast.NamedExpr):
            bump((3, 8))
        elif isinstance(n, ast.Match):
            bump((3, 10))
        elif sys.version_info >= (3, 11) and isinstance(n, getattr(ast, "TryStar", ())):
            bump((3, 11))
        elif sys.version_info >= (3, 12) and isinstance(n, getattr(ast, "TypeAlias", ())):
            bump((3, 12))
        elif isinstance(n, ast.JoinedStr):
            bump((3, 6))
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) and _is_annotation(n):
            bump((3, 10))  # `int | None` in annotations
    return f"{need[0]}.{need[1]}"


def _is_annotation(node: ast.AST) -> bool:
    p = parent(node)
    while p is not None:
        if isinstance(p, ast.arg) and p.annotation is not None:
            return True
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)) and p.returns is not None:
            return True
        if isinstance(p, ast.AnnAssign):
            return True
        if isinstance(p, (ast.stmt,)):
            return False
        p = parent(p)
    return False


# ---------------------------------------------------------------- pyflakes
# built-ins Python 3 removed; old dual-version code still mentions them
PY2_NAMES = {"unicode", "basestring", "long", "xrange", "raw_input", "unichr", "reduce", "file",
             "execfile", "cmp", "buffer", "apply", "intern", "coerce", "reload"}


def pyflakes_findings(source: str, lines: list[str]) -> list[Finding]:
    try:
        from pyflakes import checker, messages as M
    except ImportError:
        return []
    tree = ast.parse(source)
    w = checker.Checker(tree, filename="<script>")
    out: list[Finding] = []
    for m in w.messages:
        ln = m.lineno
        code = src_line(lines, ln)
        if isinstance(m, M.UndefinedName) and m.message_args[0] in PY2_NAMES:
            name = m.message_args[0]
            out.append(Finding("python2-name", "warning",
                               f'Uses "{name}", which only exists in Python 2. Line {ln} could crash on '
                               f"Python 3, but old code often keeps it in a check that Python 3 never reaches.",
                               ln, code))
        elif isinstance(m, M.UndefinedName):
            name = m.message_args[0]
            out.append(Finding("undefined-name", "error",
                               f'The script uses "{name}" but never creates or imports it. '
                               f"It will crash with a NameError when it reaches line {ln}.",
                               ln, code, blocking=False))
        elif isinstance(m, M.UndefinedLocal):
            out.append(Finding("undefined-name", "error",
                               f'"{m.message_args[0]}" is used before it gets a value. This will crash.',
                               ln, code))
        elif isinstance(m, M.ImportStarUsage):
            continue
        elif isinstance(m, M.UnusedImport):
            mod = m.message_args[0]
            note = "" if mod.split(".")[0] in sys.stdlib_module_names else \
                " It still gets installed, which wastes time."
            out.append(Finding("unused-import", "info",
                               f"{mod} is imported but never used. Harmless.{note}", ln, code))
        elif isinstance(m, (M.RedefinedWhileUnused,)):
            out.append(Finding("redefined", "info",
                               f'"{m.message_args[0]}" is defined twice, the second one wins.', ln, code))
        elif isinstance(m, M.DuplicateArgument):
            out.append(Finding("syntax", "error", "A function has the same argument name twice.",
                               ln, code, blocking=True))
        elif isinstance(m, (M.ReturnOutsideFunction, M.YieldOutsideFunction)):
            out.append(Finding("syntax", "error", "There's a `return` outside of any function.",
                               ln, code, blocking=True))
        elif isinstance(m, M.FStringMissingPlaceholders):
            continue
        elif isinstance(m, M.IsLiteral):
            out.append(Finding("logic", "warning",
                               "Uses `is` to compare with a value; should be `==`. This can give wrong answers.",
                               ln, code))
    return out


# ---------------------------------------------------------------- environment traps
def environment_findings(tree: ast.AST, lines: list[str], interface: str) -> list[Finding]:
    out: list[Finding] = []
    aliases = build_import_map(tree)

    for node in ast.walk(tree):
        # hardcoded paths
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            if _WIN_PATH.match(v):
                out.append(Finding("hardcoded-path", "warning",
                                   f'Points to a Windows location ("{v[:60]}"). That path won\'t exist '
                                   f"on this computer. You'll need to pick the right file instead.",
                                   getattr(node, "lineno", None), src_line(lines, getattr(node, "lineno", None))))
            elif _USER_PATH.match(v):
                out.append(Finding("hardcoded-path", "warning",
                                   f'Points to someone else\'s home folder ("{v[:60]}"). It probably '
                                   f"doesn't exist on this computer.",
                                   getattr(node, "lineno", None), src_line(lines, getattr(node, "lineno", None))))

        # Windows-only modules / calls
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                if osinfo.IS_WINDOWS and m.split(".")[0] in LINUX_ONLY_MODULES:
                    top = isinstance(parent(node), ast.Module)
                    out.append(Finding("linux-only", "error",
                                       f'Uses "{m}", which only exists on Linux and Mac. '
                                       + ("The script will crash the moment it starts on Windows."
                                          if top else "This part won't work on Windows."),
                                       node.lineno, src_line(lines, node.lineno), blocking=top))
                elif not osinfo.IS_WINDOWS and m.split(".")[0] in WINDOWS_ONLY_MODULES:
                    top = isinstance(parent(node), ast.Module)
                    out.append(Finding("windows-only", "error",
                                       f'Uses "{m}", which only exists on Windows. '
                                       + ("The script will crash the moment it starts on Linux."
                                          if top else "This part won't work on Linux."),
                                       node.lineno, src_line(lines, node.lineno), blocking=top))
        if isinstance(node, ast.Call):
            fn = resolve(node.func, aliases) or ""
            if osinfo.IS_WINDOWS and fn in LINUX_ONLY_CALLS:
                out.append(Finding("linux-only", "warning",
                                   f"Uses {fn}(), which doesn't exist on Windows. This part will fail.",
                                   node.lineno, src_line(lines, node.lineno)))
            if fn == "os.startfile" and not osinfo.IS_WINDOWS:
                out.append(Finding("windows-only", "warning",
                                   "Uses os.startfile(), which only works on Windows.",
                                   node.lineno, src_line(lines, node.lineno)))
            if fn == "os.system" and node.args and literal(node.args[0]) in ("cls", "pause") and not osinfo.IS_WINDOWS:
                out.append(Finding("windows-only", "info",
                                   f'Runs the Windows command "{literal(node.args[0])}". Harmless on Linux, it just does nothing.',
                                   node.lineno, src_line(lines, node.lineno)))
            if fn == "os.system" and node.args and literal(node.args[0]) in ("clear", "reset") and osinfo.IS_WINDOWS:
                out.append(Finding("linux-only", "info",
                                   f'Runs the Linux command "{literal(node.args[0])}". On Windows it just prints a small harmless error.',
                                   node.lineno, src_line(lines, node.lineno)))

    out += _numeric_input_traps(tree, lines, aliases)

    if interface == "none":
        out.append(Finding("no-inputs", "info",
                           "No inputs detected. The script will just run as-is with no options to fill in."))
    return out


def _numeric_input_traps(tree: ast.AST, lines, aliases) -> list[Finding]:
    """x = input(...)  then  x + 5 / x * 2 / range(x)  -> crash, input() returns text."""
    out = []
    raw_vars: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and (resolve(node.value.func, aliases) or "") == "input" \
                and isinstance(node.targets[0], ast.Name):
            raw_vars[node.targets[0].id] = node.lineno
    if not raw_vars:
        return out
    flagged = set()
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.BinOp) and not isinstance(node.op, (ast.Add, ast.Mod)):
            for side, other in ((node.left, node.right), (node.right, node.left)):
                if isinstance(side, ast.Name) and side.id in raw_vars:
                    name = side.id
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            for side, other in ((node.left, node.right), (node.right, node.left)):
                if isinstance(side, ast.Name) and side.id in raw_vars and \
                        isinstance(other, ast.Constant) and isinstance(other.value, (int, float)):
                    name = side.id
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range":
            for a in node.args:
                if isinstance(a, ast.Name) and a.id in raw_vars:
                    name = a.id
        elif isinstance(node, ast.Compare):
            for side in [node.left, *node.comparators]:
                if isinstance(side, ast.Name) and side.id in raw_vars and any(
                        isinstance(c, ast.Constant) and isinstance(c.value, (int, float))
                        for c in [node.left, *node.comparators]) and any(
                        isinstance(op, (ast.Lt, ast.Gt, ast.LtE, ast.GtE)) for op in node.ops):
                    name = side.id
        if name and name not in flagged:
            flagged.add(name)
            ln = getattr(node, "lineno", None)
            out.append(Finding("input-not-converted", "warning",
                               f'"{name}" comes from input(), which always gives text, but it\'s used like a '
                               f"number. Typing 5 will crash it. (Fix: wrap it in int() or float().)",
                               ln, src_line(lines, ln)))
    return out
