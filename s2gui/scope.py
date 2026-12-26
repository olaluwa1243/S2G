"""Scope: the targets you are allowed to test. Opt-in. With nothing in the list S2G behaves as before; with a list,
a chain refuses to start against a target that is not on it. It checks what you type (the chain's parameters),
which is the part that decides where a scan lands."""
from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$", re.I)


def _file() -> Path:
    from .envbuilder import data_dir
    return data_dir() / "scope.json"


def load() -> list[str]:
    try:
        return [str(x) for x in json.loads(_file().read_text(encoding="utf-8")).get("allow", [])]
    except (OSError, ValueError, AttributeError):
        return []


def save(items: list[str]) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"allow": sorted(set(items))}, indent=2), encoding="utf-8")


def normalise(text: str) -> Optional[str]:
    """The target part of what someone typed: a domain, an IP or a CIDR range. None if it isn't one."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if "://" in t:
        t = urlparse(t).hostname or ""
    t = t.split("/")[0] if "/" in t and not _is_net(t) else t
    t = t.lstrip("*.").rstrip(".")
    if _is_net(t) or DOMAIN.match(t):
        return t
    try:
        ipaddress.ip_address(t)
        return t
    except ValueError:
        return None


def _is_net(t: str) -> bool:
    try:
        ipaddress.ip_network(t, strict=False)
        return True
    except ValueError:
        return False


def _inside(target: str, rule: str) -> bool:
    if _is_net(target) and _is_net(rule):
        a, b = ipaddress.ip_network(target, strict=False), ipaddress.ip_network(rule, strict=False)
        return a.version == b.version and a.subnet_of(b)
    if _is_net(rule):
        return False          # a domain is never inside a network range
    if _is_net(target):
        return False
    return target == rule or target.endswith("." + rule)


def allowed(text: str, rules: Optional[list[str]] = None) -> bool:
    rules = load() if rules is None else rules
    if not rules:
        return True
    tgt = normalise(text)
    return tgt is None or any(_inside(tgt, r) for r in rules)     # words that aren't targets aren't judged


def problems(params: dict[str, str], rules: Optional[list[str]] = None) -> list[str]:
    rules = load() if rules is None else rules
    if not rules:
        return []
    out = []
    for k, v in params.items():
        for part in re.split(r"[\s,;]+", str(v)):
            if normalise(part) and not allowed(part, rules):
                out.append(f"{part!r} (from {k}) is outside your scope. Allowed: {', '.join(rules)}. "
                           f"Add it with: s2g scope add {normalise(part)}")
    return out
