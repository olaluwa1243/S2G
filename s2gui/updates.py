"""Check for updates: asks GitHub for the latest S2G release and says how to get it.

How you update depends on how S2G was installed:
  appimage : download the new .AppImage and swap it in place (one click, menu entry keeps working)
  git      : a source checkout -> git pull
  pipx     : pipx upgrade s2gui
  pip      : pip install --upgrade from GitHub
Only the GitHub API and the release's own download link are contacted. Nothing is sent about you.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import __version__, osinfo

REPO = "olaluwa1243/S2G"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases"
PIP_SPEC = f"s2gui[gui] @ git+https://github.com/{REPO}.git"
DAY = 24 * 3600


class UpdateError(Exception):
    """Couldn't check or download. The message is written for people."""


def parse_version(v: str) -> tuple[int, ...]:
    """'v1.2.0' -> (1, 2, 0). Anything after the numbers (-beta, +build) is ignored."""
    nums = re.findall(r"\d+", (v or "").lstrip("vV").split("-")[0].split("+")[0])
    return tuple(int(n) for n in nums[:3]) + (0,) * (3 - len(nums[:3]))


def is_newer(latest: str, current: str = __version__) -> bool:
    return parse_version(latest) > parse_version(current)


@dataclass
class Release:
    version: str                 # "1.1.0"
    url: str                     # release page
    notes: str = ""              # what's new (markdown, as written on GitHub)
    published: str = ""
    appimage_url: Optional[str] = None
    appimage_size: int = 0
    windows_url: Optional[str] = None     # the Windows installer (.exe)
    newer: bool = False
    assets: list[str] = field(default_factory=list)


def _get(url: str, timeout: float = 10) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"S2G/{__version__}",
                                              "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("No releases published yet (or the repository isn't public).") from e
        if e.code == 403:
            raise UpdateError("GitHub is rate-limiting update checks right now. Try again in an hour.") from e
        raise UpdateError(f"GitHub answered with an error ({e.code}).") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("Couldn't reach GitHub. Check your internet connection.") from e


def check(current: str = __version__, fetch: Callable[[str], bytes] = _get) -> Release:
    """The latest release, with .newer set if it's ahead of this copy."""
    try:
        data = json.loads(fetch(API))
    except (ValueError, TypeError) as e:
        raise UpdateError("GitHub sent back something unexpected.") from e
    tag = data.get("tag_name") or data.get("name") or ""
    if not tag:
        raise UpdateError("The latest release has no version number.")
    rel = Release(version=tag.lstrip("vV"), url=data.get("html_url") or RELEASES,
                  notes=(data.get("body") or "").strip(), published=(data.get("published_at") or "")[:10])
    arch = os.uname().machine if hasattr(os, "uname") else "x86_64"
    for a in data.get("assets") or []:
        name = a.get("name", "")
        rel.assets.append(name)
        if name.endswith(".AppImage") and arch in name and not rel.appimage_url:
            rel.appimage_url = a.get("browser_download_url")
            rel.appimage_size = int(a.get("size") or 0)
        if name.lower().endswith(".exe") and "windows" in name.lower() and not rel.windows_url:
            rel.windows_url = a.get("browser_download_url")
    rel.newer = is_newer(rel.version, current)
    return rel


# ------------------------------------------------------------------ how it was installed
def is_windows_bundle() -> bool:
    """True when running from the Windows installer / portable zip (they carry a marker next to Python)."""
    return osinfo.IS_WINDOWS and (Path(sys.prefix) / "S2G_BUNDLE").exists()


def install_kind() -> str:
    if os.environ.get("APPIMAGE") and Path(os.environ["APPIMAGE"]).is_file():
        return "appimage"
    if is_windows_bundle():
        return "windows"
    if source_root() is not None:
        return "git"
    if "pipx" in Path(sys.prefix).parts or "pipx" in sys.prefix:
        return "pipx"
    return "pip"


def source_root() -> Optional[Path]:
    root = Path(__file__).resolve().parent.parent
    return root if (root / ".git").exists() and (root / "pyproject.toml").exists() else None


def update_command(kind: Optional[str] = None) -> str:
    kind = kind or install_kind()
    if kind == "git":
        return f"git -C {source_root()} pull"
    if kind == "pipx":
        return "pipx upgrade s2gui"
    if kind == "windows":
        return ""
    if kind == "pip":
        return f'{Path(sys.executable).name} -m pip install --upgrade "{PIP_SPEC}"'
    return ""


# ------------------------------------------------------------------ AppImage self-update
def replace_appimage(url: str, target: Path, size: int = 0,
                     progress: Callable[[int, int], None] = lambda done, total: None,
                     opener=urllib.request.urlopen) -> Path:
    """Download the new AppImage next to the old one, check it, then swap it in.

    The running copy keeps working (Linux keeps the old file open); the next start uses the new one.
    """
    if not url.startswith("https://github.com/") and not url.startswith("https://objects.githubusercontent.com/"):
        raise UpdateError("Refusing to download an update from outside GitHub.")
    target = Path(target)
    if not os.access(target.parent, os.W_OK):
        raise UpdateError(f"Can't write to {target.parent}. Move the AppImage somewhere you own, "
                          "like ~/Applications, and try again.")
    fd, tmp = tempfile.mkstemp(prefix=".s2g-update-", suffix=".part", dir=target.parent)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"S2G/{__version__}"})
        with os.fdopen(fd, "wb") as out, opener(req, timeout=30) as r:
            total = int(r.headers.get("Content-Length") or size or 0)
            done = 0
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                progress(done, total)
        got = os.path.getsize(tmp)
        if (size and got != size) or got < 1_000_000:
            raise UpdateError("The download was incomplete. Nothing was changed.")
        with open(tmp, "rb") as f:
            head = f.read(16)
        if head[:4] != b"\x7fELF":
            raise UpdateError("That download isn't an AppImage. Nothing was changed.")
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
        return target
    except UpdateError:
        raise
    except (OSError, urllib.error.URLError) as e:
        raise UpdateError(f"Download failed: {e}") from e
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ------------------------------------------------------------------ "check once a day"
def due(last_check: Optional[float], now: Optional[float] = None) -> bool:
    return not last_check or (now or time.time()) - float(last_check) > DAY
