"""S2G env builder: gives every script an isolated Python environment.

Environments are cached by (python version + package list), so two scripts
that need the same packages share one env and the second one starts instantly.

    from s2gui.envbuilder import build_env
    env = build_env(report, log=print)
    env.ok, env.python, env.failed_packages, env.missing_tools, env.vulnerabilities
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .. import osinfo
from ..analyzer.report import Report

Log = Callable[[str], None]

# system tool -> what to tell the user (Debian/Ubuntu/Kali)
APT_HINTS = {
    "ffmpeg": "sudo apt install ffmpeg",
    "ffprobe": "sudo apt install ffmpeg",
    "tesseract": "sudo apt install tesseract-ocr",
    "poppler-utils": "sudo apt install poppler-utils",
    "portaudio": "sudo apt install portaudio19-dev",
    "libmagic": "sudo apt install libmagic1",
    "git": "sudo apt install git",
    "node": "sudo apt install nodejs",
    "npm": "sudo apt install npm",
    "java": "sudo apt install default-jre",
    "nmap": "sudo apt install nmap",
    "convert": "sudo apt install imagemagick",
    "magick": "sudo apt install imagemagick",
    "pdftotext": "sudo apt install poppler-utils",
    "adb": "sudo apt install adb",
}
# tools we can't check with `which` (libraries, not programs)
_LIBRARY_TOOLS = {"portaudio", "libmagic", "GTK libraries", "MySQL client libraries"}


def data_dir() -> Path:
    base = os.environ.get("S2G_HOME") or str(osinfo.data_home() / "s2g")
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Vulnerability:
    package: str
    version: str
    ids: list[str]
    summary: str = ""


@dataclass
class EnvResult:
    ok: bool
    path: Optional[Path] = None
    python: Optional[str] = None           # interpreter to run the script with
    installed: dict[str, str] = field(default_factory=dict)  # package -> version
    failed_packages: dict[str, str] = field(default_factory=dict)  # package -> short reason
    missing_tools: dict[str, str] = field(default_factory=dict)    # tool -> install hint
    vulnerabilities: list[Vulnerability] = field(default_factory=list)
    reused: bool = False
    error: str = ""
    seconds: float = 0.0


class BlockedError(Exception):
    """Raised when the report says we shouldn't build (e.g. typosquat package)."""


# ---------------------------------------------------------------- helpers
def _env_key(packages: list[str], py: str) -> str:
    raw = py + "|" + ",".join(sorted(p.lower() for p in packages))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _venv_python(env: Path) -> Path:
    return osinfo.venv_python(env)


def _run(cmd: list[str], log: Log, timeout: int = 900,
         env: Optional[dict[str, str]] = None) -> tuple[int, str]:
    """Run a command, stream its output to log, return (code, full output)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1", **(env or {})},
                            **osinfo.hide_console_kwargs())
    out = []
    start = time.time()
    assert proc.stdout
    for line in proc.stdout:
        out.append(line)
        line = line.rstrip()
        if line:
            log("   " + line)
        if time.time() - start > timeout:
            proc.kill()
            return 124, "".join(out) + "\n[timed out]"
    return proc.wait(), "".join(out)


def _short_reason(output: str) -> str:
    low = output.lower()
    if "no matching distribution" in low or "not found in the package registry" in low \
            or "because there are no versions of" in low or "no solution found" in low:
        return "doesn't exist on PyPI (wrong name, or it was removed)"
    if "requires-python" in low or "requires a different python" in low:
        return "doesn't support this Python version"
    if "error: command" in low and "gcc" in low or "failed building wheel" in low \
            or "failed to build" in low:
        return "needs to be compiled and system build tools are missing (try: sudo apt install build-essential python3-dev)"
    if "could not resolve host" in low or "connection" in low and "error" in low or "network" in low:
        return "couldn't download it (check your internet connection)"
    for line in reversed(output.strip().splitlines()):
        if line.strip():
            return line.strip()[:200]
    return "unknown error"


def _has_uv() -> Optional[str]:
    """uv ships as a dependency of S2G; fall back to PATH, then to plain pip."""
    if os.environ.get("S2G_NO_UV"):
        return None
    try:
        from uv import find_uv_bin
        return find_uv_bin()
    except Exception:
        return shutil.which("uv")


def _pip_cmd(py: Path, uv: Optional[str]) -> list[str]:
    return [uv, "pip", "install", "--python", str(py)] if uv else [str(py), "-m", "pip", "install"]


def _list_installed(py: Path, uv: Optional[str]) -> dict[str, str]:
    cmd = [uv, "pip", "list", "--python", str(py), "--format", "json"] if uv \
        else [str(py), "-m", "pip", "list", "--format", "json"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
        return {p["name"]: p["version"] for p in json.loads(out or "[]")}
    except Exception:
        return {}


# ---------------------------------------------------------------- checks
def check_python(report: Report) -> Optional[str]:
    need = tuple(int(x) for x in report.min_python.split("."))
    if sys.version_info[:2] < need:
        return (f"This script needs Python {report.min_python} or newer, but S2G is running on "
                f"{sys.version_info.major}.{sys.version_info.minor}.")
    return None


def check_tools(tools: list[str]) -> dict[str, str]:
    missing = {}
    for t in tools:
        prog = t.split()[0]
        if t in _LIBRARY_TOOLS or prog in _LIBRARY_TOOLS:
            continue  # can't detect libraries reliably; pip failure will tell us
        if prog.startswith("browser") or prog.startswith("a "):
            continue
        if shutil.which(prog) is None:
            missing[prog] = APT_HINTS.get(prog, f"install '{prog}' with your package manager")
    return missing


def check_vulnerabilities(installed: dict[str, str], log: Log,
                          url: str = "https://api.osv.dev/v1/querybatch") -> list[Vulnerability]:
    """Ask the free OSV database about known security holes. Silently skips if offline."""
    pkgs = [(n, v) for n, v in installed.items() if n.lower() not in ("pip", "setuptools", "wheel")]
    if not pkgs:
        return []
    body = json.dumps({"queries": [
        {"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in pkgs]}).encode()
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            results = json.loads(r.read())["results"]
    except Exception:
        log("ℹ️  Couldn't reach the vulnerability database (offline?). Skipped that check.")
        return []
    vulns = []
    for (name, ver), res in zip(pkgs, results):
        ids = [v["id"] for v in res.get("vulns", [])]
        if ids:
            vulns.append(Vulnerability(name, ver, ids))
    return vulns


# ---------------------------------------------------------------- interpreter
def _inside_appimage() -> Optional[Path]:
    d = os.environ.get("APPDIR")
    return Path(d).resolve() if d and os.environ.get("APPIMAGE") else None


def base_python() -> tuple[str, dict[str, str]]:
    """The interpreter new environments are built on, plus extra env vars for uv.

    Normally that's the Python running S2G. Inside an AppImage it can't be: that
    Python lives in a temporary mount that disappears when S2G closes, which
    would leave every cached environment pointing at nothing. Use a system
    Python of the same version instead, or let uv download its own copy (kept
    in uv's cache, so it's a one-time thing).
    """
    appdir = _inside_appimage()
    if not appdir:
        return sys.executable, {}
    ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or Path(d).resolve().is_relative_to(appdir):
            continue
        cand = Path(d) / f"python{ver}"
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand), {}
    return ver, {"UV_PYTHON_PREFERENCE": "only-managed", "UV_PYTHON_DOWNLOADS": "automatic"}


# ---------------------------------------------------------------- main
def build_env(report: Report, log: Log = lambda s: None, allow_typosquats: bool = False,
              check_vulns: bool = True, extra_packages: Optional[list[str]] = None) -> EnvResult:
    t0 = time.time()

    # not Python: there's nothing to install, the program brings what it needs
    if getattr(report, "runtime", "python") != "python":
        if not report.launcher:
            why = next((b.message for b in report.bugs if b.blocking), "S2G doesn't know how to start this.")
            return EnvResult(ok=False, error=why, seconds=time.time() - t0)
        return EnvResult(ok=True, python=report.launcher[0], reused=True, seconds=time.time() - t0)

    # 0. refuse obvious traps before downloading anything
    typos = [f for f in report.security if f.category == "typosquat"]
    if typos and not allow_typosquats:
        raise BlockedError(typos[0].message)

    py_problem = check_python(report)
    if py_problem:
        return EnvResult(ok=False, error=py_problem, seconds=time.time() - t0)

    packages = report.pip_packages + list(extra_packages or [])
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    key = _env_key(packages, py_ver)
    env_path = data_dir() / "envs" / key
    py = _venv_python(env_path)
    marker = env_path / ".s2g-ready"
    uv = _has_uv()
    result = EnvResult(ok=False, path=env_path, python=str(py))

    # 1. system tools (pip can't install these)
    result.missing_tools = check_tools(report.system_tools)
    for tool, hint in result.missing_tools.items():
        log(f"🔧 Missing system tool: {tool}  →  {hint}")

    # 2. reuse a cached env if it's complete
    if marker.exists() and py.exists():
        log(f"♻️  Reusing existing environment ({key})")
        result.reused = True
        result.installed = json.loads(marker.read_text() or "{}")
        result.ok = True
        result.seconds = time.time() - t0
        return result

    # 3. create the venv
    if env_path.exists():
        shutil.rmtree(env_path)  # half-built leftovers from a crash
    env_path.parent.mkdir(parents=True, exist_ok=True)
    log(f"📁 Creating isolated environment{' with uv' if uv else ''}...")
    base, uv_env = base_python()
    if not uv and not Path(base).is_file():
        result.error = (f"S2G needs Python {base} on this computer to build tool environments "
                        + ("(install it from python.org)." if osinfo.IS_WINDOWS
                           else f"(try: sudo apt install python{base}-venv)."))
        return result
    cmd = [uv, "venv", "--quiet", "--python", base, str(env_path)] if uv \
        else [base, "-m", "venv", str(env_path)]
    code, out = _run(cmd, log, timeout=300, env=uv_env)
    if code != 0 or not py.exists():
        result.error = "Couldn't create the environment: " + _short_reason(out)
        return result

    # 4. install packages (all at once; if that fails, one by one to find the culprit)
    if packages:
        log(f"📦 Installing {len(packages)} package(s): {', '.join(packages)}")
        code, out = _run(_pip_cmd(py, uv) + packages, log)
        if code != 0:
            log("⚠️  Group install failed. Trying packages one at a time to find the problem...")
            for pkg in packages:
                c, o = _run(_pip_cmd(py, uv) + [pkg], log)
                if c != 0:
                    result.failed_packages[pkg] = _short_reason(o)
                    log(f"❌ {pkg}: {result.failed_packages[pkg]}")
    else:
        log("📦 No packages to install, built-in modules only.")

    result.installed = _list_installed(py, uv)

    # 5. known vulnerabilities in what we just installed
    if check_vulns and result.installed:
        log("🔍 Checking installed packages against the OSV vulnerability database...")
        result.vulnerabilities = check_vulnerabilities(result.installed, log)
        for v in result.vulnerabilities:
            log(f"🛡️  {v.package} {v.version} has {len(v.ids)} known security issue(s): {', '.join(v.ids[:3])}")

    result.ok = not result.failed_packages
    if result.ok:
        marker.write_text(json.dumps(result.installed))
        log(f"✅ Environment ready in {time.time() - t0:.1f}s")
    else:
        result.error = "Some packages couldn't be installed."
    result.seconds = time.time() - t0
    return result


def remove_env(path: Path) -> None:
    if path and path.exists() and data_dir() in path.parents:
        shutil.rmtree(path)


def list_envs() -> list[Path]:
    d = data_dir() / "envs"
    return sorted(p for p in d.iterdir() if p.is_dir()) if d.exists() else []
