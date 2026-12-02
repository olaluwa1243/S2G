"""Phase 4: bring scripts in from GitHub (and plain links) without running anything.

    src = parse_link("https://github.com/owner/repo")
    got = fetch(src, log=print)
    got.folder, got.entries[0].path   # pick one, then analyze() it like any local script

Supported links:
    owner/repo                                   (shorthand)
    https://github.com/owner/repo[.git]          whole repo (default branch)
    https://github.com/owner/repo/tree/<ref>[/sub/folder]
    https://github.com/owner/repo/blob/<ref>/path/to/script.py   one file (+ its requirements)
    https://raw.githubusercontent.com/owner/repo/<ref>/path.py   same as blob
    https://gist.github.com/[user/]<id>          every file in the gist
    https://anything/else/script.py              a single .py file

Nothing downloaded is executed or imported. Archives are extracted with strict
checks (no absolute paths, no "..", no links, size and file-count caps).
"""
from __future__ import annotations

import ast
import io
import json
import re
import shutil
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from .. import __version__
from ..analyzer.deps import ORIGIN_FILE

Log = Callable[[str], None]

# Overridable so tests can point at a local server.
GITHUB = "https://github.com"
RAW = "https://raw.githubusercontent.com"
API = "https://api.github.com"

MAX_FILE_BYTES = 5 * 1024 * 1024          # a single script
MAX_ARCHIVE_BYTES = 150 * 1024 * 1024     # compressed repo download
MAX_EXTRACT_BYTES = 500 * 1024 * 1024     # everything unpacked
MAX_FILES = 20_000
TIMEOUT = 30

SKIP_DIRS = {".git", ".github", "venv", ".venv", "env", "node_modules", "build", "dist",
             "__pycache__", "site-packages", ".tox", ".eggs", "docs", "doc"}
LOW_DIRS = {"tests", "test", "examples", "example", "samples", "benchmarks", "scripts_old", "legacy"}
SKIP_FILES = {"setup.py", "conftest.py", "__init__.py", "noxfile.py", "fabfile.py", "manage.py"}
MAIN_NAMES = {"main", "cli", "app", "run", "start", "tool", "gui", "__main__"}


class FetchError(Exception):
    """Something the user should read, in plain English."""


class Cancelled(FetchError):
    pass


@dataclass
class Source:
    kind: str                     # repo | file | gist | url
    url: str                      # what the user pasted (normalized)
    owner: str = ""
    repo: str = ""
    ref: str = ""                 # branch / tag / commit; "" = default branch
    path: str = ""                # sub-folder (repo) or file path (file)
    gist_id: str = ""

    @property
    def title(self) -> str:
        if self.kind in ("repo", "file"):
            t = f"{self.owner}/{self.repo}"
            if self.path:
                t += f"/{self.path}"
            return t
        if self.kind == "gist":
            return f"gist {self.gist_id[:10]}"
        return self.url.rsplit("/", 1)[-1]

    @property
    def slug(self) -> str:
        if self.kind in ("repo", "file"):
            parts = [self.owner, self.repo, self.ref or "default"]
            if self.kind == "file":
                parts.append(PurePosixPath(self.path).stem)
            elif self.path:
                parts.append(self.path)
        elif self.kind == "gist":
            parts = ["gist", self.gist_id]
        else:
            u = urllib.parse.urlparse(self.url)
            parts = [u.netloc, PurePosixPath(u.path).stem]
        return re.sub(r"[^A-Za-z0-9._-]+", "-", "__".join(parts))[:120]


@dataclass
class Entry:
    path: Path
    score: int
    reasons: list[str] = field(default_factory=list)

    def rel(self, root: Path) -> str:
        try:
            return str(self.path.relative_to(root))
        except ValueError:
            return self.path.name


@dataclass
class Fetched:
    source: Source
    folder: Path                  # project root on disk
    entries: list[Entry]          # best first
    notes: list[str] = field(default_factory=list)
    bytes: int = 0
    seconds: float = 0.0

    @property
    def best(self) -> Optional[Entry]:
        return self.entries[0] if self.entries else None

    @property
    def obvious(self) -> bool:
        """True when there's no real choice to make (one script, or a clear winner)."""
        if len(self.entries) == 1:
            return True
        if not self.entries:
            return False
        a, b = self.entries[0].score, self.entries[1].score
        return (a >= 8 and a - b >= 4) or (a >= 5 and a - b >= 5)


# ---------------------------------------------------------------- parsing links
_SHORT = re.compile(r"^([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})$")


def parse_link(text: str) -> Source:
    t = text.strip().strip("<>\"'")
    if not t:
        raise FetchError("Paste a GitHub link first.")
    m = _SHORT.match(t)
    if m and not t.endswith(".py"):
        return Source("repo", f"https://github.com/{t}", m.group(1), _strip_git(m.group(2)))
    if t.startswith("git@github.com:"):
        t = "https://github.com/" + t.split(":", 1)[1]
    if "://" not in t:
        t = "https://" + t
    u = urllib.parse.urlparse(t)
    if u.scheme not in ("http", "https"):
        raise FetchError("Only http(s) links are supported.")
    host = u.netloc.lower().removeprefix("www.")
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]

    if host == "github.com":
        if len(parts) < 2:
            raise FetchError("That GitHub link doesn't point to a repository.")
        owner, repo = parts[0], _strip_git(parts[1])
        if len(parts) == 2:
            return Source("repo", f"https://github.com/{owner}/{repo}", owner, repo)
        if parts[2] == "tree" and len(parts) >= 4:
            return Source("repo", t, owner, repo, parts[3], "/".join(parts[4:]))
        if parts[2] in ("blob", "raw") and len(parts) >= 5:
            return _file_source(t, owner, repo, parts[3], "/".join(parts[4:]))
        if parts[2] in ("releases", "issues", "pulls", "wiki", "actions"):
            return Source("repo", f"https://github.com/{owner}/{repo}", owner, repo)
        raise FetchError("S2G doesn't understand that GitHub link. Try the repo's main page.")

    if host == "raw.githubusercontent.com":
        if len(parts) < 4:
            raise FetchError("That raw link is incomplete.")
        owner, repo = parts[0], parts[1]
        rest = parts[2:]
        if rest[:2] == ["refs", "heads"] and len(rest) > 3:
            rest = rest[2:]
        return _file_source(t, owner, repo, rest[0], "/".join(rest[1:]))

    if host == "gist.github.com" or host == "gist.githubusercontent.com":
        gid = next((p for p in parts if re.fullmatch(r"[0-9a-f]{20,40}", p)), "")
        if not gid:
            raise FetchError("Couldn't find the gist ID in that link.")
        return Source("gist", f"https://gist.github.com/{gid}", gist_id=gid)

    if u.path.endswith(".py"):
        return Source("url", t)
    raise FetchError("S2G can fetch GitHub repos, gists, or a direct link to a .py file. "
                     "This link is none of those.")


def looks_like_link(text: str) -> bool:
    """For the CLI: is this argument a link rather than a local file?"""
    t = text.strip()
    if "://" in t or t.startswith(("github.com/", "gist.github.com/", "git@github.com:")):
        return True
    return bool(_SHORT.match(t)) and not t.endswith(".py") and not Path(t).exists()


def _strip_git(name: str) -> str:
    return name[:-4] if name.endswith(".git") else name


def _file_source(url: str, owner: str, repo: str, ref: str, path: str) -> Source:
    if not path.endswith(".py"):
        raise FetchError("That link points to a file that isn't a Python script (.py).")
    return Source("file", url, owner, repo, ref, path)


# ---------------------------------------------------------------- downloading
def _open(url: str, accept: str = "*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": f"s2g/{__version__}", "Accept": accept})
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FetchError("Not found. Check the link, or the repo might be private "
                             "(S2G can only fetch public code for now).") from None
        if e.code in (403, 429):
            raise FetchError("GitHub is rate-limiting downloads right now. Wait a bit and try again.") from None
        raise FetchError(f"The server answered with an error ({e.code}).") from None
    except urllib.error.URLError as e:
        raise FetchError(f"Couldn't connect. Check your internet connection. ({e.reason})") from None
    except TimeoutError:
        raise FetchError("The connection timed out. Check your internet and try again.") from None


def _download(url: str, limit: int, log: Log, cancel: Optional[threading.Event],
              label: str = "Downloading", accept: str = "*/*") -> bytes:
    resp = _open(url, accept)
    total = int(resp.headers.get("Content-Length") or 0)
    if total and total > limit:
        raise FetchError(f"That's too big to download ({_mb(total)}). The limit is {_mb(limit)}.")
    buf = io.BytesIO()
    t0 = last = time.time()
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Download cancelled.")
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            if buf.tell() > limit:
                raise FetchError(f"That's too big to download (over {_mb(limit)}).")
            now = time.time()
            if now - last > 1.0:
                last = now
                speed = buf.tell() / max(now - t0, 0.001)
                of = f" of {_mb(total)}" if total else ""
                log(f"   {label}: {_mb(buf.tell())}{of} ({_mb(speed)}/s)")
    except TimeoutError:
        raise FetchError("The download stalled. Check your internet and try again.") from None
    finally:
        resp.close()
    return buf.getvalue()


def _mb(n: float) -> str:
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


# ---------------------------------------------------------------- extracting
def safe_extract(data: bytes, dest: Path, sub: str = "") -> tuple[int, int]:
    """Extract a GitHub tarball into dest, dropping the top "repo-sha/" folder.

    Only regular files and folders are written. Returns (files, bytes).
    """
    sub_parts = [p for p in sub.strip("/").split("/") if p]
    files = written = 0
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError:
        raise FetchError("The download wasn't a valid archive.") from None
    with tf:
        for m in tf:
            parts = PurePosixPath(m.name).parts
            if len(parts) < 2:
                continue
            rel = parts[1:]
            if sub_parts:  # tree/<ref>/<sub> link: that folder becomes the project root
                if list(rel[:len(sub_parts)]) != sub_parts:
                    continue
                rel = rel[len(sub_parts):]
                if not rel:
                    continue
            if m.name.startswith("/") or ".." in rel or any(p in ("", ".") for p in rel):
                continue
            if not (m.isfile() or m.isdir()):
                continue  # symlinks, hardlinks, devices: never
            target = dest.joinpath(*rel)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            files += 1
            written += m.size
            if files > MAX_FILES:
                raise FetchError(f"The repo has more than {MAX_FILES} files. That's too big for S2G.")
            if written > MAX_EXTRACT_BYTES:
                raise FetchError(f"The repo unpacks to over {_mb(MAX_EXTRACT_BYTES)}. That's too big for S2G.")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            with src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            target.chmod(0o644)  # nothing downloaded is executable
    return files, written


# ---------------------------------------------------------------- choosing the script
def find_entries(root: Path, repo_name: str = "", hint: str = "", limit: int = 3000,
                 recursive: bool = True) -> list[Entry]:
    """Every .py file that looks runnable, best guess first. recursive=False: only root's own files."""
    readme = ""
    for name in ("README.md", "README.rst", "README.txt", "README", "readme.md"):
        p = root / name
        if p.is_file():
            readme = p.read_text(errors="ignore")[:200_000]
            break
    scripts_from_pyproject = _pyproject_scripts(root)
    norm_repo = re.sub(r"[^a-z0-9]", "", repo_name.lower())

    out: list[Entry] = []
    seen = 0
    for p in sorted(root.rglob("*.py") if recursive else root.glob("*.py")):
        rel = p.relative_to(root)
        dirs = rel.parts[:-1]
        if any(d in SKIP_DIRS or d.startswith(".") for d in dirs):
            continue
        name = p.name
        if name in SKIP_FILES or name.startswith("test_") or name.endswith("_test.py"):
            if not (hint and str(rel) == hint):
                continue
        seen += 1
        if seen > limit:
            break
        try:
            if p.stat().st_size > 1_000_000:
                continue
            text = p.read_text(errors="ignore")
        except OSError:
            continue

        score, why = 0, []
        if hint and str(rel) == hint:
            score += 100
            why.append("the file you linked")
        if re.search(r"""if\s+__name__\s*==\s*['"]__main__['"]""", text):
            score += 5
            why.append("has a main block")
        if re.search(r"\b(argparse|click|typer|fire)\b|sys\.argv|\b(raw_)?input\(", text):
            score += 3
            why.append("takes input")
        stem = p.stem.lower()
        if stem in MAIN_NAMES:
            score += 3
            why.append(f"named {p.name}")
        if norm_repo and re.sub(r"[^a-z0-9]", "", stem) == norm_repo:
            score += 4
            why.append("named after the repo")
        rel_posix = rel.as_posix()
        if readme and re.search(rf"python3?\s+(\./)?{re.escape(rel_posix)}\b", readme):
            score += 4
            why.append("the README runs it")
        elif readme and re.search(rf"python3?\s+\S*{re.escape(name)}\b", readme):
            score += 2
            why.append("mentioned in the README")
        cmd = scripts_from_pyproject.get(rel_posix)
        if cmd:
            score += 5
            why.append(f"the project's `{cmd}` command")
            if norm_repo and re.sub(r"[^a-z0-9]", "", cmd.lower()) == norm_repo:
                score += 4  # of several commands, the one named after the project is the main one
                why.append("its main command")
            if readme and re.search(rf"(^|\s|`)(uv run |pipx run |poetry run )?{re.escape(cmd)}(\s|`|$)",
                                    readme, re.M):
                score += 4
                why.append("the README uses it")
        if norm_repo and dirs and re.sub(r"[^a-z0-9]", "", dirs[-1].lower()) == norm_repo \
                and name == "__main__.py":
            score += 3  # src/you_get/__main__.py in the you-get repo: `python -m you_get`
            why.append("runs the main package")
        if DEV_HELPER.search(p.stem):
            score -= 5
            why.append("looks like a developer helper")
        delegated = None
        if "takes input" not in why and (score > 0 or name == "__main__.py") and \
                re.search(r"^\s*(from|import)\s", text, re.M):
            try:
                from ..analyzer.follow import find_options
                from ..analyzer.inputs import flag_options
                hit = find_options(p, flag_options)
            except Exception:
                hit = None
            if hit:
                delegated = hit[0]
                score += 3
                try:
                    why.append(f"takes input (options in {hit[0].relative_to(root)})")
                except ValueError:
                    why.append("takes input")
        score -= len(dirs)
        if any(d.lower() in LOW_DIRS for d in dirs):
            score -= 4
        elif any(d.lower() in DEV_DIRS for d in dirs):
            score -= 2
        in_package = (p.parent / "__init__.py").exists()
        if name == "__main__.py" and not delegated and not re.search(r"\b(argparse|click|typer)\b", text):
            score -= 4  # usually a one-line wrapper; the real options live in another file
        elif re.search(r"^\s*from\s+\.", text, re.M) and not in_package:
            score -= 4  # relative imports outside a package can't work at all
        if score > 0 or (hint and str(rel) == hint):
            out.append(Entry(p, score, why))

    if not out and recursive:  # nothing looked runnable: offer every top-level file
        out = [Entry(p, 0, []) for p in sorted(root.glob("*.py")) if p.name not in SKIP_FILES]
    out.sort(key=lambda e: (-e.score, len(e.path.parts), e.path.name))
    return out


def _pyproject_scripts(root: Path) -> dict[str, str]:
    """[project.scripts] targets as file paths -> command name ("pkg.cli:main" -> "pkg/cli.py")."""
    p = root / "pyproject.toml"
    if not p.is_file():
        return {}
    try:
        import tomllib
        data = tomllib.loads(p.read_text(errors="ignore"))
    except Exception:
        return {}
    out: dict[str, str] = {}
    scripts = dict(data.get("project", {}).get("scripts", {}) or {})
    scripts.update(data.get("tool", {}).get("poetry", {}).get("scripts", {}) or {})
    for cmd, target in scripts.items():
        if not isinstance(target, str):
            continue
        mod = target.split(":")[0]
        for f in (mod.replace(".", "/") + ".py", "src/" + mod.replace(".", "/") + ".py",
                  mod.replace(".", "/") + "/__main__.py"):
            out.setdefault(f, cmd)
    return out


# helpers that build docs/releases for the project's developers, not the tool itself
DEV_HELPER = re.compile(r"^(generate|gen|build|bump|release|make|update|sync|lint|format|setup|conf|"
                        r"conftest|noxfile|tasks|fabfile|docs?|publish|deploy|changelog|version)(_|$)", re.I)
DEV_DIRS = {"tools", "dev", "ci", "docs", "doc", "scripts", ".github", "utils", "hack", "contrib"}


# ---------------------------------------------------------------- main entry
def downloads_dir() -> Path:
    from ..envbuilder import data_dir
    d = data_dir() / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d


REUSE_DAYS = 7


def _reuse(src: Source, root: Path, log: Log) -> Optional[Fetched]:
    """A copy downloaded in the last week is reused instead of downloading it again."""
    origin = root / ORIGIN_FILE
    try:
        age = time.time() - origin.stat().st_mtime
        info = json.loads(origin.read_text())
    except (OSError, ValueError):
        return None
    if age > REUSE_DAYS * 86400 or info.get("url") != src.url:
        return None
    hint = ""
    if src.kind == "file" and src.path:
        hint = src.path if (root / src.path).is_file() else PurePosixPath(src.path).name
    elif src.kind not in ("repo", "gist"):
        hint = PurePosixPath(urllib.parse.urlparse(src.url).path).name
    entries = find_entries(root, src.repo, hint)
    if not entries:
        from .. import native
        entries = native.find_entries(root, src.repo)
    if not entries:
        return None
    when = "today" if age < 86400 else f"{int(age // 86400)} day(s) ago"
    log(f"♻️  Using the copy downloaded {when} (add --fresh to download it again)")
    return Fetched(src, root, entries, list(info.get("notes") or []), 0, 0.0)


# A file that gives away what a project is written in, checked in the repo's top folders.
LANGUAGE_MARKERS = [
    ("go.mod", "Go"), ("Cargo.toml", "Rust"), ("package.json", "JavaScript (Node)"),
    ("composer.json", "PHP"), ("pom.xml", "Java"), ("build.gradle", "Java"),
    ("build.gradle.kts", "Java"), ("Gemfile", "Ruby"),
]


def detect_other_language(root: Path) -> str:
    """Name the language of a project that isn't Python, or "" when it can't tell."""
    found: dict[str, str] = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if len(rel.parts) > 3 or any(d in SKIP_DIRS or d.startswith(".") for d in rel.parts[:-1]):
            continue
        for marker, lang in LANGUAGE_MARKERS:
            if p.name == marker and p.is_file():
                found.setdefault(lang, str(rel))
    if found:  # the shallowest marker wins
        return min(found, key=lambda lang: len(Path(found[lang]).parts))
    return ""


def _no_python_message(root: Path) -> str:
    lang = detect_other_language(root)
    if lang:
        return (f"That looks like a {lang} project, and S2G only runs Python tools for now. "
                "Try a Python one, like sherlock-project/sherlock.")
    return "Downloaded it, but there are no Python scripts in there."


def _native_entries(src: Source, root: Path, notes: list[str], log: Log, cancel, sizes: list) -> list[Entry]:
    """No Python in the project: look for a ready-to-run program, or download the latest release's."""
    from .. import native
    from ..native import releases
    found = native.find_entries(root, src.repo)
    if not found and src.kind == "repo" and detect_other_language(root):
        try:
            size, note = releases.fetch_release(src, root / "release", log, cancel)
        except Cancelled:
            raise
        except FetchError as e:
            raise FetchError(f"That looks like a {detect_other_language(root)} project. S2G runs Python scripts "
                             f"and ready-made programs, and couldn't get one here: {e}") from None
        notes.append(note)
        sizes.append(size)
        try:  # keep the note with the download, so the next open shows it too
            origin = root / ORIGIN_FILE
            info = json.loads(origin.read_text())
            info["notes"] = list(info.get("notes") or []) + [note]
            origin.write_text(json.dumps(info, indent=2))
        except (OSError, ValueError):
            pass
        found = native.find_entries(root, src.repo)
    if not found:
        raise FetchError(_no_python_message(root))
    return found


def fetch(src: Source, log: Log = lambda s: None, cancel: Optional[threading.Event] = None,
          dest_root: Optional[Path] = None, fresh: bool = False) -> Fetched:
    """Download src into its own folder and list the scripts in it. Runs nothing."""
    t0 = time.time()
    root = (dest_root or downloads_dir()) / src.slug
    if not fresh:
        again = _reuse(src, root, log)
        if again:
            return again
    tmp = root.with_name(root.name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    notes: list[str] = []
    hint = ""
    size = 0
    missing_local: set[str] = set()
    try:
        if src.kind == "repo":
            size = _fetch_repo(src, tmp, log, cancel)
            if src.path and not any(tmp.iterdir()):
                raise FetchError(f'The folder "{src.path}" isn\'t in that repo.')
        elif src.kind == "file":
            size, hint, needs = _fetch_repo_file(src, tmp, log, cancel)
            if needs:
                log("🔗 " + PurePosixPath(src.path).name + " uses other files from its repo ("
                    + ", ".join(sorted(needs)) + "), so S2G is getting the whole project")
                whole_dir = tmp.with_name(tmp.name + "-repo")
                shutil.rmtree(whole_dir, ignore_errors=True)
                whole_dir.mkdir()
                try:
                    whole = Source("repo", src.url, src.owner, src.repo, src.ref)
                    size += _fetch_repo(whole, whole_dir, log, cancel)
                except Cancelled:
                    shutil.rmtree(whole_dir, ignore_errors=True)
                    raise
                except FetchError as e:
                    shutil.rmtree(whole_dir, ignore_errors=True)
                    log(f"⚠️  Couldn't get the whole repo ({e}). Keeping just the file.")
                    missing_local = set(needs)
                    notes.append("This script imports other files from its repo (" + ", ".join(sorted(needs)) +
                                 ") that couldn't be downloaded, so it may fail. Try the repo link instead.")
                else:
                    shutil.rmtree(tmp)
                    whole_dir.rename(tmp)
                    hint = src.path
        elif src.kind == "gist":
            size = _fetch_gist(src, tmp, log, cancel)
        else:
            name = PurePosixPath(urllib.parse.urlparse(src.url).path).name or "script.py"
            log(f"⬇️  Downloading {name}")
            data = _download(src.url, MAX_FILE_BYTES, log, cancel)
            _check_python_text(data, name)
            (tmp / name).write_bytes(data)
            size, hint = len(data), name
        (tmp / ORIGIN_FILE).write_text(json.dumps({
            "url": src.url, "kind": src.kind, "title": src.title, "ref": src.ref,
            "fetched_at": time.strftime("%Y-%m-%d %H:%M"), "s2g": __version__,
            "notes": notes, "local": sorted(m for m in missing_local if not m.startswith("."))}, indent=2))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    if root.exists():
        shutil.rmtree(root)
    tmp.rename(root)
    entries = find_entries(root, src.repo, hint)
    if not entries:
        extra: list[int] = []
        entries = _native_entries(src, root, notes, log, cancel, extra)
        size += sum(extra)
    log(f"✅ Downloaded {_mb(size)} in {time.time() - t0:.1f}s")
    return Fetched(src, root, entries, notes, size, time.time() - t0)


def _fetch_repo(src: Source, dest: Path, log: Log, cancel) -> int:
    ref = src.ref or "HEAD"
    url = f"{GITHUB}/{src.owner}/{src.repo}/archive/{urllib.parse.quote(ref)}.tar.gz"
    log(f"⬇️  Downloading {src.owner}/{src.repo}" + (f" ({src.ref})" if src.ref else ""))
    data = _download(url, MAX_ARCHIVE_BYTES, log, cancel)
    log("📂 Unpacking (nothing is run)")
    files, _ = safe_extract(data, dest, src.path)
    log(f"   {files} files")
    return len(data)


def _fetch_repo_file(src: Source, dest: Path, log: Log, cancel) -> tuple[int, str, set[str]]:
    base = f"{RAW}/{src.owner}/{src.repo}/{urllib.parse.quote(src.ref)}"
    name = PurePosixPath(src.path).name
    log(f"⬇️  Downloading {name} from {src.owner}/{src.repo}")
    data = _download(f"{base}/{urllib.parse.quote(src.path)}", MAX_FILE_BYTES, log, cancel)
    _check_python_text(data, name)
    (dest / name).write_bytes(data)
    size = len(data)
    # its requirements: next to it first, then the repo root
    folder = str(PurePosixPath(src.path).parent)
    for cand in dict.fromkeys([f"{folder}/requirements.txt" if folder != "." else "requirements.txt",
                               "requirements.txt"]):
        try:
            req = _download(f"{base}/{urllib.parse.quote(cand)}", 256 * 1024, log, cancel)
        except Cancelled:
            raise
        except FetchError:
            continue
        (dest / "requirements.txt").write_bytes(req)
        size += len(req)
        log(f"   + {cand}")
        break
    try:  # project metadata can list dependencies too
        pp = _download(f"{base}/pyproject.toml", 256 * 1024, log, cancel)
        (dest / "pyproject.toml").write_bytes(pp)
        size += len(pp)
        log("   + pyproject.toml")
    except Cancelled:
        raise
    except FetchError:
        pass
    own = {p for p in PurePosixPath(src.path).parts[:-1]} | {src.repo, src.repo.replace("-", "_")}
    return size, name, _local_imports_missing(data, dest, own)


def _fetch_gist(src: Source, dest: Path, log: Log, cancel) -> int:
    log(f"⬇️  Downloading gist {src.gist_id[:10]}…")
    meta = json.loads(_download(f"{API}/gists/{src.gist_id}", 2 * 1024 * 1024, log, cancel,
                                accept="application/vnd.github+json"))
    size = 0
    files = meta.get("files") or {}
    for fname, info in files.items():
        safe = PurePosixPath(fname).name
        if not safe or safe.startswith("."):
            continue
        if info.get("truncated") or info.get("content") is None:
            body = _download(info["raw_url"], MAX_FILE_BYTES, log, cancel)
        else:
            body = info["content"].encode()
        (dest / safe).write_bytes(body)
        size += len(body)
    if not any(p.suffix == ".py" for p in dest.iterdir()):
        raise FetchError("That gist has no Python (.py) files.")
    return size


def _check_python_text(data: bytes, name: str) -> None:
    head = data[:2048].lstrip().lower()
    if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
        raise FetchError(f"That link gave back a web page, not the script. "
                         f"Use the file's “Raw” link instead.")
    if b"\x00" in data[:8192]:
        raise FetchError(f"{name} doesn't look like a text file.")


def _local_imports_missing(data: bytes, folder: Path, own: set[str] = frozenset()) -> set[str]:
    """Imports that are probably sibling files in the repo we didn't download."""
    import sys
    from ..analyzer.deps import IMPORT_TO_PIP, POPULAR
    try:
        tree = ast.parse(data.decode("utf-8", errors="replace"))
    except SyntaxError:
        return set()
    known = set(sys.stdlib_module_names) | set(IMPORT_TO_PIP) | {p.lower() for p in POPULAR}
    have = {p.stem for p in folder.glob("*.py")}
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            out.add("." + (node.module or ""))
        mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
        for m in mods:
            r = m.split(".")[0]
            if r in own or r.lower() in {o.lower() for o in own}:
                out.add(r)
                continue
            if r in known or r.lower() in known or r in have:
                continue
            req = folder / "requirements.txt"
            if req.exists():
                # the repo lists its packages: anything unlisted is probably one of its own files
                if not re.search(rf"^\s*{re.escape(r)}\b", req.read_text(errors="ignore"), re.I | re.M):
                    out.add(r)
            elif r in ("utils", "config", "helpers", "common", "settings", "core", "lib", "src", "models"):
                out.add(r)
    return out


def origin_of(script: Path) -> Optional[dict]:
    """Where a script came from, if S2G downloaded it."""
    d = Path(script).resolve().parent
    for _ in range(7):
        f = d / ORIGIN_FILE
        if f.is_file():
            try:
                return json.loads(f.read_text())
            except (OSError, ValueError):
                return None
        if d.parent == d:
            break
        d = d.parent
    return None
