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
