"""S2G command line: a dev harness for the engine until the GUI lands in Phase 3.

    python -m s2gui analyze script.py
    python -m s2gui run script.py --set width=800 --set input_folder=./pics
    python -m s2gui envs            # list cached environments
"""
from __future__ import annotations

import argparse
import sys
import threading

from .analyzer import analyze
from .analyzer.__main__ import BADGE, show
from .envbuilder import BlockedError, build_env, list_envs
from .runner import MissingValueError, ScriptRun, StderrFilter, build_plan


def _parse_sets(pairs: list[str]) -> dict[str, str]:
    out = {}
    for p in pairs:
        if "=" not in p:
            sys.exit(f"--set needs name=value, got {p!r}")
        k, v = p.split("=", 1)
        out[k.strip()] = v
    return out


def cmd_run(a: argparse.Namespace) -> int:
    report = analyze(a.script)
    print(f"\n🔎 {a.script}: {report.interface} interface, {len(report.inputs)} input(s), "
          f"risk {BADGE[report.risk_level]}")

    # 1. gatekeeping
    if not report.can_run:
        print("\n❌ This script can't run as-is:")
        for b in report.bugs:
            if b.blocking:
                print(f"   line {b.line}: {b.message}" if b.line else f"   {b.message}")
        return 2
    if report.risk_level in ("high", "critical") and not a.i_trust_this:
        print("\n⚠️  This script does risky things:")
        for s in report.security:
            if s.severity in ("high", "critical"):
                print(f"   {BADGE[s.severity]} {s.message}")
        if input("\nType RUN to run it anyway, anything else to cancel: ").strip() != "RUN":
            print("Cancelled. Good call if you don't know where it came from.")
            return 3

    # 2. collect values (from --set, then ask for missing required ones)
    values = _parse_sets(a.set or [])
    for f in report.inputs:
        if f.source in ("input()", "constant") or f.name in values:
            continue
        if f.required and f.default is None:
            hint = f" ({', '.join(map(str, f.choices))})" if f.choices else ""
            values[f.name] = input(f"   {f.label}{hint}: ")
    try:
        plan = build_plan(report, values)
    except (MissingValueError, ValueError) as e:
        print(f"❌ {e}")
        return 2

    # 3. environment
    print()
    try:
        env = build_env(report, log=print, check_vulns=not a.no_vuln_check, extra_packages=a.extra)
    except BlockedError as e:
        print(f"⛔ Blocked: {e}")
        return 3
    if not env.ok:
        print(f"❌ {env.error}")
        for pkg, why in env.failed_packages.items():
            print(f"   {pkg}: {why}")
        return 4

    # 4. run
    print(f"\n▶️  {plan.preview}")
    for n in plan.notes:
        print(f"ℹ️  {n}")
    print("─" * 60)

    errfilter = StderrFilter()

    def on_output(text: str, stream: str) -> None:
        if stream == "err" and not a.verbose:
            text = errfilter.feed(text)
        sys.stdout.write(text)
        sys.stdout.flush()

    run_ref: dict = {}

    def on_waiting(prompt: str) -> None:
        def ask():
            try:
                line = sys.stdin.readline()
            except Exception:
                line = ""
            if line == "":
                run_ref["r"].close_input()
            else:
                run_ref["r"].send_input(line.rstrip("\n"), echo=False)
        threading.Thread(target=ask, daemon=True).start()

    run = ScriptRun(env.python, plan, on_output=on_output, on_waiting=on_waiting, timeout=a.timeout)
    run_ref["r"] = run
    run.start()
    try:
        result = run.wait()
    except KeyboardInterrupt:
        run.stop()
        result = run.wait()

    print("─" * 60)
    if result.stopped_by_user:
        print(f"⏹️  Stopped after {result.seconds:.1f}s")
    elif result.success:
        print(f"✅ Finished in {result.seconds:.1f}s")
    else:
        print(f"💥 Crashed (exit code {result.exit_code}) after {result.seconds:.1f}s")
        if result.crash:
            c = result.crash
            where = f" (line {c.line})" if c.line else ""
            print(f"   What happened{where}: {c.explanation}")
            if c.suggestion:
                print(f"   Try this: {c.suggestion}")
            if errfilter.hidden and not a.verbose:
                print("   (Technical details hidden. Add --verbose to see the full error.)")
    return result.exit_code


def main() -> None:
    p = argparse.ArgumentParser(prog="s2g", description="S2G: run any Python tool without the terminal")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("analyze", help="show the health report")
    pa.add_argument("script")

    pr = sub.add_parser("run", help="analyze, build the environment and run")
    pr.add_argument("script")
    pr.add_argument("--set", action="append", metavar="NAME=VALUE", help="fill in a form field")
    pr.add_argument("--extra", action="append", metavar="PACKAGE", help="extra pip package to install")
    pr.add_argument("--timeout", type=float, help="stop the script after N seconds")
    pr.add_argument("--i-trust-this", action="store_true", help="skip the risky-script confirmation")
    pr.add_argument("--no-vuln-check", action="store_true", help="skip the OSV vulnerability lookup")
    pr.add_argument("--verbose", action="store_true", help="show full error tracebacks")

    pg = sub.add_parser("gui", help="open the S2G window")
    pg.add_argument("script", nargs="?")
    sub.add_parser("install-launcher", help="add S2G to your app menu and right-click 'Open with'")

    sub.add_parser("envs", help="list cached environments")

    a = p.parse_args()
    if a.cmd == "analyze":
        show(a.script)
    elif a.cmd == "gui":
        from .gui import main as gui_main
        sys.exit(gui_main([a.script] if a.script else []))
    elif a.cmd == "install-launcher":
        from .gui import install_launcher
        f = install_launcher()
        print(f"✅ Added S2G to your app menu ({f}).")
        print("   You can now right-click any .py file → Open With → S2G.")
    elif a.cmd == "envs":
        for e in list_envs():
            print(e)
    elif a.cmd == "run":
        sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
