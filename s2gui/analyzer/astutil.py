"""Small AST helpers shared by every analyzer module."""
from __future__ import annotations

import ast
from typing import Any, Optional

_MISSING = object()


class ImportMap(ast.NodeVisitor):
    """Maps local names to the real dotted names they refer to.

    import os as o            ->  o      = os
    from shutil import rmtree ->  rmtree = shutil.rmtree
    """

    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}

    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            local = a.asname or a.name.split(".")[0]
            self.aliases[local] = a.name if a.asname else a.name.split(".")[0]

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level:  # relative import, local package
            return
        for a in node.names:
            if a.name == "*":
                continue
            self.aliases[a.asname or a.name] = f"{node.module}.{a.name}"


def build_import_map(tree: ast.AST) -> dict[str, str]:
    m = ImportMap()
    m.visit(tree)
    return m.aliases


def dotted(node: ast.AST) -> Optional[str]:
    """ast for `a.b.c` -> "a.b.c" (None if it isn't a plain dotted name)."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def resolve(node: ast.AST, aliases: dict[str, str]) -> Optional[str]:
    """Like dotted(), but expands import aliases: o.remove -> os.remove."""
    name = dotted(node)
    if not name:
        return None
    head, _, rest = name.partition(".")
    if head in aliases:
        full = aliases[head]
        return f"{full}.{rest}" if rest else full
    return name


def literal(node: Optional[ast.AST], default: Any = _MISSING) -> Any:
    """Safely evaluate a literal node; returns `default` (or None) if it isn't one."""
    if node is None:
        return None if default is _MISSING else default
    try:
        return ast.literal_eval(node)
    except Exception:
        return None if default is _MISSING else default


def kwarg(call: ast.Call, name: str) -> Optional[ast.AST]:
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def src_line(lines: list[str], lineno: Optional[int]) -> str:
    if not lineno or lineno > len(lines):
        return ""
    return lines[lineno - 1].strip()[:160]


def attach_parents(tree: ast.AST) -> None:
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            child._s2g_parent = parent  # type: ignore[attr-defined]


def parent(node: ast.AST) -> Optional[ast.AST]:
    return getattr(node, "_s2g_parent", None)


def choice_values(node: Optional[ast.AST], tree: ast.AST) -> Any:
    """choices=[...] or a name/list()/sorted()/.keys() of a module-level literal (dict -> its keys)."""
    if node is None:
        return None
    val = literal(node)
    if val is None:
        inner = node
        if isinstance(inner, ast.Call) and not inner.keywords and len(inner.args) == 1 and \
                isinstance(inner.func, ast.Name) and inner.func.id in ("list", "tuple", "sorted", "set"):
            inner = inner.args[0]
        if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and \
                inner.func.attr == "keys" and not inner.args:
            inner = inner.func.value
        if inner is not node:
            val = literal(inner)
        if val is None and isinstance(inner, ast.Name):
            for st in getattr(tree, "body", []):
                if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == inner.id
                                                      for t in st.targets):
                    val = literal(st.value)
                    if val is None and isinstance(st.value, ast.Dict):
                        val = [literal(k) for k in st.value.keys]
                        val = None if any(v is None for v in val) else val
    if isinstance(val, dict):
        val = list(val)
    if isinstance(val, (list, tuple, set)) and all(isinstance(v, (str, int, float)) for v in val):
        is_sorted = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sorted"
        return sorted(val) if isinstance(val, set) or is_sorted else list(val)
    return None
