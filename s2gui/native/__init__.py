"""Tools that aren't Python scripts: Go and Rust programs, Node.js, Java and PHP.

S2G can't read their code the way it reads Python, so it asks the program itself: it runs
`program --help` (inside the sandbox when there is one, with no internet), reads the options
out of the text and builds the same form it builds for a Python script.

    from s2gui.native import is_native, analyze_native
    if is_native(path):
        report = analyze_native(path)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from .. import osinfo
from ..analyzer.report import Finding, InputField, Report
from . import helpparse

__all__ = ["is_native", "kind_of", "launcher_for", "analyze_native", "find_entries", "helpparse"]

EXT_KIND = {".js": "node", ".mjs": "node", ".cjs": "node", ".jar": "java", ".php": "php"}
KIND_NAME = {"node": "Node.js", "java": "Java", "php": "PHP", "program": "a program"}
HELP_FLAGS = ("--help", "-h", "-help", "help")
HELP_TIMEOUT = 8
MAX_HELP_BYTES = 400_000

# magic numbers of compiled programs: ELF, Windows PE, Mach-O (32/64, both byte orders)
_MAGIC = (b"\x7fELF", b"MZ", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe")


def _install_hint(kind: str) -> str:
    if osinfo.IS_WINDOWS:
        return {"node": "Install Node.js from https://nodejs.org",
                "java": "Install Java from https://adoptium.net",
                "php": "Install PHP from https://windows.php.net"}.get(kind, "")
    return {"node": "Install it with: sudo apt install nodejs   (Fedora: sudo dnf install nodejs)",
            "java": "Install it with: sudo apt install default-jre   (Fedora: sudo dnf install java-latest-openjdk)",
            "php": "Install it with: sudo apt install php-cli   (Fedora: sudo dnf install php-cli)"}.get(kind, "")


def kind_of(path: str | Path) -> Optional[str]:
    """'node' | 'java' | 'php' | 'program' for a tool that isn't Python, else None."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".py":
        return None
    if ext in EXT_KIND:
        return EXT_KIND[ext]
    if not p.is_file():
        return None
    try:
        with open(p, "rb") as f:
            head = f.read(256)
    except OSError:
        return None
    if head.startswith(_MAGIC):
        return "program"
    if head.startswith(b"#!"):
        first = head.split(b"\n", 1)[0].lower()
        if b"python" in first:
            return None
        if b"node" in first:
            return "node"
        if b"php" in first:
            return "php"
        return "program" if (os.access(p, os.X_OK) or osinfo.IS_WINDOWS) else None
    return None


def is_native(path: str | Path) -> bool:
    return kind_of(path) is not None


def looks_like_program(path: Path) -> bool:
    """A compiled program (or a script with a shebang) we're allowed to run directly."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head.startswith(_MAGIC)


def launcher_for(path: str | Path) -> tuple[list[str], str]:
    """The command prefix that starts this tool, and a problem in plain words ('' when fine)."""
    p = Path(path).resolve()
    kind = kind_of(p)
    if kind in ("node", "java", "php"):
        exe = {"node": shutil.which("node") or shutil.which("nodejs"),
               "java": shutil.which("java"), "php": shutil.which("php")}[kind]
        if not exe:
            return [], f"This needs {KIND_NAME[kind]} installed, and it wasn't found. {_install_hint(kind)}"
        return ([exe, "-jar", str(p)] if kind == "java" else [exe, str(p)]), ""
    if kind == "program":
        if not osinfo.IS_WINDOWS and not os.access(p, os.X_OK):
            return [], f"{p.name} isn't marked as runnable. Fix that with: chmod +x {p}"
        return [str(p)], ""
    return [], f"{p.name} isn't a program S2G knows how to start."


# ------------------------------------------------------------------ asking the program for help
def _run_help(launcher: list[str], flag: str, cwd: Path, sandboxed: bool) -> str:
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "LANG", "LC_ALL", "TERM", "SYSTEMROOT", "TEMP", "TMP")}
    env.update({"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "120"})
    scratch = tempfile.mkdtemp(prefix="s2g-help-")
    try:
        env["HOME"] = scratch
        cmd = [*launcher, flag]
        if sandboxed:
            from .. import sandbox as sb
            perms = sb.Permissions(enabled=True, network=False)
            cmd = sb.bwrap_args(perms, cwd, launcher[0], Path(scratch), chdir=cwd) + cmd
            env = sb.sandbox_env(env)
        try:
            proc = subprocess.run(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=HELP_TIMEOUT, **osinfo.hide_console_kwargs())
        except (subprocess.TimeoutExpired, OSError):
            return ""
        return proc.stdout[:MAX_HELP_BYTES].decode("utf-8", errors="replace")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def read_help(launcher: list[str], cwd: Path) -> tuple[str, bool]:
    """-> (help text, was it run in the sandbox). Tries --help, -h, -help, help."""
    from .. import sandbox as sb
    sandboxed = sb.available()
    best = ""
    for flag in HELP_FLAGS:
        text = _run_help(launcher, flag, cwd, sandboxed)
        parsed = helpparse.parse(text)
        if parsed.options or parsed.commands or parsed.positionals:
            return text, sandboxed
        if len(text) > len(best):
            best = text
    return best, sandboxed


# ------------------------------------------------------------------ the report
def _nearest(path: Path, name: str) -> Optional[Path]:
    d = path.resolve().parent
    for _ in range(6):
        if (d / name).is_file():
            return d / name
        if d.parent == d:
            break
        d = d.parent
    return None


def _missing_packages(path: Path, kind: str) -> Optional[Finding]:
    """A Node or PHP project whose dependencies were never installed will fail on its first import."""
    import json
    try:
        if kind == "node":
            pj = _nearest(path, "package.json")
            if pj and json.loads(pj.read_text(errors="ignore")).get("dependencies") \
                    and not (pj.parent / "node_modules").is_dir():
                return Finding("not-installed", "warning",
                               f"This project's packages aren't installed yet, so it will probably fail to start. "
                               f"Install them once with: cd {pj.parent} && npm install --ignore-scripts")
        elif kind == "php":
            cj = _nearest(path, "composer.json")
            if cj and json.loads(cj.read_text(errors="ignore")).get("require", {}) \
                    and not (cj.parent / "vendor").is_dir() and any(
                        k for k in json.loads(cj.read_text(errors="ignore"))["require"] if k != "php" and not k.startswith("ext-")):
                return Finding("not-installed", "warning",
                               f"This project's packages aren't installed yet, so it will probably fail to start. "
                               f"Install them once with: cd {cj.parent} && composer install --no-scripts")
    except (OSError, ValueError, AttributeError):
        pass
    return None


def extra_field() -> InputField:
    return InputField(
        name="extra_args", label="Other options", source="help", widget="text", value_type="rawargs",
        help="Anything else, typed exactly as you would in a terminal, for example: -v --rate 50. "
             "Use this for options the form doesn't have.", section="More")


def analyze_native(path: str | Path) -> Report:
    """Report for a tool that isn't Python. Never raises: problems become findings."""
    p = Path(path).resolve()
    kind = kind_of(p) or "program"
    rep = Report(script=str(p), interface="help", runtime=kind)
    launcher, problem = launcher_for(p)
    rep.launcher = launcher
    if problem:
        rep.bugs.append(Finding("runtime-missing", "error", problem, blocking=True))
        rep.inputs = [extra_field()]
        return rep

    text, sandboxed = read_help(launcher, p.parent)
    parsed = helpparse.parse(text)
    fields: list[InputField] = []
    if parsed.commands and not any(f.name == "command" for f in parsed.positionals):
        fields.append(InputField(
            name="command", label="Command", source="help", widget="dropdown", choices=parsed.commands,
            position=0, help="What this tool should do. Each command has its own options: "
                             "put them in 'Other options'.", value_type="str"))
    fields += parsed.positionals + parsed.options + [extra_field()]
    rep.inputs = fields
    if not (parsed.options or parsed.positionals or parsed.commands):
        rep.bugs.append(Finding(
            "no-help", "warning",
            "S2G couldn't read this tool's options from its --help, so the form only has 'Other options'. "
            "Type the options exactly as you would in a terminal."))
    if parsed.commands:
        rep.bugs.append(Finding(
            "subcommands", "info",
            "This tool has commands (" + ", ".join(parsed.commands[:8]) + ("…" if len(parsed.commands) > 8 else "")
            + "). Pick one above. Options that belong to a command go in 'Other options'."))
    if (miss := _missing_packages(p, kind)):
        rep.bugs.append(miss)

    what = KIND_NAME.get(kind, "a program")
    rep.security.append(Finding(
        "compiled-program", "medium",
        f"This is {what}, so S2G can't read its code the way it reads a Python script. "
        "You're trusting whoever wrote it. Downloaded tools run in the sandbox."))
    if not sandboxed:
        rep.security.append(Finding(
            "ran-help", "low",
            "S2G ran the program with --help to learn its options. There's no sandbox on this system, "
            "so that ran with your normal access."))
    return rep


# ------------------------------------------------------------------ picking the program in a folder
def find_entries(root: Path, repo_name: str = "", limit: int = 60):
    """Runnable non-Python tools in a downloaded folder, best first (an intake.Entry list)."""
    import json
    from ..intake import Entry, SKIP_DIRS
    root = Path(root)
    norm = "".join(c for c in repo_name.lower() if c.isalnum())
    found: dict[Path, Entry] = {}

    def add(p: Path, score: int, why: str) -> None:
        if p.is_file() and p not in found:
            found[p] = Entry(p, score, [why])

    seen = 0
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if len(rel.parts) > 5 or any(d in SKIP_DIRS or d.startswith(".") for d in rel.parts[:-1]):
            continue
        if not p.is_file():
            continue
        seen += 1
        if seen > 5000:
            break
        stem = "".join(c for c in p.stem.lower() if c.isalnum())
        if p.suffix.lower() == ".jar":
            if not any(w in p.name.lower() for w in ("sources", "javadoc", "tests")):
                add(p, 60 + (30 if norm and norm in stem else 0), "a Java program")
        elif looks_like_program(p) and p.suffix.lower() not in (".so", ".dll", ".dylib", ".a", ".o", ".sys"):
            add(p, 80 + (40 if norm and stem == norm else (20 if norm and norm in stem else 0))
                - len(rel.parts), "a ready-to-run program")
    # Node and PHP projects name their commands
    for top in [root] + [d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")][:5]:
        pj = top / "package.json"
        if pj.is_file():
            try:
                data = json.loads(pj.read_text(errors="ignore"))
            except ValueError:
                continue
            bins = data.get("bin")
            targets = [bins] if isinstance(bins, str) else list((bins or {}).values())
            for t in targets:
                add(top / str(t), 70, "a Node.js command from package.json")
            if not targets and isinstance(data.get("main"), str):
                add(top / data["main"], 40, "the Node.js entry file")
        cj = top / "composer.json"
        if cj.is_file():
            try:
                data = json.loads(cj.read_text(errors="ignore"))
            except ValueError:
                continue
            for t in data.get("bin") or []:
                add(top / str(t), 70, "a PHP command from composer.json")
    return sorted(found.values(), key=lambda e: (-e.score, str(e.path)))[:limit]
