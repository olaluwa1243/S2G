"""Read a command line tool's --help text and turn it into form fields.

Works on the *text*, so it doesn't care what the tool is written in: Go (flag, cobra, urfave),
Node (commander, yargs), Java (picocli), PHP (Symfony Console), Rust (clap), plain C, Python...
It's a best guess: the form always has an "Other options" box for anything it gets wrong.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from ..analyzer.report import InputField

# options that are the tool talking about itself, not something to put in a form
SKIP_FLAGS = {"-h", "--help", "-help", "-?", "--version", "-V", "-version", "--usage", "-help-all"}

# a description starting with one of these is a yes/no switch, not a value
BOOL_VERBS = re.compile(
    r"^(enable|enables|show|shows|print|prints|display|displays|disable|disables|do not|don't|dont|"
    r"use|follow|stop|quiet|verbose|automatically|auto|colori[sz]e|ignore|skip|force|dump|silent|be |"
    r"run|allow|allows|turn|suppress|only|include|exclude|keep|reverse|treat|"
    r"output (in )?(json|xml|csv)|accept|trust|insecure|recurse|recursive)\b", re.I)
# words that say "this takes a value"
VALUE_WORDS = re.compile(
    r"\b(path|file|files|url|urls|number|name|names|string|list|value|seconds|second|ms|port|ports|host|hosts|"
    r"address|wordlist|header|headers|format|directory|folder|timeout|delay|count|size|limit|"
    r"max|min|level|depth|proxy|method|data|pattern|regex|keyword|domain|target|range|rate|"
    r"threads|extension|extensions|code|codes|key|token|user|password|agent)\b", re.I)
KNOWN_BOOLS = {"verbose", "quiet", "silent", "debug", "color", "colour", "no-color", "insecure",
               "follow-redirects", "recursion", "json", "stats", "force", "yes", "dry-run", "all"}
NO_VALUE_NAMES = {"v", "vv", "vvv", "q"}

NUMBER_META = re.compile(r"^(u?int\d*|number|num|n|count|seconds|secs|ms|milliseconds|port|"
                         r"threads|depth|level|integer|long)$", re.I)
FLOAT_META = re.compile(r"^(float\d*|double|decimal|ratio)$", re.I)
FILE_META = re.compile(r"^(file|filename|path|wordlist|infile|outfile|input|output|config|"
                       r"cfg|list|<?file>?|\w*file|\w*path)$", re.I)
DIR_META = re.compile(r"^(dir|directory|folder|\w*dir)$", re.I)
FILE_NAMES = re.compile(r"^(config|configuration|output|outfile|out|input|infile|file|wordlist|"
                        r"list|cfg|log|logfile|report|cert|key-?file|input-?file|output-?file)$", re.I)
SECRET_NAME = re.compile(r"(password|passwd|passphrase|secret|token|api[-_]?key)", re.I)

COMMAND_SECTION = re.compile(r"^(available |sub)?commands?:?$|^subcommands:?$", re.I)
SKIP_COMMANDS = {"help", "completion", "version", "man"}
NOT_POSITIONAL = {"options", "option", "flags", "flag", "command", "commands", "subcommand",
                  "args", "arguments", "arg", "...", "[options]", "[flags]", "cmd"}


@dataclass
class Parsed:
    options: list[InputField] = field(default_factory=list)
    positionals: list[InputField] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    description: str = ""

    @property
    def fields(self) -> list[InputField]:
        return self.positionals + self.options


def _label(name: str) -> str:
    text = name.replace("_", " ").replace("-", " ").strip()
    return (text[:1].upper() + text[1:]) if text else name


def _nice_label(stripped_flag: str, flag: str, desc: str) -> str:
    """-u + 'Target URL' -> 'Target URL (-u)'. Tools like ffuf only give short flags (-u, -w, -mc)."""
    if len(stripped_flag.replace("-", "")) <= 3 and desc:
        first = re.split(r"[.;(]|\s(?:e\.g\.|eg\.)|\sfor example|,\s", desc, maxsplit=1)[0].strip()
        first = re.sub(r"\s+(and|or|the|a|an|of|to|with)$", "", first, flags=re.I).strip()
        if 3 <= len(first) <= 48:
            return f"{first[:1].upper()}{first[1:]} ({flag})"
    return _label(stripped_flag.replace("-", " "))


def _section_title(line: str) -> Optional[str]:
    """'HTTP OPTIONS:' / 'Options:' / 'Flags:' at the start of a line."""
    s = line.rstrip()
    if not s or s[0].isspace() or not s.endswith(":") or len(s) > 60:
        return None
    title = s[:-1].strip()
    if not re.search(r"[A-Za-z]", title) or title.startswith("-"):
        return None
    if title.lower().startswith(("usage", "example", "examples")):
        return None
    if title.isupper():
        words = title.split()
        title = " ".join([words[0] if len(words[0]) <= 4 else words[0].capitalize()]
                         + [w.lower() for w in words[1:]])
    return title


def _split_spec(stripped: str) -> tuple[str, str]:
    """'-u, --url URL   Target' -> ('-u, --url URL', 'Target'). Two spaces or a tab end the flags."""
    m = re.search(r"\t+|\s{2,}", stripped)
    if not m:
        return stripped, ""
    return stripped[:m.start()], stripped[m.end():].strip()


def _parse_spec(spec: str) -> tuple[list[str], str, Optional[list[str]]]:
    """-> (flags, metavar, choices). Handles '-o, --out=FILE', '--port <n>', '-f string', '--x[=V]'."""
    spec = spec.strip()
    choices = None
    cm = re.search(r"\{([^{}]+)\}", spec)
    if cm:
        choices = [c.strip() for c in cm.group(1).split(",") if c.strip()]
        spec = spec.replace(cm.group(0), "VALUE")
    flags: list[str] = []
    meta = ""
    # '-v|vv|vvv' (Symfony) and '-s, --scan' alike: split on commas, pipes and spaces
    pieces = re.split(r"[,\s]+(?![^<\[]*[>\]])", spec)
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if piece.startswith("-"):
            m = re.match(r"^(-{1,2}[A-Za-z0-9?][\w.\-\[\]]*?)(?:[=\[](.*))?$", piece)
            if not m:
                continue
            flag = re.sub(r"\[no-\]", "", m.group(1)).rstrip(".")  # uv writes --verbose...
            flags.append(flag)
            if m.group(2) and not meta:
                meta = m.group(2).strip("<>[]= ")
            continue
        if "|" in piece and all(p.strip("-").isalnum() for p in piece.split("|")):
            continue
        if not meta:
            meta = piece.strip("<>[]= ")
    return flags, meta, choices


_DEFAULT = re.compile(r"[\(\[](?:default|defaults to|default is)[:\s=]+\"?'?([^\)\]\"']*)\"?'?[\)\]]", re.I)
_DEFAULT2 = re.compile(r"\bdefault(?:s to| is)?[:\s]+\"?'?([\w./:\-]+)", re.I)


def _find_default(desc: str) -> Optional[str]:
    m = _DEFAULT.search(desc) or _DEFAULT2.search(desc)
    if not m:
        return None
    d = m.group(1).strip()
    return d if d != "" else None


def _make_field(flags: list[str], meta: str, choices, desc: str, section: Optional[str],
                bare_is_bool: bool = False) -> Optional[InputField]:
    if not flags or any(f in SKIP_FLAGS for f in flags):
        return None
    long_flags = [f for f in flags if f.startswith("--")]
    flag = long_flags[0] if long_flags else flags[0]
    name = re.sub(r"[^a-z0-9]+", "_", flag.lstrip("-").lower()).strip("_") or "option"
    desc = re.sub(r"\s+", " ", desc).strip()
    default = _find_default(desc)
    dl = (default or "").lower()
    required = bool(re.search(r"[\(\[]required[\)\]]|\brequired\b\)?\.?$", desc, re.I))
    repeat = bool(re.search(r"multiple (times|\-?\w+ flags)|can be (used|specified|repeated)|"
                            r"repeatable|may be repeated|multiple .{0,20}accepted|specify more than once", desc, re.I))

    if not choices:
        pv = re.search(r"possible values?:\s*([^\]\)]+)", desc, re.I)
        if pv:
            found = [c.strip().strip('"`') for c in pv.group(1).split(",") if c.strip().strip('"`')]
            if 2 <= len(found) <= 20 and all(re.fullmatch(r"[\w.\-]+", c) for c in found):
                choices = found
    if not choices:
        cm = re.search(r"choices?:\s*((?:\"?[\w.\-]+\"?(?:,\s*)?)+)", re.split(r",?\s*default", desc, maxsplit=1, flags=re.I)[0], re.I)
        if cm:
            found = [c.strip().strip('"') for c in cm.group(1).split(",") if c.strip().strip('"')]
            if 2 <= len(found) <= 20:
                choices = found
    widget, vtype, dval = "text", "str", default
    stripped_flag = flag.lstrip("-").lower()
    if choices:
        widget = "dropdown"
    elif meta:
        m = meta.strip()
        if m.lower() in ("bool", "boolean"):
            widget, vtype, dval = "checkbox", "bool", dl == "true"
        elif FLOAT_META.match(m):
            widget, vtype = "number", "float"
        elif NUMBER_META.match(m):
            widget, vtype = "number", "int"
        elif DIR_META.match(m):
            widget = "folder"
        elif FILE_META.match(m) and not SECRET_NAME.search(name):
            widget = "file"
        elif m.lower() in ("string", "str", "text", "value", "val") and not SECRET_NAME.search(name) \
                and (FILE_NAMES.match(stripped_flag) or re.search(r"\b(file|path)\b", desc, re.I)) \
                and not re.search(r"\b(name of|format|url)\b", desc, re.I):
            widget = "file"
    else:
        # no value shown. Is it a switch?
        is_bool = (bare_is_bool          # this tool writes <value> after options that take one
                   or dl in ("false", "true")
                   or stripped_flag in NO_VALUE_NAMES
                   or stripped_flag in KNOWN_BOOLS
                   or (not desc)
                   or (BOOL_VERBS.match(desc) and not VALUE_WORDS.search(desc.split(".")[0][:40]))
                   or (not VALUE_WORDS.search(desc) and not default))
        if is_bool:
            widget, vtype, dval = "checkbox", "bool", dl == "true"
        elif default and re.fullmatch(r"-?\d+", default):
            widget, vtype = "number", "int"
        elif re.search(r"\b(file|path|wordlist)\b", desc, re.I) and not re.search(
                r"\b(url|name of|format|extension)\b", desc, re.I):
            widget = "file"
    if widget == "text" and SECRET_NAME.search(name):
        widget = "password"
    if vtype == "int" and dval is not None:
        try:
            dval = int(dval)
        except (TypeError, ValueError):
            dval = None
    elif vtype == "float" and dval is not None:
        try:
            dval = float(dval)
        except (TypeError, ValueError):
            dval = None
    if choices and widget != "checkbox":
        widget = "dropdown"
    if widget == "dropdown":
        dval = default if default in (choices or []) else None
    if widget in ("file", "folder", "password") or (widget == "text" and dval in ("", None)):
        dval = None if widget != "text" else dval
    if widget == "checkbox":
        vtype = "bool"
    return InputField(
        name=name, label=_nice_label(stripped_flag, flag, desc), source="help", widget=widget,
        required=required, default=dval, choices=choices, help=desc, flag=flag, value_type=vtype,
        repeat=repeat and widget != "checkbox", section=section)


def _positionals_from_usage(text: str) -> list[InputField]:
    """Pick '<target>' and '[file]' words out of the 'Usage:' line."""
    out: list[InputField] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:usage|usage of [^:]*)\s*:?\s*(.*)$", line, re.I)
        if not m:
            continue
        rest = m.group(1) or ""
        if not rest.strip():  # "Usage:" alone; the command is on the lines below
            block = []
            for nxt in lines[i + 1:]:
                if not nxt.strip() or not nxt[0].isspace():
                    break
                block.append(nxt.strip())
            rest = " ".join(block[:1])
        words = re.findall(r"<[^<>]+>(?:\.\.\.)?|\[[^\[\]]+\](?:\.\.\.)?", rest)
        pos = 0
        for w in words:
            multi = w.endswith("...")
            core = w.rstrip(".").strip("<>[]").strip()
            if (core.lower() in NOT_POSITIONAL or core.startswith("-") or "|" in core
                    or core.lower().startswith(("option", "flag", "command", "sub"))
                    or " " in core.strip() or "=" in core):
                continue
            if not re.fullmatch(r"[A-Za-z][\w\-]*", core):
                continue
            name = re.sub(r"[^a-z0-9]+", "_", core.lower()).strip("_")
            optional = w.startswith("[")
            widget = "file" if FILE_META.match(core) else ("folder" if DIR_META.match(core) else "text")
            pos += 1
            out.append(InputField(name=name, label=_label(core.replace("_", " ")), source="help",
                                  widget=widget, required=not optional, flag=None, position=pos,
                                  multiple=multi, value_type="str", help=""))
        break
    seen: set[str] = set()
    uniq = []
    for f in out:
        if f.name not in seen:
            seen.add(f.name)
            uniq.append(f)
    return uniq


def _commands(lines: list[str]) -> list[str]:
    """Names listed under 'Commands:' / 'Available Commands:' (cobra, commander, click-style)."""
    names: list[str] = []
    in_block = False
    for line in lines:
        if not line.strip():
            if in_block and names:
                in_block = False if not line.startswith(" ") else in_block
            continue
        if not line[0].isspace():
            in_block = bool(COMMAND_SECTION.match(line.strip().rstrip(":") + ":")) or \
                       bool(COMMAND_SECTION.match(line.strip()))
            continue
        if in_block:
            m = re.match(r"^\s+([a-z][\w\-]*)(?:\s|$)", line)
            if m and m.group(1) not in SKIP_COMMANDS and m.group(1) not in names:
                names.append(m.group(1))
    return names[:40]


def parse(text: str) -> Parsed:
    """Turn --help output into form fields."""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r", "")
    lines = text.split("\n")
    result = Parsed()
    section: Optional[str] = None
    pending: Optional[dict] = None
    raws: list[dict] = []
    seen: set[str] = set()

    for line in lines:
        title = _section_title(line)
        if title is not None:
            section = title
            pending = None
            continue
        stripped = line.strip()
        if not stripped:
            continue
        is_opt = bool(re.match(r"^\s+-{1,2}[A-Za-z0-9?]", line)) and not re.match(r"^\s+-{3,}", line)
        # a wrapped description: a deeper-indented line right after an option
        if pending is not None and not is_opt:
            indent = len(line) - len(line.lstrip())
            if indent >= 4 or line.startswith("\t"):
                pending["desc"] = (pending["desc"] + " " + re.sub(r"\s+", " ", stripped)).strip()
                continue
            pending = None
        if not is_opt:
            continue
        spec, desc = _split_spec(stripped)
        flags, meta, choices = _parse_spec(spec)
        if not flags or any(fl in SKIP_FLAGS for fl in flags):
            pending = None
            continue
        raw = {"flags": flags, "meta": meta, "choices": choices, "desc": desc, "section": section}
        key = re.sub(r"[^a-z0-9]+", "_", ([x for x in flags if x.startswith("--")] or flags)[0].lstrip("-").lower())
        if key in seen:
            pending = None
            continue
        seen.add(key)
        raws.append(raw)
        pending = raw
    with_value = sum(1 for r in raws if r["meta"] or r["choices"])
    bare_is_bool = bool(raws) and with_value / len(raws) >= 0.2
    for raw in raws:
        f = _make_field(raw["flags"], raw["meta"], raw["choices"], raw["desc"], raw["section"], bare_is_bool)
        if f is not None:
            result.options.append(f)
    result.positionals = _positionals_from_usage(text)
    result.commands = _commands(lines)
    for ln in lines:
        s = ln.strip()
        if s and not s.lower().startswith(("usage", "-")) and len(s) > 12 and ":" not in s[:12]:
            result.description = s[:160]
            break
    return result
