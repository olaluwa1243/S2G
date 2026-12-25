"""Built-in converters: turn one tool's output into the next tool's input. No code is run.

A chain step whose app is `convert:KIND` reads a file, pulls out one kind of thing, and writes
one value per line, ready for the next step (a `target_file`, a wordlist, a list of URLs...).
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

PREFIX = "convert:"
MAX_BYTES = 50_000_000
FIELDS = ("from", "to", "arg")

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST = re.compile(rf"\b(?:{_LABEL}\.)+[a-z]{{2,24}}\b", re.I)
IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d)(?!\.\d)")
URL = re.compile(r"https?://[^\s\"'<>)\]},]+", re.I)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}\b")
NMAP_XML_PORT = re.compile(r'<port protocol="(?:tcp|udp)" portid="(\d+)">\s*<state state="open"', re.I)
NMAP_TEXT_PORT = re.compile(r"^\s*(\d{1,5})/(?:tcp|udp)\s+open\b", re.I | re.M)
# words that look like hostnames but are file names
NOT_TLDS = {"json", "txt", "xml", "csv", "log", "py", "js", "html", "htm", "md", "yml", "yaml", "png", "jpg",
            "gif", "svg", "css", "gz", "zip", "tar", "pdf", "exe", "dll", "so", "conf", "cfg", "ini", "sh",
            "php", "asp", "aspx", "jsp", "pyc", "bak", "tmp", "lock", "toml", "rb", "go", "rs", "c", "h"}


class ConvertError(Exception):
    pass


def _uniq(items: Iterable[str]) -> list[str]:
    seen, out = set(), []
    for x in items:
        x = x.strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _hosts(text: str, arg: str) -> list[str]:
    found = [m.group(0).lower().rstrip(".") for m in HOST.finditer(text)]
    found = [h for h in found if h.rsplit(".", 1)[-1] not in NOT_TLDS and not IPV4.fullmatch(h)]
    if arg:   # e.g. arg=example.com keeps only that domain and its subdomains
        d = arg.lower().lstrip(".")
        found = [h for h in found if h == d or h.endswith("." + d)]
    return _uniq(found)


def _ips(text: str, arg: str) -> list[str]:
    return _uniq(m.group(0) for m in IPV4.finditer(text))


def _urls(text: str, arg: str) -> list[str]:
    return _uniq(m.group(0).rstrip(".;:") for m in URL.finditer(text))


def _emails(text: str, arg: str) -> list[str]:
    return _uniq(m.group(0).lower() for m in EMAIL.finditer(text))


def _ports(text: str, arg: str) -> list[str]:
    return _uniq(NMAP_XML_PORT.findall(text) + NMAP_TEXT_PORT.findall(text))


def _lines(text: str, arg: str) -> list[str]:
    return _uniq(text.splitlines())


def _walk(obj, parts: list[str]):
    if not parts:
        yield obj
        return
    head, rest = parts[0], parts[1:]
    if head == "*":
        items = obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else []
        for it in items:
            yield from _walk(it, rest)
    elif isinstance(obj, dict) and head in obj:
        yield from _walk(obj[head], rest)
    elif isinstance(obj, list) and head.isdigit() and int(head) < len(obj):
        yield from _walk(obj[int(head)], rest)
    elif isinstance(obj, list):               # a plain name applies to every item of a list
        for it in obj:
            yield from _walk(it, parts)


def _json(text: str, arg: str) -> list[str]:
    if not arg:
        raise ConvertError("The json converter needs a path in arg, like: records.*.name")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConvertError(f"That file isn't valid JSON (line {e.lineno}).")
    out = []
    for v in _walk(data, [p for p in arg.split(".") if p]):
        if isinstance(v, (dict, list)):
            continue
        if v is not None:
            out.append(str(v))
    return _uniq(out)


def _csv(text: str, arg: str) -> list[str]:
    if not arg:
        raise ConvertError("The csv converter needs a column name or number in arg.")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    if arg.isdigit():
        idx, body = int(arg) - 1, rows
        if idx < 0:
            raise ConvertError("Columns count from 1.")
    else:
        head = [h.strip().lower() for h in rows[0]]
        if arg.strip().lower() not in head:
            raise ConvertError(f"No column called {arg}. Columns: {', '.join(rows[0])}")
        idx, body = head.index(arg.strip().lower()), rows[1:]
    return _uniq(r[idx] for r in body if len(r) > idx)


def _regex(text: str, arg: str) -> list[str]:
    if not arg:
        raise ConvertError("The regex converter needs a pattern in arg. Group 1 is kept if there is one.")
    try:
        rx = re.compile(arg, re.M)
    except re.error as e:
        raise ConvertError(f"That pattern isn't valid: {e}")
    out = []
    for m in rx.finditer(text[:MAX_BYTES]):
        out.append(m.group(1) if rx.groups and m.group(1) is not None else m.group(0))
        if len(out) > 1_000_000:
            break
    return _uniq(out)


KINDS: dict[str, tuple[Callable[[str, str], list[str]], str]] = {
    "hosts": (_hosts, "hostnames (arg: keep only this domain and its subdomains)"),
    "ips": (_ips, "IPv4 addresses"),
    "urls": (_urls, "http/https links"),
    "emails": (_emails, "email addresses"),
    "ports": (_ports, "open ports from nmap output (XML or text)"),
    "lines": (_lines, "every unique line"),
    "json": (_json, "values at a path (arg like records.*.name)"),
    "csv": (_csv, "one column (arg: its name or number)"),
    "regex": (_regex, "matches of a pattern (arg: the pattern, group 1 if any)"),
}


def kind_of(app: str) -> Optional[str]:
    return app[len(PREFIX):].strip().lower() if app.lower().startswith(PREFIX) else None


def is_convert(app: str) -> bool:
    return app.lower().startswith(PREFIX)


def check_step(app: str, set_: dict) -> list[str]:
    """Problems with a convert step that can be seen without any file."""
    kind = kind_of(app)
    out = []
    if kind not in KINDS:
        return [f"I don't know the converter {kind!r}. They are: " + ", ".join(KINDS)]
    extra = [k for k in set_ if k not in FIELDS]
    if extra:
        out.append(f"a convert step only takes {', '.join(FIELDS)}, not {', '.join(extra)}")
    if not set_.get("from"):
        out.append("it needs 'from' (the file to read, usually {prev})")
    if kind in ("json", "csv", "regex") and not set_.get("arg"):
        out.append(f"the {kind} converter needs 'arg': {KINDS[kind][1]}")
    return out


def read_text(path: Path) -> str:
    """The text of a result file. A SQLite database (dnsrecon's --db, for one) is read cell by cell,
    never as raw bytes, which would glue neighbouring values together into fake hostnames.
    Any other binary file is refused."""
    head = path.read_bytes()[:4096]
    if head.startswith(b"SQLite format 3\x00"):
        import sqlite3
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                lines: list[str] = []
                tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
                for t in tables:
                    for row in con.execute(f'select * from "{t}"'):
                        lines += [str(c) for c in row if c is not None]
                return "\n".join(lines)
            finally:
                con.close()
        except sqlite3.Error as e:
            raise ConvertError(f"{path.name} is a SQLite database S2G couldn't read ({e}).")
    if b"\x00" in head:
        raise ConvertError(f"{path.name} is a binary file, not text, JSON or CSV. Point the earlier step at a "
                           f"text or JSON output field instead.")
    return path.read_text(encoding="utf-8", errors="replace")


def run(kind: str, src: str, dst: str, arg: str, work: Path) -> int:
    """Convert src into dst (inside the work folder). Returns how many items were written."""
    s, d = Path(src), Path(dst)
    try:
        d.resolve().relative_to(work.resolve())
    except ValueError:
        raise ConvertError(f"'to' must be inside the run folder ({work}). Use {{work}}/name.txt")
    if not s.is_file():
        raise ConvertError(f"There is no file to read at {s}.")
    if s.stat().st_size > MAX_BYTES:
        raise ConvertError("That file is over 50 MB, which is too much to convert here.")
    text = read_text(s)
    items = KINDS[kind][0](text, arg)
    if not items:
        raise ConvertError(f"Found no {kind} in {s.name}, so there is nothing to pass on.")
    d.parent.mkdir(parents=True, exist_ok=True)
    d.write_text("\n".join(items) + "\n", encoding="utf-8")
    return len(items)
