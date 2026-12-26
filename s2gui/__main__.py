"""S2G command line.

    s2g gui [script.py | github-link]
    s2g analyze script.py|link
    s2g run script.py|link --set width=800 --set input_folder=./pics
    s2g fetch https://github.com/owner/repo     # download only, list the scripts
    s2g envs                                    # list cached environments
    s2g pin script.py --name tool --set x=1     # save as an app, then: s2g run @tool
    s2g apps / s2g unpin tool
    s2g scan ~/tools [--pin-all]                # find every runnable tool in a folder
    s2g ai setup                                # AI explains crashes (run ... --explain)
    s2g chain new recon --param target --step subs domain={target} out={work}/subs.txt --step ports hosts-file={prev}
    s2g run-chain recon --set target=example.com   # saved apps in a row, results passed along as files

Anywhere a script goes, a GitHub link works too (repo, file, gist, or owner/repo).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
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


def can_ask() -> bool:
    """True only when someone can actually type an answer: stdin is a terminal AND we're in the
    foreground. Under `timeout`, `&` or a pipe the terminal is there but reading it would freeze."""
    try:
        if not sys.stdin.isatty():
            return False
        return os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except (OSError, AttributeError, ValueError):
        return False


def resolve_script(arg: str, pick: str | None = None, fresh: bool = False) -> str:
    """A local path stays as it is; a link is downloaded first and the best script chosen."""
    from .intake import FetchError, fetch, looks_like_link, parse_link
    if not looks_like_link(arg):
        return arg
    try:
        got = fetch(parse_link(arg), log=print, fresh=fresh)
    except FetchError as e:
        sys.exit(f"❌ {e}")
    if pick:
        for e in got.entries:
            if e.rel(got.folder) == pick or e.path.name == pick:
                return str(e.path)
        sys.exit(f"❌ No script called {pick!r} in there. Run `s2g fetch {arg}` to see the list.")
    for n in got.notes:
        print(f"⚠️  {n}")
    if got.obvious:
        print(f"📄 Using {got.best.rel(got.folder)}")
        return str(got.best.path)
    print(f"\n{len(got.entries)} scripts look runnable:")
    for i, e in enumerate(got.entries[:20], 1):
        print(f"  {i:>2}. {e.rel(got.folder)}" + (f"   ({', '.join(e.reasons)})" if e.reasons else ""))
    if not can_ask():
        print(f"📄 Using the best guess: {got.best.rel(got.folder)} (choose with --pick)")
        return str(got.best.path)
    ans = input("Which one? [1] ").strip() or "1"
    try:
        return str(got.entries[int(ans) - 1].path)
    except (ValueError, IndexError):
        sys.exit("Cancelled.")


def cmd_fetch(a: argparse.Namespace) -> int:
    from .intake import FetchError, fetch, parse_link
    try:
        got = fetch(parse_link(a.link), log=print, fresh=a.fresh)
    except FetchError as e:
        print(f"❌ {e}")
        return 1
    for n in got.notes:
        print(f"⚠️  {n}")
    print(f"\n📁 {got.folder}")
    print("Scripts, best guess first:")
    for e in got.entries[:30]:
        print(f"  • {e.rel(got.folder)}" + (f"   ({', '.join(e.reasons)})" if e.reasons else ""))
    print(f"\nNext: s2g gui {got.best.path}")
    return 0


def find_app(name: str):
    from .gui import store
    name = name.lstrip("@").strip().lower()
    apps = store.apps()
    hit = [x for x in apps if x["id"].lower() == name] or \
          [x for x in apps if x["name"].lower() == name] or \
          [x for x in apps if x["name"].lower().startswith(name)]
    return hit[0] if len(hit) == 1 else (None if not hit else hit)


def cmd_apps(a: argparse.Namespace) -> int:
    from .gui import store
    from .gui.apps import STATUS_ICON, time_ago
    apps = store.apps()
    if not apps:
        print("No saved apps yet. Pin one with:  s2g pin script.py --name NAME --set field=value\n(or open it in the window and click 📌 Pin as app)")
        return 0
    for x in apps:
        st = STATUS_ICON.get(x.get("last_status") or "", " ")
        head = f"  ·  {x['last_headline']}" if x.get("last_headline") else ""
        print(f"{x.get('icon', '🧩')} {x['name']:<24} {st} {time_ago(x.get('last_run')):<10}{head}")
        print(f"   {x['script']}")
    print('\nRun one with:  s2g run @"NAME"   (add --set NAME=VALUE to change a field)')
    return 0


def cmd_pin(a: argparse.Namespace) -> int:
    from .gui import store
    from .gui.apps import guess_icon, suggest_name
    from . import sandbox as sb
    from .intake import origin_of
    script = resolve_script(a.script, a.pick, a.fresh)
    path = Path(script).expanduser().resolve()
    if not path.is_file():
        print(f"❌ Can't find {script}")
        return 2
    report = analyze(str(path))
    values = _parse_sets(a.set or [])
    known = {f.name for f in report.inputs}
    values = {(k if k in known else k.replace("-", "_")): v for k, v in values.items()}
    unknown = [k for k in values if k not in known]
    if unknown:
        print(f"❌ {path.name} has no field called: {', '.join(unknown)}")
        if known:
            print("   Fields it has: " + ", ".join(sorted(known)))
        return 2
    origin = origin_of(path)
    name = (a.name or suggest_name(str(path), origin)).strip()
    if find_app(name) and not isinstance(find_app(name), list) and \
            find_app(name)["name"].lower() == name.lower():
        print(f"❌ You already have an app called {name!r}. Pick another --name or `s2g unpin {name}` first.")
        return 2
    perms = sb.default_permissions(report, downloaded=bool(origin))
    if a.sandbox is not None:
        perms.enabled = a.sandbox and sb.available()
    perms.network = perms.network or a.allow_net
    secret = {f.name for f in report.inputs if f.widget == "password"}
    dropped = [k for k in values if k in secret]
    app = store.add_app(str(path), name, a.icon or guess_icon(report, name), values, perms.to_dict(),
                        trusted=a.i_trust_this, secret_fields=secret)
    print(f"📌 Pinned {app['icon']} {app['name']}  →  {path}")
    for k, v in app["values"].items():
        print(f"   {k} = {v}")
    if dropped:
        print(f"   (not saved, secret: {', '.join(dropped)})")
    print("   sandbox: " + ("on" + (", internet allowed" if perms.network else ", no internet")
                            if perms.enabled else "off"))
    print(f'\nRun it with:  s2g run @"{app["name"]}"')
    return 0


def _maybe_explain(a, report, plan, result, values, sandboxed) -> None:
    from . import ai
    cfg = ai.load()
    if a.no_explain:
        return
    if not cfg.ready:
        if a.explain:
            print("🤖 AI isn't set up yet. Run: s2g ai setup")
        else:
            print("💡 Want this explained in plain English? Set up AI once with: s2g ai setup")
        return
    if not a.explain:
        if not can_ask():
            print("🤖 Add --explain to have AI explain this crash.")
            return
        try:
            ans = input(f"🤖 Ask {cfg.describe()} to explain it? [Y/n] ").strip().lower()
        except EOFError:
            return
        if ans not in ("", "y", "yes"):
            return
    secrets = tuple(str(values.get(f.name) or "") for f in report.inputs if f.widget == "password")
    print(f"🤖 Asking {cfg.describe()}… (sending the error and nearby code, secrets masked)")
    try:
        text = ai.explain_crash(cfg, script=report.script, command=plan.preview, errors=result.errors,
                                output=result.output, crash=result.crash, report=report,
                                secrets=secrets, sandboxed=sandboxed)
    except ai.AIError as e:
        print(f"❌ {e}")
        return
    print()
    for line in text.splitlines():
        print("   " + line)


def cmd_ai(a: argparse.Namespace) -> int:
    from . import ai
    cfg = ai.load()
    if a.action == "setup":
        provider = a.provider
        if not provider:
            names = list(ai.PROVIDERS)
            for i, n in enumerate(names, 1):
                print(f"  {i}. {ai.PROVIDERS[n][0]}")
            try:
                provider = names[int(input("Which one? [1] ").strip() or "1") - 1]
            except (ValueError, IndexError, EOFError, KeyboardInterrupt):
                print("\nCancelled.")
                return 2
        if provider not in ai.PROVIDERS:
            print(f"❌ Pick one of: {', '.join(ai.PROVIDERS)}")
            return 2
        label, url, model, needs_key = ai.PROVIDERS[provider]
        key = a.key or ""
        if needs_key and not key:
            env = os.environ.get(ai.KEY_ENV[provider], "")
            if env:
                print(f"Using {ai.KEY_ENV[provider]} from your environment (not saved to disk).")
            else:
                import getpass
                try:
                    key = getpass.getpass(f"{label} API key (hidden while you type): ").strip()
                except (EOFError, KeyboardInterrupt):
                    print("\nCancelled: nothing was saved.")
                    return 2
                if not key:
                    print("Cancelled: no key.")
                    return 2
        new = ai.AIConfig(provider, key, a.model or "", a.url or "")
        ai.save(new)
        print(f"✅ Saved: {new.describe()}" + (f", key {ai.mask_key(key)}" if key else ""))
        print("   Checking it works…")
        try:
            ai.test(new)
            print("   ✅ The AI answered. Crashes can now be explained: s2g run ... --explain")
        except ai.AIError as e:
            print(f"   ⚠️  {e}\n   Settings are saved anyway. Fix them with: s2g ai setup")
            return 1
        return 0
    if a.action == "test":
        if not cfg.ready:
            print("AI isn't set up. Run: s2g ai setup")
            return 2
        try:
            ai.test(cfg)
            print(f"✅ {cfg.describe()} answered.")
            return 0
        except ai.AIError as e:
            print(f"❌ {e}")
            return 1
    if a.action == "off":
        ai.clear()
        print("🗑️  AI settings and key removed.")
        return 0
    if not cfg.provider:
        print("AI crash explanations: not set up.\nSet up with: s2g ai setup "
              "(Anthropic, OpenAI-compatible, or Ollama on this computer)")
    else:
        src = "saved" if cfg.api_key else (f"from ${ai.KEY_ENV.get(cfg.provider, '')}" if cfg.key else "none")
        print(f"AI: {cfg.describe()}\n   key: {ai.mask_key(cfg.api_key) or src}\n   address: {cfg.url}")
    return 0


def cmd_scan(a: argparse.Namespace) -> int:
    from .gui import store
    from .gui.apps import guess_icon
    from .scan import scan_folder, short_problem, summary
    from . import sandbox as sb
    from .intake import origin_of
    root = Path(a.folder).expanduser()
    if not root.is_dir():
        print(f"❌ {a.folder} isn't a folder")
        return 2
    print(f"🔍 Scanning {root} (reading code only, nothing runs)…")
    res = scan_folder(root)
    pinned = {x["script"] for x in store.apps()}
    if not res.tools:
        print(f"No runnable Python tools found ({res.files_seen} .py files looked at).")
        return 0
    ready = [t for t in res.tools if t.ready]
    print(f"\nFound {len(res.tools)} tool(s), {len(ready)} ready to run "
          f"({res.files_seen} .py files, {res.seconds:.1f}s)" + (" (stopped early, big folder)" if res.truncated else ""))
    shown = res.tools if a.all else res.tools[:40]
    w = max(len(t.name) for t in shown)
    for i, t in enumerate(shown, 1):
        mark = "📌" if str(t.path) in pinned else ("  " if t.ready else "⛔")
        risk = BADGE[t.report.risk_level] if t.report else ""
        print(f" {i:>3}. {mark} {t.name:<{w}}  {risk}  {summary(t)}")
        print(f"        {t.where(res.root)}")
        if not t.ready:
            print(f"        can't run: {short_problem(t, 100)}")
    if len(res.tools) > len(shown):
        print(f"   …and {len(res.tools) - len(shown)} more (add --all)")

    if a.pin_all:
        names = {x["name"].lower() for x in store.apps()}
        n = 0
        for t in ready:
            if str(t.path) in pinned:
                continue
            name, k = t.name, 2
            while name.lower() in names:
                name, k = f"{t.name} {k}", k + 1
            perms = sb.default_permissions(t.report, downloaded=bool(origin_of(t.path)))
            store.add_app(str(t.path), name, guess_icon(t.report, name), {}, perms.to_dict())
            names.add(name.lower())
            n += 1
        print(f"\n📌 Pinned {n} new app(s). See them with: s2g apps" if n else "\nEverything ready is already pinned.")
    else:
        print(f"\nPin one:  s2g pin PATH --name NAME      Pin every ready one:  s2g scan {a.folder} --pin-all")
    return 0


def cmd_update(a: argparse.Namespace) -> int:
    from . import __version__, updates
    print(f"S2G {__version__}: checking GitHub for a newer version…")
    try:
        rel = updates.check()
    except updates.UpdateError as e:
        print(f"⚠️  {e}")
        return 1
    if not rel.newer:
        print(f"✅ You're up to date ({__version__} is the latest).")
        return 0
    print(f"✨ S2G {rel.version} is out" + (f" (released {rel.published})" if rel.published else "") + ".")
    if rel.notes:
        print("\nWhat's new:\n" + "\n".join("  " + ln for ln in rel.notes.splitlines()[:25]))
    kind = updates.install_kind()
    if kind == "appimage":
        print(f"\nOpen S2G → ℹ️ About → 🔄 Check for updates to install it in one click,\nor download it: {rel.url}")
    elif kind == "windows":
        print(f"\nDownload the new installer and run it (it updates S2G in place):\n  {rel.windows_url or rel.url}")
    else:
        print(f"\nUpdate with:\n  {updates.update_command(kind)}")
    return 0


def cmd_unpin(a: argparse.Namespace) -> int:
    from .gui import store
    app = find_app(a.name)
    if isinstance(app, list):
        print("❌ More than one app matches: " + ", ".join(x["name"] for x in app))
        return 2
    if not app:
        print(f"❌ No saved app called {a.name.lstrip('@')!r}. See them with: s2g apps")
        return 2
    store.remove_app(app["id"])
    print(f"🗑️  Unpinned {app['name']}")
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    app = None
    if a.script.startswith("@"):
        app = find_app(a.script)
        if isinstance(app, list):
            print("❌ More than one app matches: " + ", ".join(x["name"] for x in app))
            return 2
        if not app:
            print(f"❌ No saved app called {a.script[1:]!r}. See them with: s2g apps")
            return 2
        a.script = app["script"]
        if app.get("trusted"):
            a.i_trust_this = True
        print(f"{app.get('icon', '🧩')} {app['name']}")
    a.script = resolve_script(a.script, a.pick, a.fresh)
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
    values = {**((app or {}).get("values") or {}), **_parse_sets(a.set or [])}
    for f in report.inputs:
        if f.source in ("input()", "constant") or f.name in values:
            continue
        if f.required and f.default is None:
            hint = f" ({', '.join(map(str, f.choices))})" if f.choices else ""
            values[f.name] = input(f"   {f.label}{hint}: ")
    from .runner.command import anchor_relative
    values = anchor_relative(report, values, Path.cwd())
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

    # 4. sandbox
    from . import sandbox as sb
    from .intake import origin_of
    perms = sb.default_permissions(report, downloaded=bool(origin_of(Path(a.script))))
    if app and app.get("perms"):
        perms = sb.Permissions.from_dict(app["perms"])
    if a.sandbox is not None:
        perms.enabled = a.sandbox and sb.available()
        if a.sandbox and not sb.available():
            print(f"⚠️  Can't sandbox: {sb.availability()[1]}")
    perms.network = perms.network or a.allow_net
    perms.read += [str(Path(x).expanduser().resolve()) for x in (a.allow_read or [])]
    perms.write += [str(Path(x).expanduser().resolve()) for x in (a.allow_write or [])]
    rd, wr = sb.form_paths(report, values)
    perms.read += [x for x in rd if x not in perms.read]
    perms.write += [x for x in wr if x not in perms.write]
    project = sb.project_folder(Path(a.script), plan.cwd)

    # 5. run
    print(f"\n▶️  {plan.preview}")
    print(perms.summary(project))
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

    run = ScriptRun(env.python, plan, on_output=on_output, on_waiting=on_waiting, timeout=a.timeout,
                    sandbox=perms, project=project)
    run_ref["r"] = run
    from .runner import results as rs
    watch = rs.watch_dirs(project, plan.cwd, perms.write)
    before = rs.snapshot(watch)
    run.start()
    try:
        result = run.wait()
    except KeyboardInterrupt:
        run.stop()
        result = run.wait()

    print("─" * 60)
    head = rs.headline(result.output + "\n" + result.errors)
    changed = rs.changes(before, rs.snapshot(watch))
    if head and (result.success or result.stopped_by_user):
        print(f"📊 {head}")
    gripe = rs.complaint(result.output + "\n" + result.errors) if result.success else None
    if gripe and not any(not c.is_log for c in changed):
        print(f"⚠️  It exited normally, but reported a problem: {gripe}")
    for lbl, pth in rs.missing_outputs(report, values, plan.cwd, changed):
        print(f"⚠️  {pth} ({lbl}) wasn't created")
    if changed:
        print("📄 Results:")
        for c in changed[:15]:
            tag = "log" if c.is_log else c.kind
            print(f"   {tag:7} {c.path}  ({rs.human_size(c.size)})")
        if len(changed) > 15:
            print(f"   ...and {len(changed) - 15} more")
    if result.stopped_by_user:
        print(f"⏹️  Stopped after {result.seconds:.1f}s")
    elif result.success:
        print(f"✅ Finished in {result.seconds:.1f}s")
        if result.blocked is not None:
            print(f"🛡️  {result.blocked.message}")
            print("   If you trust it, run again with --allow-net")
    elif result.blocked is not None:
        b = result.blocked
        flag = {"network": "--allow-net", "read": f"--allow-read {b.path}",
                "write": f"--allow-write {b.path}"}[b.kind]
        print(f"🛡️  Blocked by the sandbox: {b.message}")
        print(f"   If you trust it, run again with {flag}")
    else:
        if getattr(report, "runtime", "python") == "python":
            print(f"💥 Crashed (exit code {result.exit_code}) after {result.seconds:.1f}s")
        else:
            print(f"⚠️  The program exited with code {result.exit_code} after {result.seconds:.1f}s "
                  "(often just a usage message, check the output above)")
        if result.crash:
            c = result.crash
            from .analyzer.deps import _local_modules
            from .runner.crash import localize
            localize(c, _local_modules(Path(a.script)))
            where = f" (line {c.line})" if c.line else ""
            print(f"   What happened{where}: {c.explanation}")
            if c.suggestion:
                print(f"   Try this: {c.suggestion}")
            if errfilter.hidden and not a.verbose:
                print("   (Technical details hidden. Add --verbose to see the full error.)")
        _maybe_explain(a, report, plan, result, values, perms.enabled)
    if app:
        import time as _t
        from .gui import store
        status = ("stopped" if result.stopped_by_user else "blocked" if result.blocked is not None and
                  not result.success else "crash" if not result.success else
                  "warn" if (result.blocked is not None or gripe) else "ok")
        store.update_app(app["id"], last_run=_t.time(), last_status=status,
                         last_headline=head if status in ("ok", "stopped", "warn") else None)
    a.stopped_by_user = bool(result.stopped_by_user)  # chains read this to tell Ctrl+C from a crash
    return result.exit_code


def build_parser() -> argparse.ArgumentParser:
    from . import __version__
    p = argparse.ArgumentParser(prog="s2g", description="S2G: run any Python tool without the terminal")
    p.add_argument("--version", action="version", version=f"S2G {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("analyze", help="show the health report")
    pa.add_argument("--fresh", action="store_true", help="download links again even if S2G has a recent copy")
    pa.add_argument("script", help="a .py file or a GitHub link")
    pa.add_argument("--pick", metavar="FILE", help="which script to use when a repo has several")

    pf = sub.add_parser("fetch", help="download a GitHub repo/file/gist (runs nothing)")
    pf.add_argument("--fresh", action="store_true", help="download links again even if S2G has a recent copy")
    pf.add_argument("link")

    pr = sub.add_parser("run", help="analyze, build the environment and run")
    pr.add_argument("--fresh", action="store_true", help="download links again even if S2G has a recent copy")
    pr.add_argument("script", help='a .py file, a GitHub link, or a saved app: @"name"')
    pr.add_argument("--pick", metavar="FILE", help="which script to use when a repo has several")
    pr.add_argument("--set", action="append", metavar="NAME=VALUE", help="fill in a form field")
    pr.add_argument("--extra", action="append", metavar="PACKAGE", help="extra pip package to install")
    pr.add_argument("--timeout", type=float, help="stop the script after N seconds")
    pr.add_argument("--i-trust-this", action="store_true", help="skip the risky-script confirmation")
    pr.add_argument("--no-vuln-check", action="store_true", help="skip the OSV vulnerability lookup")
    pr.add_argument("--verbose", action="store_true", help="show full error tracebacks")
    sbx = pr.add_mutually_exclusive_group()
    sbx.add_argument("--sandbox", dest="sandbox", action="store_true", default=None,
                     help="run inside the sandbox (default for downloaded code)")
    sbx.add_argument("--no-sandbox", dest="sandbox", action="store_false",
                     help="run with your normal permissions")
    pr.add_argument("--allow-net", action="store_true", help="let the sandboxed script use the internet")
    pr.add_argument("--allow-read", action="append", metavar="PATH", help="extra folder/file it may read")
    pr.add_argument("--allow-write", action="append", metavar="PATH", help="extra folder/file it may change")
    xp = pr.add_mutually_exclusive_group()
    xp.add_argument("--explain", action="store_true", help="if it crashes, have AI explain it without asking")
    xp.add_argument("--no-explain", action="store_true", help="never offer an AI explanation")

    pg = sub.add_parser("gui", help="open the S2G window")
    pg.add_argument("script", nargs="?", help="a .py file or a GitHub link")
    il = sub.add_parser("install-launcher", help="add S2G to your app menu and right-click 'Open with'")
    il.add_argument("--remove", action="store_true", help="take S2G back out of the app menu")

    sub.add_parser("envs", help="list cached environments")
    sub.add_parser("apps", help="list your saved apps")

    pp = sub.add_parser("pin", help="save a script as an app with preset values")
    pp.add_argument("--fresh", action="store_true", help="download links again even if S2G has a recent copy")
    pp.add_argument("script", help="a .py file or a GitHub link")
    pp.add_argument("--name", help="app name (default: guessed from the script)")
    pp.add_argument("--icon", help="an emoji for the tile")
    pp.add_argument("--pick", metavar="FILE", help="which script to use when a repo has several")
    pp.add_argument("--set", action="append", metavar="NAME=VALUE", help="preset a form field")
    pp.add_argument("--i-trust-this", action="store_true", help="don't ask about risky code when running")
    psb = pp.add_mutually_exclusive_group()
    psb.add_argument("--sandbox", dest="sandbox", action="store_true", default=None)
    psb.add_argument("--no-sandbox", dest="sandbox", action="store_false")
    pp.add_argument("--allow-net", action="store_true", help="let it use the internet inside the sandbox")

    pai = sub.add_parser("ai", help="set up AI crash explanations")
    pai.add_argument("action", nargs="?", choices=["status", "setup", "test", "off"], default="status")
    pai.add_argument("--provider", choices=["anthropic", "openai", "ollama"])
    pai.add_argument("--key", help="API key (leave out to type it hidden)")
    pai.add_argument("--model", help="model name (default depends on provider)")
    pai.add_argument("--url", help="API address, e.g. for Groq/OpenRouter/LM Studio or a remote Ollama")

    ps = sub.add_parser("scan", help="find every runnable tool in a folder (runs nothing)")
    ps.add_argument("folder")
    ps.add_argument("--pin-all", action="store_true", help="pin every tool that's ready to run")
    ps.add_argument("--all", action="store_true", help="list everything, not just the first 40")

    sub.add_parser("update", help="check for a newer S2G and show how to get it")

    pu = sub.add_parser("unpin", help="remove a saved app")
    pu.add_argument("name")

    from . import chain_cli
    chain_cli.add_parsers(sub)
    from . import n8n_cli
    n8n_cli.add_parsers(sub)
    return p


def _main() -> None:
    a = build_parser().parse_args()
    if a.cmd == "analyze":
        show(resolve_script(a.script, a.pick, a.fresh))
    elif a.cmd == "fetch":
        sys.exit(cmd_fetch(a))
    elif a.cmd == "apps":
        sys.exit(cmd_apps(a))
    elif a.cmd == "pin":
        sys.exit(cmd_pin(a))
    elif a.cmd == "ai":
        sys.exit(cmd_ai(a))
    elif a.cmd == "scan":
        sys.exit(cmd_scan(a))
    elif a.cmd == "update":
        sys.exit(cmd_update(a))
    elif a.cmd == "unpin":
        sys.exit(cmd_unpin(a))
    elif a.cmd in ("chain", "run-chain"):
        from . import chain_cli
        sys.exit(chain_cli.cmd_chain(a))
    elif a.cmd == "app":
        from . import chain_cli
        sys.exit(chain_cli.cmd_app(a))
    elif a.cmd == "recipe":
        from . import chain_cli
        sys.exit(chain_cli.cmd_recipe(a))
    elif a.cmd == "scope":
        from . import chain_cli
        sys.exit(chain_cli.cmd_scope(a))
    elif a.cmd in ("serve", "n8n"):
        from . import n8n_cli
        sys.exit(n8n_cli.cmd_n8n(a))
    elif a.cmd == "gui":
        from .gui import main as gui_main
        sys.exit(gui_main([a.script] if a.script else []))
    elif a.cmd == "install-launcher":
        from .gui import install_launcher, launch_command, remove_launcher
        if a.remove:
            gone = remove_launcher()
            print("🧹 Removed S2G from your app menu." if gone else "S2G wasn't in your app menu.")
        else:
            f = install_launcher()
            print(f"✅ Added S2G to your app menu ({f}).")
            print(f"   It starts with: {' '.join(launch_command())}")
            print("   You can now right-click any .py file → Open With → S2G.")
    elif a.cmd == "envs":
        for e in list_envs():
            print(e)
    elif a.cmd == "run":
        sys.exit(cmd_run(a))


def _utf8_console() -> None:
    """Windows consoles default to cp1252, which can't print the box and arrow characters S2G uses."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main() -> None:
    """Entry point. Ctrl+C anywhere exits quietly instead of dumping a traceback."""
    _utf8_console()
    from . import tls
    tls.setup()
    try:
        _main()
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
