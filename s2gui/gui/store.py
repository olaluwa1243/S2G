"""Remembers recent scripts and the values you last used for each one."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

from ..envbuilder import data_dir

MAX_RECENT = 12


def _file() -> Path:
    return data_dir() / "gui_state.json"


def _load() -> dict:
    try:
        return json.loads(_file().read_text())
    except Exception:
        return {"recent": [], "values": {}, "extras": {}}


def _save(state: dict) -> None:
    _file().write_text(json.dumps(state, indent=1, default=str))


def recent() -> list[str]:
    return [p for p in _load().get("recent", []) if Path(p).exists()]


def add_recent(path: str) -> None:
    st = _load()
    r = [p for p in st.get("recent", []) if p != path]
    st["recent"] = [path] + r[: MAX_RECENT - 1]
    _save(st)


def saved_values(path: str) -> dict[str, Any]:
    return _load().get("values", {}).get(path, {})


def save_values(path: str, values: dict[str, Any], secret_fields: set[str]) -> None:
    st = _load()
    st.setdefault("values", {})[path] = {k: v for k, v in values.items()
                                         if k not in secret_fields and v not in (None, "")}
    st.setdefault("used", {})[path] = time.time()
    _save(st)


def extra_packages(path: str) -> list[str]:
    return _load().get("extras", {}).get(path, [])


def add_extra_package(path: str, pkg: str) -> None:
    st = _load()
    lst = st.setdefault("extras", {}).setdefault(path, [])
    if pkg not in lst:
        lst.append(pkg)
    _save(st)


def permissions(path: str) -> Optional[dict]:
    """Saved sandbox settings for a script, or None if never set."""
    return _load().get("perms", {}).get(path)


def save_permissions(path: str, perms: dict) -> None:
    st = _load()
    st.setdefault("perms", {})[path] = perms
    _save(st)


# ---------------------------------------------------------------- saved apps
# A saved app is a script pinned to Home with a name, an icon, and the form values, sandbox
# settings and trust you last ran it with. One script can be pinned more than once
# (e.g. "dnsrecon: my site" and "dnsrecon: practice domain").
def apps() -> list[dict]:
    return list(_load().get("apps", []))


def app(app_id: str) -> Optional[dict]:
    return next((a for a in apps() if a.get("id") == app_id), None)


def apps_for(script: str) -> list[dict]:
    return [a for a in apps() if a.get("script") == script]


def add_app(script: str, name: str, icon: str, values: dict, perms: Optional[dict],
            trusted: bool = False, secret_fields: set = frozenset()) -> dict:
    st = _load()
    taken = {x.get("id") for x in st.get("apps", [])}
    n = int(time.time() * 1000)
    while f"app{n:x}" in taken:  # two pins in the same millisecond (pin all) need different ids
        n += 1
    a = {"id": f"app{n:x}", "name": name.strip() or Path(script).stem,
         "icon": icon or "🧩", "script": script,
         "values": {k: v for k, v in values.items() if k not in secret_fields and v not in (None, "")},
         "perms": perms, "trusted": trusted, "created": time.time(),
         "last_run": None, "last_status": None, "last_headline": None}
    st.setdefault("apps", []).append(a)
    _save(st)
    return a


def update_app(app_id: str, **fields) -> None:
    st = _load()
    for a in st.get("apps", []):
        if a.get("id") == app_id:
            a.update(fields)
    _save(st)


def remove_app(app_id: str) -> None:
    st = _load()
    st["apps"] = [a for a in st.get("apps", []) if a.get("id") != app_id]
    _save(st)


def move_app(app_id: str, step: int) -> None:
    st = _load()
    lst = st.get("apps", [])
    i = next((n for n, a in enumerate(lst) if a.get("id") == app_id), None)
    if i is None:
        return
    j = max(0, min(len(lst) - 1, i + step))
    lst.insert(j, lst.pop(i))
    _save(st)


# A chain is saved apps run one after another, passing results along as files (see s2gui/chains.py).
def chains() -> list[dict]:
    return list(_load().get("chains", []))


def chain(chain_id: str) -> Optional[dict]:
    return next((c for c in chains() if c.get("id") == chain_id), None)


def add_chain(data: dict) -> dict:
    st = _load()
    taken = {x.get("id") for x in st.get("chains", [])}
    n = int(time.time() * 1000)
    while f"chain{n:x}" in taken:
        n += 1
    c = {**data, "id": f"chain{n:x}", "created": time.time(),
         "last_run": None, "last_status": None}
    st.setdefault("chains", []).append(c)
    _save(st)
    return c


def update_chain(chain_id: str, **fields) -> None:
    st = _load()
    for c in st.get("chains", []):
        if c.get("id") == chain_id:
            c.update(fields)
    _save(st)


def remove_chain(chain_id: str) -> None:
    st = _load()
    st["chains"] = [c for c in st.get("chains", []) if c.get("id") != chain_id]
    _save(st)


def setting(key: str, default: Any = None) -> Any:
    """App-wide preferences (theme, first-run done...)."""
    return _load().get("settings", {}).get(key, default)


def set_setting(key: str, value: Any) -> None:
    state = _load()
    state.setdefault("settings", {})[key] = value
    _save(state)
