"""Follow thin wrappers to where a tool's options really live.

Lots of real projects ship an entry file that's just

    from dnsrecon import __main__
    __main__.main()

and `dnsrecon/__main__.py` is `from .cli import main`, and the 33 options are in
`dnsrecon/cli.py`. The form should show those 33 options, while S2G still runs the wrapper.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Optional

from .deps import project_root

MAX_DEPTH = 4
MAX_FILES = 25


def import_roots(script: Path) -> list[Path]:
    """Folders a project's own imports resolve from: the script's folder, the project root, src/."""
    script = Path(script).resolve()
    root = project_root(script)
    # inside a package, imports resolve from the folder ABOVE the top package (that's what
    # `python -m pkg` and installed commands see). theHarvester/theHarvester.py imports
    # `from theHarvester import __main__`: the package, not itself.
    top = script.parent
    while (top / "__init__.py").exists() and top.parent != top:
        top = top.parent
    out = []
    for d in (top, script.parent, root, root / "src"):
        if d.is_dir() and d not in out:
            out.append(d)
    return out


def _module_file(base: Path, dotted: str) -> Optional[Path]:
    p = base.joinpath(*dotted.split(".")) if dotted else base
    if p.with_suffix(".py").is_file():
        return p.with_suffix(".py")
    if (p / "__init__.py").is_file():
        return p / "__init__.py"
    return None


def _package_dir(path: Path) -> Path:
    return path.parent


def local_imports(tree: ast.Module, path: Path, roots: list[Path]) -> list[Path]:
    """Files in this project that `tree` (the file at `path`) imports, in source order."""
    found: list[Path] = []

    def add(p: Optional[Path]) -> None:
        if p and p not in found and p.resolve() != path.resolve():
            found.append(p)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                for r in roots:
                    f = _module_file(r, a.name)
                    if f and f.resolve() != path.resolve():
                        add(f)
                        break
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative: from .cli import main / from . import cli
                base = path.parent
                for _ in range(node.level - 1):
                    base = base.parent
                bases = [base]
                mod = node.module or ""
            else:
                bases = roots
                mod = node.module or ""
            for b in bases:
                f = _module_file(b, mod)
                if f and f.resolve() == path.resolve():
                    f = None  # a script named like its package doesn't import itself
                if not f and not mod:
                    f = None
                # "from pkg import sub" may name a submodule
                for a in node.names:
                    sub = _module_file(b, f"{mod}.{a.name}" if mod else a.name)
                    if sub:
                        add(sub)
                if f:
                    add(f)
                if f or any(_module_file(b, f"{mod}.{a.name}" if mod else a.name) for a in node.names):
                    break
    found.sort(key=lambda p: (p.name == "__init__.py",))  # real modules before package inits
    return found


def find_options(script: Path, detect) -> Optional[tuple[Path, str, list]]:
    """Breadth-first through the project's own imports; first file whose `detect(tree)` finds
    flag-style options wins. Returns (file, interface, inputs) or None."""
    script = Path(script).resolve()
    roots = import_roots(script)
    try:
        tree = ast.parse(script.read_text(errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return None
    queue = [(p, 1) for p in local_imports(tree, script, roots)]
    seen = {script}
    while queue and len(seen) < MAX_FILES:
        path, depth = queue.pop(0)
        path = path.resolve()
        if path in seen:
            continue
        seen.add(path)
        try:
            sub = ast.parse(path.read_text(errors="ignore"))
        except (OSError, SyntaxError, ValueError):
            continue
        interface, inputs = detect(sub)
        if interface in ("argparse", "optparse", "click", "typer") and inputs:
            return path, interface, inputs
        if depth < MAX_DEPTH:
            queue += [(p, depth + 1) for p in local_imports(sub, path, roots)]
    return None
