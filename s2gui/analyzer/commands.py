"""Which argparse subcommands are active, given what the user picked.

A CLI like `r2s scan <target>` has a subcommand picker (a dropdown) and options that only
belong to one subcommand. Only the options of the chosen subcommand count: they are shown,
checked and passed on. Nested subcommands ("remote add") work the same way."""
from __future__ import annotations

from typing import Any, Iterable


def child_path(parent: str | None, name: str) -> str:
    return f"{parent or ''} {name}".strip()


def active_paths(fields: Iterable, values: dict[str, Any]) -> set[str]:
    """{""} plus the path of every subcommand the user has picked, following nesting."""
    fields = list(fields)
    active = {""}
    changed = True
    while changed:
        changed = False
        for f in fields:
            if not getattr(f, "selector", False) or (f.command or "") not in active:
                continue
            v = values.get(f.name)
            if v in (None, ""):
                continue
            p = child_path(f.command, str(v))
            if p not in active:
                active.add(p)
                changed = True
    return active


def is_active(f, active: set[str]) -> bool:
    return not getattr(f, "command", None) or f.command in active
