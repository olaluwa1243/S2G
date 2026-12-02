"""Data model for an S2G analysis report.

Everything the analyzer finds lands in one Report object, which the GUI,
the env builder and the runner all read from.
"""
from __future__ import annotations

from typing import Optional
from dataclasses import dataclass, field, asdict
from typing import Any, Optional


# ---------- Inputs (what becomes the form) ----------

@dataclass
class InputField:
    """One thing the user has to provide before (or while) the script runs."""
    name: str                      # internal id, e.g. "output" or "input_1"
    label: str                     # human label shown in the form
    source: str                    # argparse | click | typer | sys.argv | input() | constant | help
    widget: str                    # text | number | checkbox | dropdown | file | folder | password
    required: bool = False
    default: Any = None
    choices: Optional[list] = None
    help: str = ""
    flag: Optional[str] = None     # CLI flag to pass, e.g. "--output" (None = positional)
    position: Optional[int] = None # positional index for argv / input() order
    multiple: bool = False         # nargs="+" / "*" or input() inside a loop
    value_type: str = "str"        # str | int | float | bool | flagchoice | rawargs
    line: Optional[int] = None
    group: Optional[str] = None    # argparse mutually exclusive group id (only one may be used)
    flag_map: Optional[dict] = None  # flagchoice: shown choice -> CLI flag to pass
    repeat: bool = False           # action="append": pass the flag once per value (-u a -u b)
    section: Optional[str] = None  # the option group it was declared in ("Request", "Output"...)
    command: Optional[str] = None  # argparse subcommand path this belongs to ("scan", "remote add"); None = top level
    selector: bool = False         # picks a subcommand: its choices are the subcommand names


# ---------- Findings (bugs + security) ----------

@dataclass
class Finding:
    """A bug or a security concern, written for humans."""
    category: str      # e.g. "syntax", "undefined-name", "deletes-files"
    severity: str      # bugs: error | warning | info ; security: low | medium | high | critical
    message: str       # plain-English explanation
    line: Optional[int] = None
    code: str = ""     # the offending source line, trimmed
    blocking: bool = False  # True = script won't run until this is fixed


@dataclass
class Dependency:
    import_name: str
    pip_name: Optional[str]          # None = stdlib or local module
    kind: str                        # third-party | stdlib | local
    note: str = ""


@dataclass
class Report:
    script: str
    interface: str = "none"          # argparse | click | typer | sys.argv | input | constants | gui | none
    runs_on_its_own: bool = True     # False if it only defines functions and never runs anything
    min_python: str = "3.0"
    inputs: list[InputField] = field(default_factory=list)
    dependencies: list[Dependency] = field(default_factory=list)
    system_tools: list[str] = field(default_factory=list)
    bugs: list[Finding] = field(default_factory=list)
    security: list[Finding] = field(default_factory=list)
    entry: Optional[str] = None      # a function to call: the file only defines main(), its installed command calls it
    options_from: Optional[str] = None  # the options live in another file (thin wrapper), e.g. pkg/cli.py
    interactive: list[str] = field(default_factory=list)  # why it needs a real terminal ("full-screen interface (curses)")
    runtime: str = "python"          # python | program | node | java | php: what runs it
    launcher: list[str] = field(default_factory=list)  # how to start a non-Python tool, e.g. ["/usr/bin/node", "cli.js"]

    # ---- derived summaries ----
    @property
    def pip_packages(self) -> list[str]:
        seen: list[str] = []
        for d in self.dependencies:
            if d.kind == "third-party" and d.pip_name and d.pip_name not in seen:
                seen.append(d.pip_name)
        return seen

    @property
    def can_run(self) -> bool:
        return not any(b.blocking for b in self.bugs)

    @property
    def risk_level(self) -> str:
        order = ["low", "medium", "high", "critical"]
        if not self.security:
            return "low"
        return max((f.severity for f in self.security), key=order.index)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pip_packages"] = self.pip_packages
        d["can_run"] = self.can_run
        d["risk_level"] = self.risk_level
        return d
