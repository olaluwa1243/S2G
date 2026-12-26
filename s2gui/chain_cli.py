"""`s2g chain ...` and `s2g run-chain NAME`: build, list, share and run chains from the terminal.

    s2g chain new recon --param target --step subs domain={target} out={work}/subs.txt \\
                                       --step ports hosts={prev}
    s2g chain list | show recon | rm recon | export recon | import recon.json
    s2g run-chain recon --set target=example.com [--dry-run] [--out ./results]
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import chains as ch
from . import convert

KEEP_RUNS = 30  # newest automatic run folders kept per chain


def add_parsers(sub) -> None:
    def run_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--set", action="append", metavar="NAME=VALUE", help="give a chain parameter")
        p.add_argument("--out", metavar="FOLDER", help="work folder for this run (default: S2G's own)")
        p.add_argument("--dry-run", action="store_true", help="check everything and show each command, run nothing")
        p.add_argument("--i-trust-this", action="store_true", help="allow steps that S2G flags as risky")
        p.add_argument("--timeout", type=float, metavar="SECONDS", help="stop any single step after N seconds")

    pc = sub.add_parser("chain", help="saved apps in a row, passing results along as files")
    pc.add_argument("action", choices=["list", "show", "new", "rm", "export", "import", "run", "history", "diff"])
    pc.add_argument("name", nargs="?", help="the chain's name (a file for 'import')")
    pc.add_argument("--param", action="append", metavar="NAME[=DEFAULT]",
                    help="(new) a value you give each run, like target")
    pc.add_argument("--step", action="append", nargs="+", metavar="APP [FIELD=VALUE ...]",
                    help="(new) add a step: a saved app and the values to give it")
    pc.add_argument("--description", help="(new) one line about what it does")
    pc.add_argument("--replace", action="store_true", help="(new, import) overwrite a chain with the same name")
    pc.add_argument("--file", metavar="FILE", help="(export) write to a file instead of printing")
    pc.add_argument("--from", dest="run_from", metavar="RUN", help="(diff) the older run: a folder name, or prev (default)")
    pc.add_argument("--to", dest="run_to", metavar="RUN", help="(diff) the newer run: a folder name, or last (default)")
    run_opts(pc)

    pe = sub.add_parser("recipe", help="ready-made chains that fit onto your saved apps")
    pe.add_argument("action", choices=["list", "show", "add"])
    pe.add_argument("id", nargs="?", help="the recipe's id or name")
    pe.add_argument("--app", action="append", metavar="ROLE=APP", help="(add) which saved app does each step; guessed if left out")
    pe.add_argument("--field", action="append", metavar="ROLE.in=FIELD", help="(add) pick a step's input or output field yourself")
    pe.add_argument("--name", help="(add) name for the new chain")
    pe.add_argument("--replace", action="store_true", help="(add) overwrite a chain with the same name")

    pa = sub.add_parser("app", help="look at or fix the values saved with an app")
    pa.add_argument("action", choices=["show", "unset"])
    pa.add_argument("name", help="the saved app")
    pa.add_argument("fields", nargs="*", help="(unset) fields to forget")

    ps = sub.add_parser("scope", help="the targets you are allowed to test; chains refuse anything else")
    ps.add_argument("action", choices=["list", "add", "rm", "check", "clear"])
    ps.add_argument("items", nargs="*", help="a domain, an IP or a CIDR range (a domain covers its subdomains)")

    pr = sub.add_parser("run-chain", help="run a saved chain")
    pr.add_argument("name")
    run_opts(pr)


def cli_command(args: list[str]) -> list[str]:
    """How the window runs `s2g <args>` as a child process, wherever S2G was installed from."""
    import os
    from . import osinfo
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).is_file():
        return [appimage, *args]
    return [osinfo.cli_python(), "-m", "s2gui", *args]


# ── lookup ────────────────────────────────────────────────────────────────────────────

def find_chain(name: str):
    from .gui import store
    key = name.lstrip("@").strip().lower()
    cs = store.chains()
    hit = [c for c in cs if c["id"].lower() == key] or \
          [c for c in cs if c["name"].lower() == key] or \
          [c for c in cs if c["name"].lower().startswith(key)]
    return hit[0] if len(hit) == 1 else (None if not hit else hit)


def _need_chain(name: Optional[str]):
    if not name:
        print("❌ Which chain? Give its name. See them with: s2g chain list")
        return None
    c = find_chain(name)
    if isinstance(c, list):
        print("❌ More than one chain matches: " + ", ".join(x["name"] for x in c))
        return None
    if not c:
        print(f"❌ No chain called {name!r}. See them with: s2g chain list")
        return None
    return c


def _parse_pairs(pairs: list[str], what: str) -> dict[str, str]:
    out = {}
    for p in pairs:
        if "=" not in p:
            raise ch.ChainError(f"{what} needs name=value, got {p!r}")
        k, v = p.split("=", 1)
        out[k.strip()] = v
    return out


# ── checking a chain before anything runs ─────────────────────────────────────────────

@dataclass
class Prepared:
    index: int
    app: dict
    keymap: dict[str, str]   # chain field name -> the script's real field name
    preview: str = ""
    warnings: list[str] = field(default_factory=list)
    inherited: dict = field(default_factory=dict)   # values taken from how the app was pinned


_SECRETISH = re.compile(r"pass|key|token|secret|cookie|auth", re.I)
_BIG_RANGE = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}/(?:\d|1[0-6])(?!\d)")


def _range_problems(values: dict, inherited: dict, tag: str, problems: list[str], warnings: list[str]) -> None:
    """A /0 to /16 network is 65 thousand to 4 billion addresses. If it came from the pinned app
    (not typed in the chain) it is blocked: nobody chose it for this chain. If it is typed in the
    chain it is only a warning."""
    for k, v in values.items():
        if not isinstance(v, str) or not _BIG_RANGE.search(v):
            continue
        hit = _BIG_RANGE.search(v).group(0)
        if k in inherited:
            problems.append(f"{tag}: the saved app has {k}={hit}, a huge range, and this chain doesn't set {k}. "
                            f"Set it in the chain's step ({k}=...) so it only touches what you mean to scan.")
        else:
            warnings.append(f"{tag}: {k} is {hit}, a huge range. Make sure that is what you want.")


def _lost_values(step, filled: dict, preview: str) -> list[str]:
    """Fields the chain sets from a parameter or earlier result whose value is missing from the command."""
    import shlex
    lost = []
    for k, raw in step.set.items():
        v = filled.get(next((kk for kk in filled if kk == k or kk == k.replace("-", "_")), k))
        if not isinstance(v, str) or not v or "{" not in raw:
            continue
        if v not in preview and shlex.quote(v) not in preview:
            lost.append(k)
    return lost


def _app_for(name: str):
    from .__main__ import find_app
    hit = find_app(name)
    if isinstance(hit, list):
        return None, f"More than one saved app matches {name!r}: " + ", ".join(x["name"] for x in hit)
    if not hit:
        return None, f"No saved app called {name!r}. See yours with: s2g apps"
    return hit, ""


def _preflight_convert(i, step, tag, params, work, fake, problems, prepared) -> None:
    bad = convert.check_step(step.app, step.set)
    if bad:
        problems.extend(f"{tag}: {b}" for b in bad)
        return
    try:
        names = {**params, "work": str(work)}
        names.update({f"step{k}": fake[k] for k in range(1, i)})
        if i > 1:
            names["prev"] = fake[i - 1]
        filled = {k: ch.substitute(v, names) for k, v in step.set.items()}
    except ch.ChainError as e:
        problems.append(f"{tag}: {e}")
        return
    kind = convert.kind_of(step.app)
    dst = filled.get("to") or str(work / f"{kind}-{i}.txt")
    try:
        Path(dst).resolve().relative_to(work.resolve())
    except ValueError:
        problems.append(f"{tag}: 'to' must be inside the run folder. Use {{work}}/{Path(dst).name}")
        return
    arg = f"  (arg: {filled['arg']})" if filled.get("arg") else ""
    prepared.append(Prepared(i, {"id": "", "name": f"convert {kind}", "icon": "🔀", "convert": True}, {},
                             f"convert {kind}: {filled['from']} → {dst}{arg}"))


def preflight(chain: ch.Chain, params: dict[str, str], work: Path,
              trust_all: bool) -> tuple[list[str], list[Prepared]]:
    """Everything that can be checked without running: apps exist, scripts can run, risky ones are
    allowed, every field name is real and every required field gets a value."""
    from .analyzer import analyze
    from .runner import MissingValueError, build_plan
    problems = list(ch.check_references(chain))
    prepared: list[Prepared] = []
    fake = {k: str(work / f"<result of step {k}>") for k in range(1, len(chain.steps) + 1)}
    for i, step in enumerate(chain.steps, 1):
        tag = f"Step {i} ({step.app})"
        if convert.is_convert(step.app):
            _preflight_convert(i, step, tag, params, work, fake, problems, prepared)
            continue
        app, why = _app_for(step.app)
        if not app:
            problems.append(f"{tag}: {why}")
            continue
        script = Path(app["script"])
        if not script.is_file():
            problems.append(f"{tag}: the script is gone ({script}). Pin it again or fix the app.")
            continue
        try:
            report = analyze(str(script))
        except Exception as e:  # a script S2G can't even read
            problems.append(f"{tag}: couldn't read the script ({e})")
            continue
        if not report.can_run:
            msg = next((b.message for b in report.bugs if b.blocking), "it can't run as-is")
            problems.append(f"{tag}: {msg}")
            continue
        if report.risk_level in ("high", "critical") and not (trust_all or app.get("trusted")):
            problems.append(f"{tag}: S2G flags this script as {report.risk_level} risk. Run "
                            f"`s2g run @\"{app['name']}\"` once to look it over, or add --i-trust-this.")
        known = {f.name for f in report.inputs}
        keymap, bad = {}, []
        for k in step.set:
            real = k if k in known else k.replace("-", "_")
            if real in known:
                keymap[k] = real
            else:
                bad.append(k)
        if bad:
            problems.append(f"{tag}: no field called {', '.join(bad)}. Its fields: "
                            + (", ".join(sorted(known)) or "none"))
            continue
        try:
            names = {**params, "work": str(work)}
            names.update({f"step{k}": fake[k] for k in range(1, i)})
            if i > 1:
                names["prev"] = fake[i - 1]
            filled = {keymap[k]: ch.substitute(v, names) for k, v in step.set.items()}
        except ch.ChainError as e:
            problems.append(f"{tag}: {e}")
            continue
        values = {**(app.get("values") or {}), **filled}
        inherited = {k: v for k, v in (app.get("values") or {}).items()
                     if k not in filled and v not in ("", None, False) and not _SECRETISH.search(k)}
        warn: list[str] = []
        _range_problems(values, inherited, tag, problems, warn)
        try:
            plan = build_plan(report, values)
        except MissingValueError as e:
            problems.append(f"{tag}: {e}. Give it in the chain's steps (field=value) or pin the app with it filled in.")
            continue
        except ValueError as e:
            problems.append(f"{tag}: {e}")
            continue
        from . import recipes as _rc
        wrong = [w for k, raw in step.set.items() if (w := _rc.wrong_kind_of_field(k, raw))]
        if wrong:
            problems.append(f"{tag}: {wrong[0]} Fix it in the chain, or rebuild it from 📖 Recipes.")
            continue
        lost = _lost_values(step, filled, plan.preview)
        if lost:
            problems.append(f"{tag}: {', '.join(lost)} would not reach the command S2G runs "
                            f"({plan.preview[:90]}...). That field may be ignored while another option is on. "
                            f"Check it with: s2g app show {app['name']}")
            continue
        prepared.append(Prepared(i, app, keymap, plan.preview,
                                 warn + _outside_warnings(report, values, work, tag), inherited))
    return problems, prepared


def _outside_warnings(report, values: dict, work: Path, tag: str) -> list[str]:
    """Output paths (often inherited from how the app was pinned) that point outside the run
    folder. The chain still runs; the files just won't be with the rest of the results."""
    from .analyzer.inputs import is_output
    out = []
    try:
        base = work.resolve()
    except OSError:
        return out
    for f in report.inputs:
        v = values.get(f.name)
        if not v or not isinstance(v, str) or f.widget not in ("file", "folder", "text") or not is_output(f):
            continue
        if f.choices or not any(c in v for c in "/\\."):    # "json" in a format box is not a path
            continue
        p = Path(v).expanduser()
        if not p.is_absolute():
            out.append(f"{tag}: {f.label} is a relative path ({v}), so it lands wherever you run S2G from. "
                       f"Use {{work}}/{Path(v).name} to keep it with the results.")
            continue
        try:
            p.resolve().relative_to(base)
        except ValueError:
            out.append(f"{tag}: {f.label} writes to {v}, outside the run folder. "
                       f"Use {{work}}/{p.name} to keep it with the results.")
    return out


# ── running ───────────────────────────────────────────────────────────────────────────

class _Tee:
    """Everything printed during a chain also goes to chain.log in the work folder."""
    def __init__(self, real, log):
        self.real, self.log = real, log

    def write(self, text):
        try:
            self.real.write(text)
        except Exception:
            pass
        try:
            self.log.write(text)
        except Exception:
            pass
        return len(text)

    def flush(self):
        for f in (self.real, self.log):
            try:
                f.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self.real, name)


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-").lower() or "chain"


def _work_folder(chain_name: str, out: Optional[str]) -> tuple[Path, bool]:
    from .envbuilder import data_dir
    if out:
        return Path(out).expanduser().resolve(), False
    base = data_dir() / "chain-runs" / _slug(chain_name)
    t = time.time()
    while (base / time.strftime("%Y%m%d-%H%M%S", time.localtime(t))).exists():
        t += 1                      # two runs in the same second (a trigger, a script) each get their own folder
    return base / time.strftime("%Y%m%d-%H%M%S", time.localtime(t)), True


def _prune(work: Path) -> None:
    runs = sorted(d for d in work.parent.iterdir() if d.is_dir() and re.fullmatch(r"\d{8}-\d{6}", d.name))
    old = runs[:-KEEP_RUNS]
    for d in old:
        shutil.rmtree(d, ignore_errors=True)
    if old:
        print(f"🧹 Removed {len(old)} old run folder(s) (S2G keeps the newest {KEEP_RUNS} per chain).")


def _results_between(before, after) -> list[str]:
    from .runner import results as rs
    return [c.path for c in rs.changes(before, after) if not c.is_log]


def _snapshot(work: Path):
    from .runner import results as rs
    return rs.snapshot([work])


EVENT_MARK = "\x1e"   # lines starting with this are progress events for the window, never shown to people


def _event(**kw) -> None:
    """Only when the window asked for them (S2G_EVENTS=1). They go to the real stdout, not chain.log."""
    import os
    if os.environ.get("S2G_EVENTS") != "1":
        return
    try:
        out = sys.__stdout__ or sys.stdout
        out.write(EVENT_MARK + json.dumps(kw, ensure_ascii=False) + "\n")
        out.flush()
    except (OSError, ValueError):
        pass


def cmd_run(a: argparse.Namespace, rec: dict) -> int:
    from .gui import store
    try:
        chain = ch.from_dict(rec)
        given = _parse_pairs(a.set or [], "--set")
        params = ch.resolve_params(chain, given)
    except ch.ChainError as e:
        print(f"❌ {e}")
        return 2
    work, auto = _work_folder(chain.name, a.out)
    problems, prepared = preflight(chain, params, work, a.i_trust_this)
    from . import scope
    problems = scope.problems(params) + problems
    icon = rec.get("icon") or "🔗"
    print(f"{icon} {chain.name}: {len(chain.steps)} step(s)")
    if problems:
        print("\n❌ Not running anything, because:")
        for p in problems:
            print(f"   • {p}")
        return 2
    for pr in prepared:
        for w in pr.warnings:
            print(f"⚠️  {w}")
    if a.dry_run:
        print(f"\nDry run. Work folder would be: {work}\n")
        for pr, step in zip(prepared, chain.steps):
            print(f"  {pr.index}. {pr.app.get('icon', '🧩')} {pr.app['name']}")
            print(f"     ▶️  {pr.preview}")
            if pr.inherited:
                print("     ↳ from the saved app: " + ", ".join(f"{k}={v}" for k, v in pr.inherited.items()))
        print("\nLooks good. Run it for real by leaving off --dry-run.")
        return 0

    from . import __main__ as cli
    parser = cli.build_parser()
    by_index = {p.index: p for p in prepared}

    step_text: dict[int, str] = {}

    def run_step(i: int, step: ch.Step, values: dict, work_dir: Path) -> int:
        _event(e="start", i=i)
        t0 = time.time()
        buf = io.StringIO()
        outer = sys.stdout
        sys.stdout = _Tee(outer, buf)          # keep what this step printed, to judge it afterwards
        try:
            code = _run_step(i, step, values, work_dir)
        except BaseException:
            _event(e="end", i=i, status="stopped", seconds=round(time.time() - t0, 1))
            raise
        finally:
            sys.stdout = outer
            step_text[i] = buf.getvalue()[-20000:]
        _event(e="end", i=i, status="ok" if code == 0 else "failed", seconds=round(time.time() - t0, 1))
        return code

    def _run_step(i: int, step: ch.Step, values: dict, work_dir: Path) -> int:
        if convert.is_convert(step.app):
            kind = convert.kind_of(step.app)
            dst = values.get("to") or str(work_dir / f"{kind}-{i}.txt")
            try:
                n = convert.run(kind, values["from"], dst, values.get("arg", ""), work_dir)
            except convert.ConvertError as e:
                print(f"❌ {e}")
                return 1
            print(f"🔀 {n} {kind} → {Path(dst).name}")
            return 0
        pre = by_index[i]
        argv = ["run", f"@{pre.app['id']}", "--no-explain",
                "--allow-read", str(work_dir), "--allow-write", str(work_dir)]
        for k, v in values.items():
            argv += ["--set", f"{pre.keymap.get(k, k)}={v}"]
        if a.i_trust_this:
            argv.append("--i-trust-this")
        if a.timeout:
            argv += ["--timeout", str(a.timeout)]
        try:
            ns = parser.parse_args(argv)
            code = int(cli.cmd_run(ns) or 0)
            if getattr(ns, "stopped_by_user", False):
                raise KeyboardInterrupt  # Ctrl+C is "stopped by you", not a crash
            return code
        except EOFError:
            print("❌ This step wanted someone to type an answer, and a chain can't ask.")
            return 1
        except SystemExit as e:
            return e.code if isinstance(e.code, int) else 1

    work.mkdir(parents=True, exist_ok=True)
    _event(e="plan", work=str(work), steps=[{"i": p.index, "app": p.app.get("name", ""), "icon": p.app.get("icon", "🧩")}
                                             for p in prepared])
    with open(work / "chain.log", "a", encoding="utf-8", errors="replace") as logf:
        real_out = sys.stdout
        sys.stdout = _Tee(real_out, logf)
        try:
            print(f"📁 Work folder: {work}")
            result = ch.run_chain(chain, given, work, run_step, _snapshot, _results_between, log=print)
        finally:
            sys.stdout = real_out

    from . import health, history
    warns: dict[int, str] = {}
    for st in result.steps:
        st.warn = health.assess(st.status, st.files, step_text.get(st.index, ""))
        if st.warn:
            warns[st.index] = st.warn
    mark = {"ok": "✅", "failed": "💥", "skipped": "⏭️ ", "stopped": "⏹️ "}
    worked = sum(1 for s in result.steps if s.status == "ok")
    print("\n" + "━" * 60)
    head = {"ok": "✅ Done", "failed": "💥 Stopped", "stopped": "⏹️  Stopped by you"}[result.status]
    if result.status == "ok" and warns:
        head = "⚠️  Done, but a step looked empty"
    print(f"{head}: {worked} of {len(result.steps)} step(s) worked ({result.seconds:.1f}s)")
    for s in result.steps:
        shown = ", ".join(Path(f).name for f in s.files[:3]) + (" …" if len(s.files) > 3 else "")
        extra = f"  → {shown}" if shown else ""
        why = f"  ({s.note})" if s.note and s.status != "ok" else ""
        if s.warn:
            why = f"  ⚠️ looked empty: {s.warn}"
        took = f"  {s.seconds:.1f}s" if s.status != "skipped" else ""
        print(f"  {s.index} {mark[s.status]} {s.app}{took}{extra}{why}")
    print(f"📁 {work}")
    _event(e="done", status=result.status, seconds=round(result.seconds, 1), work=str(work),
           steps=[{"i": s.index, "app": s.app, "status": s.status, "seconds": round(s.seconds or 0, 1),
                   "files": s.files, "note": s.note or "", "warn": s.warn} for s in result.steps])
    try:
        history.write_run(work, chain.name, params, result, warns)
    except OSError:
        pass
    try:
        from . import report
        report.write(chain.name, params, result, work)
        print("📄 report.html and report.md are in that folder.")
    except OSError:
        pass
    if auto:
        _prune(work)
    store.update_chain(rec["id"], last_run=time.time(), last_status=result.status, last_work=str(work),
                       last_warn=sorted(warns.values()))
    if auto and result.status == "ok":
        _say_what_changed(chain.name, work)
    return {"ok": 0, "failed": 1, "stopped": 130}[result.status]


# ── the other actions ─────────────────────────────────────────────────────────────────

def _fmt_params(c: ch.Chain) -> str:
    return ", ".join(k + (f"={v}" if v else "") for k, v in c.params.items()) or "none"


def cmd_list() -> int:
    from .gui import store
    from .gui.apps import STATUS_ICON, time_ago
    cs = store.chains()
    if not cs:
        print("No chains yet. Make one:\n  s2g chain new recon --param target "
              "--step subs domain={target} out={work}/subs.txt --step ports hosts-file={prev}")
        return 0
    for rec in cs:
        st = STATUS_ICON.get(rec.get("last_status") or "", " ")
        names = " → ".join(s["app"] if isinstance(s, dict) else str(s) for s in rec.get("steps", []))
        print(f"{rec.get('icon', '🔗')} {rec['name']:<22} {st} {time_ago(rec.get('last_run')):<10}{names}")
    print('\nRun one with:  s2g run-chain NAME --set param=value     Details: s2g chain show NAME')
    return 0


def cmd_show(rec: dict) -> int:
    try:
        c = ch.from_dict(rec)
    except ch.ChainError as e:
        print(f"❌ {e}")
        return 2
    print(f"{rec.get('icon', '🔗')} {c.name}" + (f"  ·  {c.description}" if c.description else ""))
    print(f"   parameters: {_fmt_params(c)}")
    for i, s in enumerate(c.steps, 1):
        print(f"   {i}. {s.app}" + ("  (keeps going if it fails)" if s.keep_going else ""))
        for k, v in s.set.items():
            print(f"        {k} = {v}")
    return 0


def cmd_new(a: argparse.Namespace) -> int:
    if not a.name:
        print("❌ Give the chain a name:  s2g chain new NAME --step APP field=value ...")
        return 2
    try:
        params = {}
        for p in a.param or []:
            k, _, v = p.partition("=")
            params[k.strip()] = v
        steps = []
        for tokens in a.step or []:
            steps.append({"app": tokens[0], "set": _parse_pairs(tokens[1:], f"step {tokens[0]}")})
        c = ch.from_dict({"name": a.name, "params": params, "steps": steps,
                          "description": a.description or ""})
        issues = ch.check_references(c)
    except ch.ChainError as e:
        print(f"❌ {e}")
        return 2
    if issues:
        print("❌ " + "\n❌ ".join(issues))
        return 2
    return _save_chain(c, a.replace, check_apps=True)


def _save_chain(c: ch.Chain, replace: bool, check_apps: bool) -> int:
    from .gui import store
    existing = [x for x in store.chains() if x["name"].lower() == c.name.lower()]
    if existing and not replace:
        print(f"❌ You already have a chain called {c.name!r}. Pick another name, or add --replace.")
        return 2
    for step in c.steps:
        if convert.is_convert(step.app):
            bad = convert.check_step(step.app, step.set)
            if bad:
                print(f"❌ {step.app}: " + "; ".join(bad))
                return 2
            continue
        _, why = _app_for(step.app)
        if why:
            if check_apps:
                print(f"❌ {why}")
                return 2
            print(f"⚠️  {why}  (the chain is saved; pin that app before running it)")
    for x in existing:
        store.remove_chain(x["id"])
    store.add_chain(c.to_dict())
    print(f"🔗 Saved chain {c.name!r}: " + " → ".join(s.app for s in c.steps))
    print(f"   parameters: {_fmt_params(c)}")
    print(f"\nCheck it:  s2g run-chain \"{c.name}\" --dry-run" +
          "".join(f" --set {k}=..." for k, v in c.params.items() if v == ""))
    return 0


def cmd_export(rec: dict, file: Optional[str]) -> int:
    data = ch.from_dict(rec).to_dict()
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if file:
        Path(file).expanduser().write_text(text, encoding="utf-8")
        print(f"📤 Wrote {file}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_import(a: argparse.Namespace) -> int:
    if not a.name:
        print("❌ Which file?  s2g chain import recon.json")
        return 2
    path = Path(a.name).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        c = ch.from_dict(data)
        issues = ch.check_references(c)
    except OSError as e:
        print(f"❌ Can't read {path}: {e.strerror or e}")
        return 2
    except json.JSONDecodeError as e:
        print(f"❌ {path.name} isn't valid JSON (line {e.lineno}: {e.msg}).")
        return 2
    except ch.ChainError as e:
        print(f"❌ {e}")
        return 2
    if issues:
        print("❌ " + "\n❌ ".join(issues))
        return 2
    return _save_chain(c, a.replace, check_apps=False)


def _say_what_changed(chain_name: str, work: Path) -> None:
    """After a run: one line on how it differs from the run before."""
    from . import history
    runs = [r for r in history.list_runs(chain_name) if r.status in ("ok", "?")]
    mine = [r for r in runs if r.path == work]
    others = [r for r in runs if r.path != work and r.name < work.name]
    if not mine or not others:
        return
    add, rem = history.summary(history.diff(others[0].path, work))
    if add or rem:
        print(f"🔁 Since the last run: {add} new, {rem} gone.  See it: s2g chain diff {chain_name!r}")
    else:
        print("🔁 Same results as the last run.")


def cmd_history(rec: dict) -> int:
    from . import history
    runs = history.list_runs(rec["name"])
    if not runs:
        print(f"No runs of {rec['name']!r} yet. Run it with: s2g run-chain {rec['name']!r}")
        return 0
    print(f"{rec.get('icon') or '🔗'} {rec['name']}: {len(runs)} run(s), newest first\n")
    for r in runs:
        p = ", ".join(f"{k}={v}" for k, v in r.params.items())
        print(f"  {r.name}  {r.label:<28} {r.seconds:>6.1f}s  {p}")
        for w in r.warns:
            print(f"      ⚠️ looked empty: {w}")
    print(f"\nWhat changed between two: s2g chain diff {rec['name']!r} [--from RUN] [--to RUN]")
    return 0


def cmd_diff(a: argparse.Namespace, rec: dict) -> int:
    from . import history
    runs = history.list_runs(rec["name"])
    old = history.pick(runs, a.run_from or "prev")
    new = history.pick(runs, a.run_to or "last")
    if len(runs) < 2 and not (a.run_from and a.run_to):
        print(f"❌ Need at least two runs of {rec['name']!r} to compare. See them with: s2g chain history {rec['name']!r}")
        return 2
    if not old or not new:
        print("❌ Couldn't find those runs. See them with: s2g chain history " + repr(rec["name"]))
        return 2
    print(history.format_diff(history.diff(old.path, new.path), old.label, new.label))
    return 0


def cmd_chain(a: argparse.Namespace) -> int:
    from .gui import store
    action = "run" if a.cmd == "run-chain" else a.action
    if action == "list":
        return cmd_list()
    if action == "new":
        return cmd_new(a)
    if action == "import":
        return cmd_import(a)
    rec = _need_chain(a.name)
    if not rec:
        return 2
    if action == "show":
        return cmd_show(rec)
    if action == "export":
        return cmd_export(rec, a.file)
    if action == "history":
        return cmd_history(rec)
    if action == "diff":
        return cmd_diff(a, rec)
    if action == "rm":
        store.remove_chain(rec["id"])
        print(f"🗑️  Removed chain {rec['name']!r}. Its saved apps are untouched.")
        return 0
    return cmd_run(a, rec)


# ── recipes ───────────────────────────────────────────────────────────────────────────

def cmd_recipe(a: argparse.Namespace) -> int:
    from . import recipes
    from .gui import store
    if a.action == "list":
        for r in recipes.load():
            print(f"{r.icon} {r.id:<18} {r.name}  ({len(r.slots)} tool step(s))")
            print(f"   {r.about}")
        print("\nSee one:  s2g recipe show ID      Add one:  s2g recipe add ID")
        return 0
    r = recipes.get(a.id or "")
    if not r:
        print(f"❌ No recipe called {a.id!r}. See them with: s2g recipe list")
        return 2
    apps = store.apps()
    if a.action == "show":
        print(f"{r.icon} {r.name}\n   {r.about}\n   parameters: " + (", ".join(r.params) or "none"))
        for i, st in enumerate(r.steps, 1):
            if "convert" in st:
                print(f"   {i}. 🔀 convert {st['convert']}")
                continue
            sl = next(x for x in r.slots if x.role == st["role"])
            g = recipes.guess_app(sl, apps)
            print(f"   {i}. {sl.label}  [{sl.role}]" + (f"   → your best match: {g['name']}" if g else "   → no matching saved app yet"))
        return 0
    choice: dict[str, dict] = {}
    for pair in a.app or []:
        role, _, name = pair.partition("=")
        choice.setdefault(role.strip(), {})["app"] = name.strip()
    for pair in a.field or []:
        key, _, field_ = pair.partition("=")
        role, _, kind = key.partition(".")
        if kind not in ("in", "out"):
            print(f"❌ --field wants ROLE.in=FIELD or ROLE.out=FIELD, not {pair!r}")
            return 2
        choice.setdefault(role.strip(), {})[kind] = field_.strip()
    for sl in r.slots:
        if not choice.get(sl.role, {}).get("app"):
            g = recipes.guess_app(sl, apps)
            if g:
                choice.setdefault(sl.role, {})["app"] = g["name"]
                print(f"🔎 {sl.label}: using your app {g['name']!r}")
    fit = recipes.fit(r, choice, a.name or "")
    if fit.problems:
        print("❌ Can't add this recipe yet:")
        for p in fit.problems:
            print(f"   • {p}")
        print("\nPin the tools you need (s2g pin ...) or choose with  --app ROLE=APP  and  --field ROLE.in=FIELD")
        return 2
    return _save_chain(ch.from_dict(fit.chain), a.replace, check_apps=True)


# ── fixing the values saved with an app ───────────────────────────────────────────────

HUGE_RE = re.compile(r"Step \d+ \((.+?)\): the saved app has (\w+)=")


def unset_values(app_id: str, fields: list[str]) -> list[str]:
    """Forget these saved values on an app. Returns the ones that were actually there."""
    from .gui import store
    app = store.app(app_id)
    if not app:
        return []
    vals = dict(app.get("values") or {})
    gone = [f for f in fields if f in vals]
    for f in gone:
        vals.pop(f)
    if gone:
        store.update_app(app_id, values=vals)
    return gone


def cmd_app(a: argparse.Namespace) -> int:
    app, why = _app_for(a.name)
    if not app:
        print(f"❌ {why}")
        return 2
    vals = app.get("values") or {}
    if a.action == "show":
        print(f"{app.get('icon', '🧩')} {app['name']}  ({app['script']})")
        for k, v in vals.items():
            print(f"   {k} = {'••••' if _SECRETISH.search(k) else v}")
        if not vals:
            print("   no saved values")
        return 0
    if not a.fields:
        print("❌ Which fields?  s2g app unset NAME field [field ...]")
        return 2
    gone = unset_values(app["id"], a.fields)
    if not gone:
        print(f"Nothing to do: {app['name']} has no saved {', '.join(a.fields)}. See what it has: s2g app show {app['name']}")
        return 0
    print(f"🧹 Cleared {', '.join(gone)} on {app['name']}. Its other saved values are untouched.")
    return 0


def cmd_scope(a: argparse.Namespace) -> int:
    from . import scope
    rules = scope.load()
    if a.action == "list":
        if not rules:
            print("Scope is empty, so chains run against anything you type.\n"
                  "To only allow certain targets: s2g scope add example.com 10.0.0.0/24")
            return 0
        print("Allowed targets (a domain covers its subdomains):")
        for r in rules:
            print(f"  {r}")
        return 0
    if a.action == "clear":
        scope.save([])
        print("Scope cleared. Chains run against anything you type again.")
        return 0
    if not a.items:
        print("❌ Give at least one domain, IP or CIDR range.")
        return 2
    if a.action == "check":
        bad = 0
        for it in a.items:
            ok = scope.allowed(it, rules)
            bad += not ok
            print(f"  {'✅ in scope' if ok else '❌ OUT of scope'}  {it}")
        return 1 if bad else 0
    items = [scope.normalise(i) for i in a.items]
    if not all(items):
        print("❌ Those must be domains, IPs or CIDR ranges: " + ", ".join(i for i, n in zip(a.items, items) if not n))
        return 2
    if a.action == "add":
        scope.save(rules + items)
        print("✅ Added: " + ", ".join(items) + "\n   Chains now refuse targets outside the list.")
    else:
        scope.save([r for r in rules if r not in items])
        print("🗑️  Removed: " + ", ".join(items))
    return 0
