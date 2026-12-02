"""Detects what a script needs from the user and how to ask for it.

Supported, in priority order:
  argparse, optparse, click, typer, sys.argv, input() prompts, editable top-level constants.
Also flags scripts that already have their own GUI.
"""
from __future__ import annotations

import ast
import re
from typing import Optional

from .astutil import build_import_map, choice_values, dotted, kwarg, literal, parent, resolve
from .commands import child_path
from .report import InputField

GUI_LIBS = {"tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx", "kivy",
            "pygame", "customtkinter", "flet", "dearpygui", "streamlit", "gradio"}

# A field's NAME is a strong hint; its help text only counts when it says so plainly.
_FILE_WORDS = re.compile(r"(file|path|input|output|csv|json|txt|image|img|photo|pdf|video|audio|src|dest)", re.I)
_DIR_WORDS = re.compile(r"(^|[_\s])(dir|folder|directory|outdir|tmpdir)($|[_\s])|(dir|folder)$", re.I)
_HELP_FILE = re.compile(r"\b(file|filename|file name|path to)\b", re.I)
_HELP_DIR = re.compile(r"\b(folder|directory)\b", re.I)
_SECRET_WORDS = re.compile(r"(password|passwd|passphrase|token|secret|api[_-]?key|cred|creds|credentials)$|"
                           r"(password|passwd|secret|api[_-]?key)", re.I)
# "csv_delimiter", "dump_format", "file_log_level": about a file, but not a file
_NOT_A_PATH = re.compile(r"(format|fmt|level|delim|del$|sep|separator|mode|type|encoding|charset|count|"
                         r"size|limit|max|min|ext|extension|name_?only|method|url|uri|depth|status)", re.I)

_TYPE_NAMES = {"int": "int", "float": "float", "str": "str", "bool": "bool"}


_KIND_NAMES = {"type", "mode", "kind", "method", "format", "fmt", "action", "command", "cmd",
               "level", "loglevel", "log_level", "style", "engine", "backend", "protocol"}


def _short_label(flag: str, help_text: str) -> Optional[str]:
    """'-a' with help 'Perform AXFR with standard enumeration.' -> 'Perform AXFR with standard
    enumeration (-a)'. One-letter names tell you nothing; the help does."""
    if not help_text:
        return None
    first = re.split(r"(?<=[a-z0-9)])[.;:](\s|$)|\s\(|,\s", help_text.strip(), maxsplit=1)[0].strip()
    first = re.sub(r"\s+", " ", first)
    if len(first) > 48:
        first = first[:47].rsplit(" ", 1)[0] + "…"
    return f"{first[:1].upper()}{first[1:]} ({flag})" if first else None


def guess_widget(name: str, value_type: str = "str", choices=None, help_text: str = "") -> str:
    if choices:
        return "dropdown"
    if value_type == "bool":
        return "checkbox"
    if value_type in ("int", "float"):
        return "number"
    if name.lower() in _KIND_NAMES:
        return "text"  # "type of enumeration (... using a dictionary file)" is a mode, not a path
    key = "_".join(_unglue(w) for w in _split_camel(name).replace("-", " ").replace("_", " ").split())
    key = key.replace(" ", "_").lower()
    if _SECRET_WORDS.search(key) and not re.search(r"(url|method|data|retries|file|header)", key):
        return "password"
    # a help text only hints a secret for one-letter names (-p "Password for the admin user")
    if len(name) <= 2 and re.search(r"\b(password|passphrase|api key|secret)\b", help_text, re.I):
        return "password"
    if re.search(r"(file|filename|path)$", key) and not re.search(r"(tmp|temp)_?path$", key):
        return "file"
    if re.search(r"(^|_)(dir|folder|directory|path)$|(tmp|temp)_?path$", key):
        return "folder"
    if _NOT_A_PATH.search(key):
        return "text"
    if _DIR_WORDS.search(key):
        return "folder"
    if _FILE_WORDS.search(key):
        return "file"
    # long help texts mention files in passing; only short, plain ones are a reliable hint
    if help_text and len(help_text) <= 120:
        if _HELP_FILE.search(help_text):
            return "file"
        if _HELP_DIR.search(help_text):
            return "folder"
    return "text"


# field names that mean "where to save" (save dialog in the form, writable in the sandbox)
SAVE_WORDS = re.compile(r"(output|out_|_out|dest|save|export|target_dir|outdir|report_file)", re.I)
_SAVE_HELP = re.compile(r"\b(save[sd]?|saving|write[s]?|writes|output|export[s]?|dump[s]?|store[s]?|log (to|into))\b",
                        re.I)
_READ_HELP = re.compile(r"\b(read[s]?|load[s]?|input|from (a|the) file|wordlist|dictionary|list of)\b", re.I)


def is_output(f) -> bool:
    """A file/folder field the script writes to: by its name, or its help text ('save the
    results to a JSON file'), as long as the help doesn't say it's read."""
    if SAVE_WORDS.search(f.name):
        return True
    h = f.help or ""
    return bool(_SAVE_HELP.search(h)) and not _READ_HELP.search(h)

ACRONYMS = {
    "ip": "IP", "ips": "IPs", "ipv4": "IPv4", "ipv6": "IPv6", "url": "URL", "urls": "URLs",
    "uri": "URI", "api": "API", "json": "JSON", "csv": "CSV", "xml": "XML", "yaml": "YAML",
    "html": "HTML", "http": "HTTP", "https": "HTTPS", "pdf": "PDF", "id": "ID", "ids": "IDs",
    "ble": "BLE", "mdns": "mDNS", "dns": "DNS", "ns": "NS", "dnssec": "DNSSEC", "axfr": "AXFR", "mx": "MX", "txt": "TXT", "srv": "SRV", "tcp": "TCP", "udp": "UDP", "ssl": "SSL",
    "tls": "TLS", "ssh": "SSH", "ftp": "FTP", "mac": "MAC", "oui": "OUI", "cidr": "CIDR",
    "lan": "LAN", "wifi": "Wi-Fi", "iot": "IoT", "usb": "USB", "cpu": "CPU", "gpu": "GPU",
    "ai": "AI", "llm": "LLM", "sql": "SQL", "db": "DB", "os": "OS", "fps": "FPS", "dpi": "DPI",
    "utc": "UTC", "uuid": "UUID", "jwt": "JWT", "smtp": "SMTP", "rss": "RSS", "gif": "GIF",
    "jpg": "JPG", "jpeg": "JPEG", "png": "PNG", "mp3": "MP3", "mp4": "MP4", "ocr": "OCR",
    "vpn": "VPN", "gps": "GPS", "sms": "SMS", "otp": "OTP", "pin": "PIN", "qr": "QR",
    "csrf": "CSRF", "xss": "XSS", "waf": "WAF", "dbms": "DBMS", "oob": "OOB", "har": "HAR",
    "openapi": "OpenAPI", "graphql": "GraphQL", "nosql": "NoSQL", "ldap": "LDAP", "xxe": "XXE",
    "ssti": "SSTI", "nsfw": "NSFW", "xlsx": "XLSX", "msf": "MSF", "smb": "SMB", "cidr": "CIDR",
    "nmap": "Nmap", "jsonl": "JSONL", "ua": "UA", "tor": "Tor",
}


def _split_camel(name: str) -> str:
    """getPasswordHashes -> get Password Hashes, HTTPProxy -> HTTP Proxy."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


# Words options are glued from ("folderoutput", "printall", "dumpformat"). Only used when the
# whole name splits cleanly into these, so a real word is never chopped up.
_VOCAB = set("""
all any api args auth batch browse cache check color colour config cookie count crawl csv data
db debug delay depth dir dns domain dump enable engine engines exclude export file files filter
folder force format found from header headers help host ignore include input ip json key keep
level limit list local log login max method min mode name no not only out output page pages pass
path port ports print proxy query quiet random raw recursive report request response retries
retry save scan search session site sites size skip sleep source start status stop subdomain
subdomains tag target text thread threads time timeout token tor txt update url urls user
username users verbose version wait word wordlist workers write xlsx
password passwd passphrase keyword hostname filename pathname wordlists timestamp database
""".split())


def _unglue(word: str) -> str:
    """'folderoutput' -> 'folder output'; anything that doesn't split cleanly stays as it is."""
    w = word.lower()
    if len(w) < 7 or not w.isalpha() or w in _VOCAB:
        return word
    best: dict[int, list[str]] = {0: []}
    for i in range(1, len(w) + 1):
        for j in range(max(0, i - 12), i - 1):
            if j in best and w[j:i] in _VOCAB:
                cand = best[j] + [w[j:i]]
                if i not in best or len(cand) < len(best[i]):
                    best[i] = cand
    parts = best.get(len(w))
    return " ".join(parts) if parts and len(parts) > 1 else word


def _flag_label(dest: str, flag: Optional[str]) -> str:
    """The label people should see. The long flag is what the tool's docs and users call it
    (--passwords), the dest is an internal variable name (getPasswordHashes)."""
    def words(x: str) -> list[str]:
        return " ".join(_unglue(w) for w in _split_camel(x).replace("-", " ").replace("_", " ").split()).split()

    dest = re.sub(r"^(args|opts?|options|arg)_(?=\w)", "", dest)  # XSStrike: dest="args_seeds"
    long_name = flag[2:] if flag and flag.startswith("--") else ""
    if len(long_name) < 3:
        return _labelize(" ".join(words(dest)))
    fw, dw = words(long_name), words(dest)
    # dest that just adds words to the flag is the better label: --json / json_file -> "JSON file"
    lower_d = [w.lower() for w in dw]
    if len(dw) > len(fw) and all(w.lower() in lower_d for w in fw):
        return _labelize(" ".join(dw))
    return _labelize(" ".join(fw))


def _labelize(name: str) -> str:
    """input_folder -> "Input folder", mdns_timeout -> "mDNS timeout", from_json -> "From JSON"."""
    words = name.lstrip("-").replace("-", " ").replace("_", " ").split()
    if not words:
        return "Value"
    out = [ACRONYMS.get(w.lower(), w.lower()) for w in words]
    first = out[0]
    if first == first.lower():
        out[0] = first[:1].upper() + first[1:]
    return " ".join(out)


def _type_of(node: Optional[ast.AST], aliases) -> str:
    if node is None:
        return "str"
    name = resolve(node, aliases) or ""
    short = name.split(".")[-1]
    if short in _TYPE_NAMES:
        return _TYPE_NAMES[short]
    if short in ("FileType", "Path", "File"):
        return "path"
    return "str"


# ---------------------------------------------------------------- argparse
def _mutex_groups(tree: ast.AST) -> dict[str, tuple[str, bool]]:
    """Variable name -> (group id, required) for every add_mutually_exclusive_group()."""
    groups: dict[str, tuple[str, bool]] = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "add_mutually_exclusive_group"):
            req = bool(literal(kwarg(node.value, "required")))
            groups[node.targets[0].id] = (f"group{len(groups) + 1}", req)
    return groups


def _collapse_flag_groups(fields: list[InputField], required: dict[str, bool]) -> list[InputField]:
    """A mutually exclusive group made only of on/off switches becomes one choice."""
    out: list[InputField] = []
    done: set[str] = set()
    for f in fields:
        if not f.group:
            out.append(f)
            continue
        if f.group in done:
            continue
        members = [m for m in fields if m.group == f.group]
        switches = all(m.value_type == "bool" and m.flag and not m.default for m in members)
        if not switches or len(members) < 2:
            out.append(f)
            continue
        done.add(f.group)
        labels = [m.label for m in members]
        out.append(InputField(
            name="_or_".join(m.name for m in members), label=" / ".join(labels),
            source="argparse", widget="dropdown", required=required.get(f.group, False),
            choices=labels, help="Pick one. " + " ".join(
                f"{m.label}: {m.help.rstrip('.')}." for m in members if m.help),
            flag=None, value_type="flagchoice", line=f.line, group=f.group,
            flag_map={m.label: m.flag for m in members}))
    return out


def _subparsers(tree: ast.AST):
    """argparse subcommands: ({subparsers var: (parser var, dest, help)}, {parser var: (subparsers var, name)},
    {subparsers var: [(line, name, help)]})."""
    sub_of: dict[str, tuple[str, Optional[str], str, int]] = {}
    parser_cmd: dict[str, tuple[str, str]] = {}
    cmds: dict[str, dict[str, tuple[int, str]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute) \
                and isinstance(node.value.func.value, ast.Name):
            call, tgt = node.value, node.targets[0].id
            if call.func.attr == "add_subparsers":
                sub_of[tgt] = (call.func.value.id, literal(kwarg(call, "dest")),
                               literal(kwarg(call, "help")) or literal(kwarg(call, "title")) or "", call.lineno)
            elif call.func.attr == "add_parser" and call.args and isinstance(literal(call.args[0]), str):
                parser_cmd[tgt] = (call.func.value.id, literal(call.args[0]))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in sub_of \
                and node.args and isinstance(literal(node.args[0]), str):
            cmds.setdefault(node.func.value.id, {}).setdefault(
                literal(node.args[0]), (node.lineno, literal(kwarg(node, "help")) or ""))
    return sub_of, parser_cmd, cmds


def _command_path(var: str, sub_of, parser_cmd) -> str:
    """'scan' for the parser made by sub.add_parser("scan"); 'remote add' when nested; '' for the main parser."""
    parts: list[str] = []
    for _ in range(8):
        if var not in parser_cmd:
            break
        s, name = parser_cmd[var]
        parts.append(name)
        var = sub_of.get(s, (None,))[0]
        if var is None:
            break
    return " ".join(reversed(parts))


def _argparse(tree: ast.AST, aliases) -> list[InputField]:
    fields: list[InputField] = []
    pos = 0
    groups = _mutex_groups(tree)
    sections = _sections(tree, "add_argument_group")
    sub_of, parser_cmd, cmds = _subparsers(tree)
    pos_of: dict[str, int] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"):
            continue
        recv = node.func.value.id if isinstance(node.func.value, ast.Name) else None
        cmd = _command_path(recv, sub_of, parser_cmd) if recv else ""
        pos = pos_of.get(cmd, 0)
        names = [literal(a) for a in node.args if isinstance(literal(a), str)]
        if not names:
            continue
        flag = next((n for n in names if n.startswith("--")), None) or \
               next((n for n in names if n.startswith("-")), None)
        positional = not names[0].startswith("-")
        dest = literal(kwarg(node, "dest")) or (names[0] if positional else (flag or names[0])).lstrip("-").replace("-", "_")
        shown_dest = dest
        if cmd:  # "target" exists under both `scan` and `export`: keep the ids apart
            dest = f"{cmd.replace(' ', '_')}.{dest}"
        action = literal(kwarg(node, "action")) or ""
        choices = choice_values(kwarg(node, "choices"), tree)
        default = literal(kwarg(node, "default"))
        help_text = literal(kwarg(node, "help")) or ""
        nargs = literal(kwarg(node, "nargs"))
        required = bool(literal(kwarg(node, "required"))) or (positional and nargs not in ("?", "*"))

        if action in ("help", "version") or _suppressed(kwarg(node, "help"), aliases):
            continue  # help=SUPPRESS: hidden/dev-only, the tool doesn't show it either
        type_node = kwarg(node, "type")
        if action in ("store_true", "store_false"):
            vtype = "bool"
            default = action == "store_false" if default is None else default
            required = False
        elif action == "count":
            vtype = "int"
        elif nargs == "?" and isinstance(default, bool) and type_node is None and not positional:
            vtype = "bool"  # -b with nargs='?', default=False: an on/off switch that may take a value
            required = False
        else:
            vtype = _type_of(type_node, aliases)
            if vtype == "str" and type(default) in (int, float) and not choices:
                vtype = type(default).__name__  # type=check_timeout, default=60 -> a number

        widget = "file" if vtype == "path" else guess_widget(dest, vtype, choices, help_text)
        label = _labelize(shown_dest) if positional else _flag_label(shown_dest, flag)
        if len(shown_dest) <= 3 and not positional and not (flag or "").startswith("--"):
            label = _short_label(flag or names[0], help_text) or label
        fields.append(InputField(
            name=dest, label=label, source="argparse", widget=widget,
            required=required, default=default,
            choices=list(choices) if isinstance(choices, (list, tuple, set)) else None,
            help=help_text, flag=None if positional else flag,
            position=pos if positional else None,
            multiple=nargs in ("+", "*") or isinstance(nargs, int) and nargs > 1 or action == "append",
            repeat=action == "append",
            value_type="str" if vtype == "path" else vtype, line=node.lineno,
            group=groups[node.func.value.id][0] if isinstance(node.func.value, ast.Name)
            and node.func.value.id in groups else None,
            section=sections.get(node.func.value.id) if isinstance(node.func.value, ast.Name) else None,
            command=cmd or None,
        ))
        if positional:
            pos_of[cmd] = pos + 1
    for svar, found in cmds.items():  # the "what do you want to do" dropdown for each set of subcommands
        parent_var, dest, help_text, line = sub_of[svar]
        parent_cmd = _command_path(parent_var, sub_of, parser_cmd)
        ordered = sorted(found.items(), key=lambda kv: kv[1][0])
        names_ = [n for n, _ in ordered]
        listing = " · ".join(f"{n}: {h}" if h else n for n, (_, h) in ordered)
        fields.append(InputField(
            name=(f"{parent_cmd.replace(' ', '_')}." if parent_cmd else "") + (dest or "command"),
            label="Command", source="argparse", widget="dropdown", required=True, default=None,
            choices=names_, help=(help_text + ". " if help_text else "") + "Each command has its own options. " + listing,
            line=line, command=parent_cmd or None, selector=True, value_type="str"))
    fields.sort(key=lambda f: f.line or 0)  # ast.walk isn't source order once groups nest
    return _collapse_flag_groups(fields, {g: r for g, r in groups.values()})


def _suppressed(node: Optional[ast.AST], aliases) -> bool:
    """help=SUPPRESS / argparse.SUPPRESS / optparse.SUPPRESS_HELP (also when imported under an alias)."""
    if node is None:
        return False
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
    if name in ("SUPPRESS", "SUPPRESS_HELP"):
        return True
    full = resolve(node, aliases) or ""
    return full.endswith((".SUPPRESS", ".SUPPRESS_HELP")) or full in ("SUPPRESS", "SUPPRESS_HELP")


def _sections(tree: ast.AST, maker: str) -> dict[str, str]:
    """Variable name -> title for `x = parser.add_argument_group("Request")` (argparse) or
    `x = OptionGroup(parser, "Request")` (optparse). Used to split long forms into sections."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)):
            continue
        call = node.value
        name = call.func.attr if isinstance(call.func, ast.Attribute) else \
            call.func.id if isinstance(call.func, ast.Name) else ""
        if name != maker:
            continue
        args = [literal(a) for a in call.args]
        title = literal(kwarg(call, "title")) or next(
            (a for a in args if isinstance(a, str)), None)
        if isinstance(title, str) and title.strip():
            out[node.targets[0].id] = title.strip()
    return out


# ---------------------------------------------------------------- optparse
_OPT_TYPES = {"int": "int", "long": "int", "float": "float", "complex": "str",
              "string": "str", "str": "str", "choice": "str"}


def _optparse(tree: ast.AST, aliases) -> list[InputField]:
    """parser.add_option("-u", "--url", dest="url", type="int", action="append", ...)"""
    fields: list[InputField] = []
    sections = _sections(tree, "OptionGroup")
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_option"):
            continue
        names = [literal(a) for a in node.args if isinstance(literal(a), str)]
        names = [n for n in names if n.startswith("-")]
        if not names:
            continue  # add_option(copy(option)) re-adds an existing option
        flag = next((n for n in names if n.startswith("--")), None) or names[0]
        dest = literal(kwarg(node, "dest")) or flag.lstrip("-").replace("-", "_")
        action = literal(kwarg(node, "action")) or "store"
        if action in ("help", "version", "callback"):
            continue
        help_text = literal(kwarg(node, "help")) or ""
        if help_text == "SUPPRESS_HELP" or _suppressed(kwarg(node, "help"), aliases):
            continue
        default = literal(kwarg(node, "default"))
        choices = choice_values(kwarg(node, "choices"), tree)
        if action in ("store_true", "store_false", "store_const", "append_const"):
            vtype = "bool"
            default = action == "store_false" if default is None else bool(default)
        elif action == "count":
            vtype = "int"
        else:
            t = literal(kwarg(node, "type"))
            vtype = _OPT_TYPES.get(t, "str") if isinstance(t, str) else _type_of(kwarg(node, "type"), aliases)
            if vtype == "str" and type(default) in (int, float) and not choices:
                vtype = type(default).__name__
        widget = "file" if vtype == "path" else guess_widget(dest, vtype, choices, help_text)
        label = _flag_label(dest, flag)
        if len(dest) <= 2 and not flag.startswith("--"):
            label = _short_label(flag, help_text) or label
        fields.append(InputField(
            name=dest, label=label, source="optparse", widget=widget, required=False,
            default=default, choices=list(choices) if isinstance(choices, (list, tuple, set)) else None,
            help=help_text.replace("%default", str(default)), flag=flag,
            multiple=action == "append", repeat=action == "append",
            value_type="str" if vtype == "path" else vtype, line=node.lineno,
            section=sections.get(node.func.value.id) if isinstance(node.func.value, ast.Name) else None,
        ))
    fields.sort(key=lambda f: f.line or 0)
    seen: set[str] = set()
    out = []
    for f in fields:  # one field per dest (a tool may define the same option twice)
        if f.name not in seen:
            seen.add(f.name)
            out.append(f)
    return out


# ---------------------------------------------------------------- click
def _click(tree: ast.AST, aliases) -> list[InputField]:
    fields: list[InputField] = []
    pos = 0
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in fn.decorator_list:  # keep the order the author wrote
            if not isinstance(dec, ast.Call):
                continue
            full = resolve(dec.func, aliases) or ""
            if not full.startswith("click.") or full.split(".")[-1] not in ("option", "argument"):
                continue
            kind = full.split(".")[-1]
            names = [literal(a) for a in dec.args if isinstance(literal(a), str)]
            if not names:
                continue
            flag = next((n for n in names if n.startswith("--")), None)
            dest = next((n for n in names if not n.startswith("-")), None) or (flag or names[0]).lstrip("-").replace("-", "_")
            is_flag = bool(literal(kwarg(dec, "is_flag")))
            help_text = literal(kwarg(dec, "help")) or ""
            default = literal(kwarg(dec, "default"))
            choice_node = kwarg(dec, "type")
            choices = None
            vtype = "bool" if is_flag else "str"
            if isinstance(choice_node, ast.Call) and (dotted(choice_node.func) or "").endswith("Choice") and choice_node.args:
                choices = choice_values(choice_node.args[0], tree)
            elif choice_node is not None:
                vtype = _type_of(choice_node, aliases)
                if isinstance(choice_node, ast.Call):
                    vtype = _type_of(choice_node.func, aliases)
            widget = "file" if vtype == "path" else guess_widget(dest, vtype, choices, help_text)
            positional = kind == "argument"
            fields.append(InputField(
                name=dest, label=_labelize(dest), source="click", widget=widget,
                required=positional or bool(literal(kwarg(dec, "required"))),
                default=default, choices=list(choices) if choices else None, help=help_text,
                flag=None if positional else flag, position=pos if positional else None,
                value_type="str" if vtype == "path" else vtype, line=dec.lineno,
            ))
            if positional:
                pos += 1
    return fields


# ---------------------------------------------------------------- typer
def _typer(tree: ast.AST, aliases) -> list[InputField]:
    target_names: set[str] = set()
    decorated: list[ast.FunctionDef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (resolve(node.func, aliases) or "") == "typer.run" and node.args:
            n = dotted(node.args[0])
            if n:
                target_names.add(n)
        if isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                d = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(d, ast.Attribute) and d.attr == "command":
                    decorated.append(node)
    funcs = decorated + [n for n in ast.walk(tree)
                         if isinstance(n, ast.FunctionDef) and n.name in target_names]
    fields: list[InputField] = []
    seen = set()
    for fn in funcs:
        args = fn.args.args
        defaults = [None] * (len(args) - len(fn.args.defaults)) + list(fn.args.defaults)
        pos = 0
        for a, d in zip(args, defaults):
            if a.arg in seen:
                continue
            seen.add(a.arg)
            vtype = _type_of(a.annotation, aliases)
            dval = literal(d) if d is not None else None
            positional = d is None
            fields.append(InputField(
                name=a.arg, label=_labelize(a.arg), source="typer",
                widget="file" if vtype == "path" else guess_widget(a.arg, vtype),
                required=positional, default=dval,
                flag=None if positional else ("--" + a.arg.replace("_", "-")),
                position=pos if positional else None,
                value_type="str" if vtype == "path" else vtype, line=a.lineno,
            ))
            if positional:
                pos += 1
    return fields


# ---------------------------------------------------------------- sys.argv
def _argv(tree: ast.AST, aliases) -> list[InputField]:
    found: dict[int, InputField] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript):
            continue
        if (resolve(node.value, aliases) or "") != "sys.argv":
            continue
        idx = literal(node.slice)
        if not isinstance(idx, int) or idx < 1 or idx in found:
            continue
        vtype, name = "str", f"arg{idx}"
        p = parent(node)
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Name) and p.func.id in ("int", "float"):
            vtype = p.func.id
            p = parent(p)
        if isinstance(p, ast.Assign) and isinstance(p.targets[0], ast.Name):
            name = p.targets[0].id
        found[idx] = InputField(
            name=name, label=_labelize(name), source="sys.argv",
            widget=guess_widget(name, vtype), required=True,
            position=idx - 1, value_type=vtype, line=node.lineno,
        )
    return [found[k] for k in sorted(found)]


# ---------------------------------------------------------------- input()
def _in_loop(node: ast.AST) -> bool:
    p = parent(node)
    while p is not None:
        if isinstance(p, (ast.For, ast.While, ast.AsyncFor)):
            return True
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            return False
        p = parent(p)
    return False


def _in_except(node: ast.AST) -> bool:
    """input() inside an `except` block (e.g. "paused, [c]ontinue / [q]uit?" after Ctrl+C) is
    something the script asks mid-run, never part of its normal interface."""
    p = parent(node)
    while p is not None:
        if isinstance(p, ast.ExceptHandler):
            return True
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            return False
        p = parent(p)
    return False


_CONFIRM = re.compile(r"\[\s*[a-z]\s*\]|\(\s*y\s*/\s*n\s*\)|\by/n\b|\bcontinue\b|\bquit\b|"
                      r"\bare you sure\b|press enter|\[enter\]", re.I)


def is_confirm(f: InputField) -> bool:
    """A yes/no or continue/quit question: answered in the console while it runs, not on the form."""
    return f.source == "input()" and bool(_CONFIRM.search(f.help or f.label or ""))


def _prompts(tree: ast.AST, aliases) -> list[InputField]:
    fields: list[InputField] = []
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and (resolve(n.func, aliases) or "") in ("input", "getpass.getpass")
             and not _in_except(n)]
    calls.sort(key=lambda n: (n.lineno, n.col_offset))
    for i, call in enumerate(calls):
        prompt = literal(call.args[0]) if call.args else None
        if not isinstance(prompt, str):
            prompt = ""
        vtype, name = "str", f"input_{i + 1}"
        p = parent(call)
        # .strip() / .lower() wrappers
        while isinstance(p, ast.Attribute) or (isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute)):
            p = parent(p)
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Name) and p.func.id in ("int", "float"):
            vtype = p.func.id
            p = parent(p)
        if isinstance(p, ast.Assign) and isinstance(p.targets[0], ast.Name):
            name = p.targets[0].id
        is_secret = (resolve(call.func, aliases) or "").startswith("getpass")
        label = prompt.strip().rstrip(":?>").strip() or _labelize(name)
        widget = "password" if is_secret else guess_widget(f"{name} {prompt}", vtype)
        fields.append(InputField(
            name=name, label=label, source="input()", widget=widget, required=True,
            help=prompt.strip(), position=i, multiple=_in_loop(call),
            value_type=vtype, line=call.lineno,
        ))
    return fields


# ---------------------------------------------------------------- constants
def _constants(tree: ast.Module) -> list[InputField]:
    """Top-level ALL_CAPS = literal settings people usually edit by hand."""
    fields: list[InputField] = []
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        if not (name.isupper() and len(name) > 1):
            continue
        val = literal(node.value, default=None)
        if not isinstance(val, (str, int, float, bool)) or isinstance(val, str) and len(val) > 300:
            continue
        vtype = type(val).__name__
        fields.append(InputField(
            name=name, label=_labelize(name.lower()), source="constant",
            widget=guess_widget(name, vtype), default=val, value_type=vtype, line=node.lineno,
        ))
    return fields


# ---------------------------------------------------------------- public
def flag_options(tree: ast.Module) -> tuple[str, list[InputField]]:
    """Only argparse/click/typer options (used when following a wrapper into another file)."""
    from .astutil import attach_parents
    attach_parents(tree)
    aliases = build_import_map(tree)
    roots = {v.split(".")[0] for v in aliases.values()}
    for kind, finder in (("argparse", _argparse), ("optparse", _optparse), ("click", _click), ("typer", _typer)):
        if kind not in roots:
            continue
        found = finder(tree, aliases)
        if found:
            return kind, found
    return "none", []


def detect(tree: ast.Module) -> tuple[str, list[InputField], bool]:
    """Returns (interface, inputs, runs_on_its_own)."""
    aliases = build_import_map(tree)
    imported_roots = {v.split(".")[0] for v in aliases.values()}

    interface = "none"
    inputs: list[InputField] = []
    for kind, finder in (("argparse", _argparse), ("optparse", _optparse), ("click", _click),
                         ("typer", _typer), ("sys.argv", _argv)):
        if kind in ("argparse", "optparse") and kind not in imported_roots:
            continue
        if kind in ("click", "typer") and kind not in imported_roots:
            continue
        found = finder(tree, aliases)
        if found:
            interface, inputs = kind, found
            break

    prompts = _prompts(tree, aliases)
    if interface != "none":  # flags found: "[c]ontinue / [q]uit?" gets answered in the console
        prompts = [p for p in prompts if not is_confirm(p)]
    if prompts:
        if interface == "none":
            interface = "input"
        inputs += prompts  # a script can take flags AND ask questions

    consts = _constants(tree)
    if interface == "none":
        if consts:
            interface, inputs = "constants", consts
    else:
        # messy scripts: a hardcoded file/folder setting is still worth a picker
        taken = {f.name for f in inputs}
        inputs += [c for c in consts if c.widget in ("file", "folder") and c.name not in taken]

    if interface in ("none", "constants") and imported_roots & GUI_LIBS:
        interface = "gui"

    runs = _runs_on_its_own(tree)
    return interface, inputs, runs


def _runs_on_its_own(tree: ast.Module) -> bool:
    """False if the module only defines things (functions/classes/imports) and never executes them."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # docstring
        # a plain constant assignment doesn't "run" anything; anything else might
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None \
                and literal(node.value, default=_NOT) is not _NOT:
            continue
        return True
    return False


_NOT = object()
