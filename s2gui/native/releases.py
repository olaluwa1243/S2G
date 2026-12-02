"""Get a ready-made program from a GitHub project's latest release.

Go and Rust projects (ffuf, nuclei, httpx...) publish compiled downloads on their Releases page.
S2G picks the one for this computer, unpacks it and treats the program inside like any other tool.
Nothing is built and nothing is run while downloading.
"""
from __future__ import annotations

import io
import json
import platform
import re
import tarfile
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional

OS_WORDS = {"linux": ("linux",), "darwin": ("darwin", "macos", "osx", "apple"),
            "windows": ("windows", "win64", "win32", "win")}
ARCH_WORDS = {"x86_64": ("amd64", "x86_64", "x64", "64bit", "64-bit"), "amd64": ("amd64", "x86_64", "x64", "64bit", "64-bit"),
              "aarch64": ("arm64", "aarch64"), "arm64": ("arm64", "aarch64"),
              "i686": ("386", "i386", "i686", "x86", "32bit"), "x86": ("386", "i386", "i686", "x86", "32bit")}
# things on a release page that aren't the program
JUNK = re.compile(r"(sha\d*|checksums?|\.sig|\.asc|\.pem|sbom|\.txt|\.json|\.md|\.deb|\.rpm|\.apk|\.msi|\.dmg|\.pkg|"
                  r"\.sh$|\.ps1|\.spdx|\.intoto|\.jsonl|\.sbom|cosign|source|src|\.crt|\.cert|\.minisig)", re.I)
ARCHIVE = (".tar.gz", ".tgz", ".zip")


def this_system() -> tuple[str, str]:
    system = platform.system().lower()
    return {"darwin": "darwin", "windows": "windows"}.get(system, "linux"), platform.machine().lower()


def _words_in(name: str, words: tuple[str, ...]) -> bool:
    low = name.lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", low) for w in words)


def pick_asset(assets: list[dict], system: Optional[str] = None, machine: Optional[str] = None) -> Optional[dict]:
    """The release file made for this computer, or None. Prefers a .tar.gz on Linux/Mac, .zip on Windows."""
    sys_, mach = (system, machine) if system else this_system()
    machine = machine or mach
    arch_words = ARCH_WORDS.get(machine, (machine,))
    best, best_score = None, 0
    for a in assets:
        name = str(a.get("name") or "")
        if not name or JUNK.search(name) or int(a.get("size") or 1) <= 0:
            continue
        low = name.lower()
        if low.endswith(".jar"):
            score = 30 if not any(w in low for w in ("sources", "javadoc")) else 0
        else:
            if not _words_in(low, OS_WORDS.get(sys_, (sys_,))):
                continue
            if not _words_in(low, arch_words):
                continue
            score = 50
            if low.endswith(ARCHIVE):
                score += 20 + (5 if (low.endswith(".zip") == (sys_ == "windows")) else 0)
            elif "." in low.rsplit("-", 1)[-1] and not low.endswith(".exe"):
                continue  # some other kind of file
        if score > best_score:
            best, best_score = a, score
    return best


def extract_release(data: bytes, name: str, dest: Path, max_files: int, max_bytes: int) -> int:
    """Unpack a release into dest. Only plain files, and only compiled programs become runnable."""
    from . import looks_like_program
    from ..intake import FetchError
    dest.mkdir(parents=True, exist_ok=True)
    files = written = 0

    def put(rel: str, blob_reader, size: int) -> None:
        nonlocal files, written
        parts = PurePosixPath(rel).parts
        if not parts or rel.startswith("/") or ".." in parts or any(p in ("", ".") for p in parts):
            return
        files += 1
        written += size
        if files > max_files:
            raise FetchError("That release has too many files for S2G.")
        if written > max_bytes:
            raise FetchError("That release is too big for S2G.")
        target = dest.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as out:
            out.write(blob_reader())
        # runnable only if it is a compiled program; everything else stays a plain file
        target.chmod(0o755 if looks_like_program(target) else 0o644)

    low = name.lower()
    try:
        if low.endswith((".tar.gz", ".tgz")):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
                for m in tf:
                    if m.isfile():
                        put(m.name, lambda m=m, tf=tf: tf.extractfile(m).read(), m.size)
        elif low.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if not info.is_dir():
                        put(info.filename, lambda i=info, z=zf: z.read(i), info.file_size)
        else:  # a bare program or .jar
            put(name, lambda: data, len(data))
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError):
        raise FetchError("The release download wasn't a valid archive.") from None
    return files


def fetch_release(src, dest: Path, log, cancel: Optional[threading.Event] = None) -> tuple[int, str]:
    """Download the latest release's file for this computer into dest. -> (bytes, note).

    Raises intake.FetchError with a plain-words reason when there's nothing suitable."""
    from .. import intake
    from ..intake import FetchError
    api = f"{intake.API}/repos/{src.owner}/{src.repo}/releases/latest"
    log(f"🔎 No Python here. Looking for a ready-made download on {src.owner}/{src.repo}'s Releases page")
    try:
        data = intake._download(api, 2 * 1024 * 1024, log, cancel, accept="application/vnd.github+json")
        info = json.loads(data)
    except FetchError as e:
        if "Not found" in str(e):
            raise FetchError("That project has no releases to download.") from None
        raise
    except ValueError:
        raise FetchError("GitHub's answer about the releases didn't make sense.") from None
    asset = pick_asset(info.get("assets") or [])
    if not asset:
        sys_, mach = this_system()
        raise FetchError(f"That project's latest release has no download for {sys_} on {mach}.")
    log(f"⬇️  Downloading {asset['name']}")
    blob = intake._download(asset["browser_download_url"], intake.MAX_ARCHIVE_BYTES, log, cancel)
    log("📂 Unpacking (nothing is run)")
    extract_release(blob, asset["name"], dest, intake.MAX_FILES, intake.MAX_EXTRACT_BYTES)
    tag = info.get("tag_name") or "latest"
    return len(blob), f"No Python code here, so S2G downloaded the ready-made program from the project's {tag} release."
