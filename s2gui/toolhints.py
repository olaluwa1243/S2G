"""How to get a missing system program, written for the computer S2G is running on.

Linux: the apt command. Windows: the winget command (and S2G can run it for you).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Optional

from . import osinfo

# program -> (winget id, name people know it by)
WINGET: dict[str, tuple[str, str]] = {
    "ffmpeg": ("Gyan.FFmpeg", "FFmpeg"),
    "ffprobe": ("Gyan.FFmpeg", "FFmpeg"),
    "tesseract": ("UB-Mannheim.TesseractOCR", "Tesseract OCR"),
    "git": ("Git.Git", "Git"),
    "node": ("OpenJS.NodeJS", "Node.js"),
    "npm": ("OpenJS.NodeJS", "Node.js"),
    "java": ("EclipseAdoptium.Temurin.21.JRE", "Java"),
    "php": ("PHP.PHP.8.4", "PHP"),
    "nmap": ("Insecure.Nmap", "Nmap"),
    "docker": ("Docker.DockerDesktop", "Docker Desktop"),
    "wget": ("JernejSimoncic.Wget", "Wget"),
    "convert": ("ImageMagick.ImageMagick", "ImageMagick"),
    "magick": ("ImageMagick.ImageMagick", "ImageMagick"),
    "adb": ("Google.PlatformTools", "Android platform tools"),
    "yt-dlp": ("yt-dlp.yt-dlp", "yt-dlp"),
    "youtube-dl": ("yt-dlp.yt-dlp", "yt-dlp"),
    "pdftotext": ("oschwartz10612.Poppler", "Poppler"),
    "poppler-utils": ("oschwartz10612.Poppler", "Poppler"),
    "go": ("GoLang.Go", "Go"),
    "python": ("Python.Python.3.12", "Python"),
    "bubblewrap": ("", ""),
}
WINGET.pop("bubblewrap")

# programs Windows already has, or that S2G/Python covers
BUILT_IN_ON_WINDOWS = {"curl", "zip", "unzip", "tar"}

BUILD_TOOLS_ID = "Microsoft.VisualStudio.2022.BuildTools"


def winget_id(tool: str) -> Optional[str]:
    t = WINGET.get(tool.split()[0])
    return t[0] if t else None


def winget_command(tool: str) -> Optional[str]:
    i = winget_id(tool)
    return f"winget install -e --id {i}" if i else None


def winget_available() -> bool:
    return osinfo.IS_WINDOWS and shutil.which("winget") is not None


def hint(tool: str, apt: Optional[dict] = None) -> str:
    """One line telling the person how to install `tool` on this computer."""
    prog = tool.split()[0]
    if osinfo.IS_WINDOWS:
        if prog in BUILT_IN_ON_WINDOWS:
            return f"'{prog}' should come with Windows 10 or newer. If it's missing, update Windows."
        cmd = winget_command(prog)
        if cmd:
            return f"Install it with: {cmd}   (or let S2G do it with the button below)"
        return f"Install '{prog}' and make sure it's added to your PATH."
    return (apt or {}).get(prog, f"install '{prog}' with your package manager")


def compiler_hint() -> str:
    if osinfo.IS_WINDOWS:
        return f"try: winget install -e --id {BUILD_TOOLS_ID}   (Microsoft C++ Build Tools)"
    return "try: sudo apt install build-essential python3-dev"


def install_argv(tool: str) -> Optional[list[str]]:
    """The command that installs `tool` without asking questions, or None if S2G can't do it here."""
    i = winget_id(tool)
    if not (i and winget_available()):
        return None
    return ["winget", "install", "-e", "--id", i, "--silent",
            "--accept-package-agreements", "--accept-source-agreements"]


def refresh_path() -> None:
    """A program installed while S2G is open isn't on S2G's PATH yet: read the new PATH from Windows."""
    if not osinfo.IS_WINDOWS:
        return
    try:
        import winreg
    except ImportError:
        return
    parts: list[str] = []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, sub) as k:
                val, _ = winreg.QueryValueEx(k, "Path")
                parts.append(os.path.expandvars(val))
        except OSError:
            continue
    have = os.environ.get("PATH", "").split(os.pathsep)
    new = [p for chunk in parts for p in chunk.split(os.pathsep) if p and p not in have]
    if new:
        os.environ["PATH"] = os.pathsep.join(have + new)


def run_install(tool: str, timeout: int = 900) -> tuple[bool, str]:
    """Install a program with winget. Returns (worked, short message)."""
    argv = install_argv(tool)
    if argv is None:
        return False, "S2G can't install this one itself here."
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **osinfo.hide_console_kwargs())
    except subprocess.TimeoutExpired:
        return False, "The install took too long and was stopped."
    except OSError as e:
        return False, f"Couldn't start winget: {e}"
    out = (r.stdout or "") + (r.stderr or "")
    # 0 = installed; winget also uses a code for "already installed / no newer version"
    if r.returncode == 0 or "already installed" in out.lower() or "no available upgrade" in out.lower():
        refresh_path()
        return True, "Installed."
    last = next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "winget failed")
    return False, last[:200]
