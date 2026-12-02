"""Turns form values into a real command line (and a patched script for constants)."""
from __future__ import annotations

import ast
import re
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..analyzer.commands import active_paths, child_path, is_active
from ..analyzer.report import InputField, Report


class MissingValueError(ValueError):
    def __init__(self, missing: list[InputField]):
        self.missing = missing
        super().__init__("Please fill in: " + ", ".join(f.label for f in missing))


@dataclass
class Plan:
    script: Path                 # the file to actually run (may be a patched copy)
    args: list[str]              # command-line arguments after the script
    answers: list[str]           # pre-filled answers for input() prompts, in order
    cwd: Path                    # run from the script's own folder
    preview: str = ""            # human-readable command, for the "advanced" view
    notes: list[str] = field(default_factory=list)
    module: Optional[str] = None # set -> run as `python -m module` from cwd (package scripts)
    entry: Optional[str] = None  # set -> import the script and call this function (see entry_code)
    launcher: Optional[list[str]] = None  # set -> not Python: run launcher + args (a Go binary, node x.js, java -jar...)


def package_mode(script: Path) -> Optional[tuple[Path, str]]:
    """(import root, dotted module) when a file only works when run as part of its package.

    That's a file inside a package folder that uses relative imports, imports its
    own package by name (sherlock_project/sherlock.py does), or is a __main__.py.
    Plain scripts that happen to sit in a package keep running as files.
    """
    script = script.resolve()
    if not (script.parent / "__init__.py").exists():
        return None
    parts = [script.stem]
    d = script.parent
    while (d / "__init__.py").exists():
        parts.insert(0, d.name)
        d = d.parent
    if not all(p.isidentifier() for p in parts):
        return None
    try:
        text = script.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    top = parts[0]
    needs = (script.name == "__main__.py"
             or re.search(r"^\s*from\s+\.", text, re.M)
             or re.search(rf"^\s*(from|import)\s+{re.escape(top)}\b", text, re.M))
    if not needs:
        return None
    module = ".".join(parts[:-1]) if script.name == "__main__.py" else ".".join(parts)
    return d, module


def _coerce(f: InputField, v: Any) -> Any:
    if v is None or v == "":
        return None
    if f.value_type == "bool":
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "y", "on")
        return bool(v)
    if f.value_type == "int":
        return int(float(v))
    if f.value_type == "float":
        return float(v)
    return v


def _filled(f: InputField, v: Any) -> bool:
    """Did the user actually ask for this option (not just leave it at the default)?"""
    try:
        c = _coerce(f, v)
    except (TypeError, ValueError):
        return True
    if c is None:
        return False
    if f.value_type == "bool":
        return c != bool(f.default)
    return True


def _as_list(v: Any) -> list[str]:
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    if isinstance(v, str) and v.strip():
        return shlex.split(v)  # "a.jpg 'my photo.png'" -> two items
    return [str(v)]


def _tilde(v: Any) -> Any:
    if isinstance(v, str) and (v == "~" or v.startswith("~/")):
        return os.path.expanduser(v)
    if isinstance(v, (list, tuple)):
        return [_tilde(x) for x in v]
    return v


def expand_home(report: Report, values: dict[str, Any]) -> dict[str, Any]:
    """'~/x' typed into a form means your home folder, like in a terminal. Scripts never see the ~
    expanded on their own (no shell runs in between), so we do it here."""
    out = dict(values)
    for f in report.inputs:
        v = out.get(f.name)
        if f.widget in ("file", "folder") or (isinstance(v, str) and v.startswith("~/")):
            if isinstance(v, str) and f.multiple and " " in v.strip():
                v = shlex.split(v)
            out[f.name] = _tilde(v)
    return out


def anchor_relative(report: Report, values: dict[str, Any], base: Path) -> dict[str, Any]:
    """In a terminal, 'out.json' means 'here'. Scripts may run from their own folder, so file and
    folder fields typed as relative paths are pinned to where you ran s2g from."""
    def fix(v):
        if isinstance(v, (list, tuple)):
            return [fix(x) for x in v]
        if not isinstance(v, str) or not v.strip() or v == "-" or "://" in v or v.startswith("~"):
            return v
        return v if os.path.isabs(v) else str((base / v).resolve())
    out = dict(values)
    for f in report.inputs:
        if f.widget in ("file", "folder") and f.name in out:
            out[f.name] = fix(out[f.name])
    return out


def build_plan(report: Report, values: dict[str, Any], workdir: Optional[Path] = None) -> Plan:
    """values: {field.name: value}. Missing optional fields fall back to the script's defaults."""
    script = Path(report.script).resolve()
    values = expand_home(report, values)
    active = active_paths(report.inputs, values)   # subcommands the user picked ("scan", "remote add")
    live = [f for f in report.inputs if is_active(f, active)]
    missing = [f for f in live
               if f.required and f.source != "input()" and _coerce(f, values.get(f.name)) is None
               and f.default is None]
    if missing:
        raise MissingValueError(missing)

    positionals: list[tuple[int, list[str]]] = []
    flags: list[str] = []
    answers: list[str] = []
    raw_tail: list[str] = []
    constants: dict[str, Any] = {}
    notes: list[str] = []

    by_group: dict[str, list[InputField]] = {}
    for f in live:
        if f.group and f.value_type != "flagchoice" and _filled(f, values.get(f.name)):
            by_group.setdefault(f.group, []).append(f)
    for members in by_group.values():
        if len(members) > 1:
            names = ", ".join(f'"{m.label}"' for m in members)
            raise ValueError(f"The script only accepts one of {names}. Clear all but one.")

    buckets: dict[str, tuple[list, list]] = {"": (positionals, flags)}   # per subcommand: (positionals, flags)
    for f in live:
        raw = values.get(f.name)
        if f.selector:
            continue  # the chosen command word is added below, between its parent's options and its own
        ps, fl = buckets.setdefault(f.command or "", ([], []))
        try:
            v = _coerce(f, raw)
        except (TypeError, ValueError):
            raise ValueError(f'"{f.label}" needs to be a {f.value_type}, got {raw!r}')

        if f.source == "constant":
            if v is not None and v != f.default:
                constants[f.name] = v
            continue

        if f.source == "input()":
            if v is not None:
                answers.append(str(v).lower() if f.value_type == "bool" else str(v))
            continue

        if v is None:
            continue  # optional and empty -> let the script use its own default

        if f.value_type == "rawargs":  # "Other options": typed exactly as in a terminal
            try:
                raw_tail += shlex.split(str(v))
            except ValueError as e:
                raise ValueError(f'"{f.label}" has a quote that never closes ({e}).')
            continue

        if f.value_type == "flagchoice":
            flag = (f.flag_map or {}).get(v)
            if flag is None:
                raise ValueError(f'"{f.label}": {v!r} isn\'t one of the options')
            fl.append(flag)
            continue

        if f.flag is None:  # positional (argparse/click/typer/sys.argv)
            ps.append((f.position or 0, _as_list(v) if f.multiple else [str(v)]))
            continue

        if f.value_type == "bool":
            if f.source == "typer":
                fl.append(f.flag if v else "--no-" + f.flag[2:])
            elif v != bool(f.default):  # store_true default False -> pass when True; store_false inverse
                fl.append(f.flag)
            continue

        if f.repeat:  # action="append": -u a -u b
            for item in _as_list(v):
                fl += [f.flag, item]
        elif f.multiple:
            fl.append(f.flag)
            fl += _as_list(v)
        else:
            fl += [f.flag, str(v)]

    native_tool = getattr(report, "runtime", "python") != "python"
    if native_tool:
        # a command word goes first ("tool scan --fast"); other positionals go last, because many
        # tools (Go's flag package) stop reading options at the first plain word
        ordered = sorted(positionals, key=lambda p: p[0])
        first = [a for pos, vals in ordered if pos == 0 for a in vals]
        last = [a for pos, vals in ordered if pos != 0 for a in vals]
        args = first + flags + last + raw_tail
        shown_args = ["••••" if a in {str(values.get(f.name)) for f in report.inputs
                                       if f.widget == "password" and values.get(f.name) not in (None, "")} else a
                      for a in args]
        launcher = list(report.launcher)
        face = [Path(launcher[0]).name] + [Path(x).name if os.path.isabs(x) else x for x in launcher[1:]]
        return Plan(script=script, args=args, answers=[], cwd=script.parent,
                    preview=" ".join(shlex.quote(x) for x in [*face, *shown_args]),
                    notes=notes, launcher=launcher)
    def assemble(path: str) -> list[str]:
        ps, fl = buckets.get(path, ([], []))
        out = [a for _, vals in sorted(ps, key=lambda p: p[0]) for a in vals] + fl
        for sel in (f for f in live if f.selector and (f.command or "") == path):
            picked = _coerce(sel, values.get(sel.name))
            if picked is not None:   # `tool [its options] scan [scan's options]`
                out += [str(picked)] + assemble(child_path(path, str(picked)))
        return out

    args = assemble("")

    pkg = package_mode(script)
    run_script = script
    module = pkg[1] if pkg else None
    if constants:
        if pkg and script.name == "__main__.py":
            notes.append("Settings inside __main__.py can't be changed when it runs as a package. "
                         "The script's own values were used.")
        elif pkg:  # the copy has to sit inside the package so `-m` can import it
            run_script = patch_constants(script, constants, script.parent, prefix="_s2g_run_")
            module = pkg[1].rsplit(".", 1)[0] + "." + run_script.stem
        else:
            run_script = patch_constants(script, constants, workdir or script.parent)
        if run_script is not script:
            notes.append("Settings at the top of the script were changed for this run only. "
                         "Your original file wasn't touched.")

    # the preview is shown on screen and in logs: never show what was typed into a password field
    secret_vals = {str(values.get(f.name)) for f in report.inputs
                   if f.widget == "password" and values.get(f.name) not in (None, "")}
    shown = ["••••" if a in secret_vals else a for a in args]
    entry = getattr(report, "entry", None)
    if entry:
        # the file only defines main(); its installed command calls it. Do the same.
        mod = module or run_script.stem
        cwd = pkg[0] if pkg else run_script.parent
        preview = " ".join(shlex.quote(x) for x in [script.stem, *shown])
        notes.append(f"Runs {script.stem} the way its installed command does (calls {entry}()).")
        return Plan(script=run_script, args=args, answers=answers, cwd=cwd,
                    preview=preview, notes=notes, module=mod, entry=entry)
    if pkg:
        cwd = pkg[0]
        preview = " ".join(shlex.quote(x) for x in ["python", "-m", pkg[1], *shown])
        notes.append(f"Runs as part of its package (python -m {pkg[1]}), the way its authors intended.")
    else:
        cwd = script.parent
        preview = " ".join(shlex.quote(x) for x in ["python", script.name, *shown])
    return Plan(script=run_script, args=args, answers=answers, cwd=cwd,
                preview=preview, notes=notes, module=module)


def entry_code(module: str, func: str, prog: str) -> str:
    """`python -c` source that runs `module.func()` like a console-script would (sync or async)."""
    return ("import sys, asyncio, inspect\n"
            f"sys.argv[0] = {prog!r}\n"
            f"from {module} import {func} as _s2g_entry\n"
            "_r = _s2g_entry()\n"
            "if inspect.isawaitable(_r):\n"
            "    _r = asyncio.run(_r)\n"
            "sys.exit(_r)\n")



def patch_constants(script: Path, new_values: dict[str, Any], workdir: Path,
                    prefix: str = ".s2g_run_") -> Path:
    """Writes a copy of the script with ALL_CAPS settings replaced. Original stays untouched."""
    source = script.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines(keepends=True)
    tree = ast.parse(source)
    edits = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in new_values:
            v = node.value
            edits.append((v.lineno, v.col_offset, v.end_lineno, v.end_col_offset,
                          repr(new_values[node.targets[0].id])))
    # apply bottom-up so offsets stay valid
    for l1, c1, l2, c2, text in sorted(edits, reverse=True):
        if l1 == l2:
            line = lines[l1 - 1]
            lines[l1 - 1] = line[:c1] + text + line[c2:]
        else:
            first, last = lines[l1 - 1], lines[l2 - 1]
            lines[l1 - 1:l2] = [first[:c1] + text + last[c2:]]
    workdir.mkdir(parents=True, exist_ok=True)
    out = workdir / f"{prefix}{script.name}"
    out.write_text("".join(lines), encoding="utf-8")
    return out
