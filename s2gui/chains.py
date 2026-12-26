"""Chains: saved apps run one after another, each step handing its result to the next as a file.

A chain is plain data, so it can be saved, shared as JSON, or (later) built by AI:

    {"name": "recon",
     "params": {"target": ""},                       # "" means you must give it when you run
     "steps": [
        {"app": "Subdomains", "set": {"domain": "{target}", "out": "{work}/subs.txt"}},
        {"app": "Port scan",  "set": {"hosts_file": "{prev}"}}]}

Values may use these placeholders:
    {name}     a chain parameter (give it with --set name=value)
    {work}     this run's work folder; every step may read and write there
    {prev}     the newest result file the step before left in the work folder
    {stepN}    the same, for step N (step1, step2, ...)
Write {{ and }} for a literal brace.

Nothing here runs a script itself: `run_chain` is handed a `run_step` function, so the same
engine can drive the command line today and the window or an automation hook later.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOKEN = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}")
RESERVED = {"work", "prev"}


class ChainError(ValueError):
    """Something is wrong with how a chain is written. The message says what to fix."""


@dataclass
class Step:
    app: str
    set: dict[str, str] = field(default_factory=dict)
    keep_going: bool = False


@dataclass
class Chain:
    name: str
    steps: list[Step]
    params: dict[str, str] = field(default_factory=dict)
    description: str = ""
    id: str = ""

    def to_dict(self) -> dict:
        out: dict[str, Any] = {"name": self.name}
        if self.description:
            out["description"] = self.description
        out["params"] = dict(self.params)
        out["steps"] = []
        for s in self.steps:
            d: dict[str, Any] = {"app": s.app, "set": dict(s.set)}
            if s.keep_going:
                d["keep_going"] = True
            out["steps"].append(d)
        return out


def from_dict(data: Any) -> Chain:
    """Build a Chain from loaded JSON (or a stored record), with a clear error for each mistake."""
    if not isinstance(data, dict):
        raise ChainError("A chain has to be an object with a name and steps.")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ChainError("The chain needs a name.")
    raw_params = data.get("params") or {}
    if isinstance(raw_params, list):  # ["target", "depth"] means all required
        raw_params = {str(x): "" for x in raw_params}
    if not isinstance(raw_params, dict):
        raise ChainError("'params' must be a list of names or a name: default object.")
    params: dict[str, str] = {}
    for k, v in raw_params.items():
        if not NAME_RE.match(str(k)):
            raise ChainError(f"Parameter name {k!r} must be letters, digits and _ (no spaces).")
        if k in RESERVED or re.fullmatch(r"step\d+", str(k)):
            raise ChainError(f"{k!r} is reserved for S2G. Pick another parameter name.")
        params[str(k)] = "" if v is None else str(v)
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ChainError("A chain needs at least one step.")
    steps = []
    for i, s in enumerate(raw_steps, 1):
        if isinstance(s, str):
            s = {"app": s}
        if not isinstance(s, dict) or not str(s.get("app") or "").strip():
            raise ChainError(f"Step {i} needs an 'app' (the name of a saved app).")
        sets = s.get("set") or {}
        if not isinstance(sets, dict):
            raise ChainError(f"Step {i}: 'set' must be a field: value object.")
        steps.append(Step(str(s["app"]).strip().lstrip("@"),
                          {str(k): "" if v is None else str(v) for k, v in sets.items()},
                          bool(s.get("keep_going"))))
    return Chain(name, steps, params, str(data.get("description") or ""), str(data.get("id") or ""))


def placeholders(text: str) -> set[str]:
    return {m.group(1) for m in _TOKEN.finditer(text) if m.group(1)}


def substitute(text: str, names: dict[str, str]) -> str:
    """Fill {placeholders}. {{ and }} become literal braces. Unknown names must have been caught
    by `check_references` first; here they raise so nothing runs with a half-filled value."""
    def sub(m: re.Match) -> str:
        t = m.group(0)
        if t == "{{":
            return "{"
        if t == "}}":
            return "}"
        n = m.group(1)
        if n not in names:
            raise ChainError(f"{{{n}}} has no value here.")
        return names[n]
    return _TOKEN.sub(sub, text)


def check_references(chain: Chain) -> list[str]:
    """Placeholders that point at nothing, found without running anything."""
    problems = []
    for i, step in enumerate(chain.steps, 1):
        for fld, val in step.set.items():
            for n in sorted(placeholders(val)):
                m = re.fullmatch(r"step(\d+)", n)
                if n in chain.params or n == "work":
                    continue
                if n == "prev":
                    if i == 1:
                        problems.append(f"Step 1 ({fld}): {{prev}} has nothing before it. "
                                        f"Use {{work}} or a parameter.")
                elif m:
                    k = int(m.group(1))
                    if not 1 <= k < i:
                        problems.append(f"Step {i} ({fld}): {{{n}}} must point at an earlier step "
                                        f"(1 to {i - 1}).")
                else:
                    known = ", ".join("{" + x + "}" for x in [*chain.params, "work", "prev"])
                    problems.append(f"Step {i} ({fld}): unknown {{{n}}}. You can use: {known}")
    return problems


@dataclass
class StepResult:
    index: int
    app: str
    status: str            # ok | failed | skipped | stopped
    exit_code: Optional[int] = None
    seconds: float = 0.0
    files: list[str] = field(default_factory=list)   # result files this step left in the work folder
    note: str = ""
    warn: str = ""         # the step worked but looked empty, in plain words


@dataclass
class ChainResult:
    steps: list[StepResult]
    work: Path
    seconds: float = 0.0

    @property
    def status(self) -> str:
        if any(s.status == "stopped" for s in self.steps):
            return "stopped"
        if any(s.status == "failed" for s in self.steps):
            return "failed"
        return "ok"

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def names_for(chain: Chain, params: dict[str, str], work: Path,
              made: dict[int, Optional[str]], upto: int) -> dict[str, str]:
    """Everything a step at position `upto` (1-based) may refer to."""
    names = {**chain.params, **params, "work": str(work)}
    for k in range(1, upto):
        path = made.get(k)
        if path:
            names[f"step{k}"] = path
    if upto > 1 and made.get(upto - 1):
        names["prev"] = made[upto - 1]  # type: ignore[assignment]
    return names


def resolve_params(chain: Chain, given: dict[str, str]) -> dict[str, str]:
    unknown = [k for k in given if k not in chain.params]
    if unknown:
        have = ", ".join(chain.params) or "none"
        raise ChainError(f"{chain.name!r} has no parameter {', '.join(unknown)}. Its parameters: {have}")
    out = {**chain.params, **given}
    missing = [k for k, v in out.items() if v == ""]
    if missing:
        raise ChainError("Give a value for: " + ", ".join(f"--set {k}=VALUE" for k in missing))
    return out


def run_chain(chain: Chain, params: dict[str, str], work: Path,
              run_step: Callable[[int, Step, dict[str, str], Path], int],
              snapshot: Callable[[Path], Any], newest: Callable[[Any, Any], list[str]],
              log: Callable[[str], None] = print) -> ChainResult:
    """Run each step in order. `run_step(index, step, values, work)` runs one saved app with the
    placeholders already filled in and returns its exit code. `snapshot(work)` and
    `newest(before, after)` find the result files a step left behind (newest real result first),
    which is how a file travels from one step to the next."""
    params = resolve_params(chain, params)
    work.mkdir(parents=True, exist_ok=True)
    results: list[StepResult] = []
    made: dict[int, Optional[str]] = {}
    t0 = time.time()
    abort = False
    total = len(chain.steps)
    for i, step in enumerate(chain.steps, 1):
        if abort:
            results.append(StepResult(i, step.app, "skipped", note="an earlier step failed"))
            continue
        names = names_for(chain, params, work, made, i)
        try:
            values = {k: substitute(v, names) for k, v in step.set.items()}
        except ChainError as e:
            results.append(StepResult(i, step.app, "failed",
                                      note=missing_handoff_note(chain, made, i) or str(e)))
            abort = True
            continue
        log(f"\n━━━ Step {i}/{total}: {step.app} ━━━")
        before = snapshot(work)
        start = time.time()
        try:
            code = run_step(i, step, values, work)
            status = "ok" if code == 0 else "failed"
        except KeyboardInterrupt:
            code, status = None, "stopped"
        files = newest(before, snapshot(work))
        made[i] = files[0] if files else None
        res = StepResult(i, step.app, status, code, time.time() - start, files)
        if status == "failed":
            res.note = f"exit code {code}"
            if step.keep_going:
                res.note += " (kept going, as the chain says)"
            else:
                abort = True
        elif status == "stopped":
            abort = True
        results.append(res)
        # a later step that asks for {prev} / {stepN} will fail with a clear message if this left nothing
    return ChainResult(results, work, time.time() - t0)


def missing_handoff_note(chain: Chain, made_paths: dict[int, Optional[str]], i: int) -> Optional[str]:
    """Why {prev}/{stepN} had no value for step i, in words a person can act on."""
    step = chain.steps[i - 1]
    for val in step.set.values():
        for n in placeholders(val):
            if n == "prev" and not made_paths.get(i - 1):
                return (f"Step {i - 1} didn't leave a file in the work folder to pass on. "
                        f"Have it save its result under {{work}}.")
            m = re.fullmatch(r"step(\d+)", n)
            if m and not made_paths.get(int(m.group(1))):
                return (f"Step {m.group(1)} didn't leave a file in the work folder to pass on. "
                        f"Have it save its result under {{work}}.")
    return None
