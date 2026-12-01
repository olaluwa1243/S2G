# S2G: developer notes


## Install

**AppImage (no Python setup):** grab `S2G-<version>-x86_64.AppImage`, then

```bash
chmod +x S2G-*.AppImage
./S2G-*.AppImage                    # opens the window (double-clicking works too)
./S2G-*.AppImage install-launcher   # add it to your app menu + right-click "Open with" on .py files
```

Build one yourself with `./packaging/build_appimage.sh` (output in `dist/`).
It bundles a portable Python, S2G and PySide6. Environments for the tools you run
are built on a system Python of the same version, or a copy uv downloads once,
never on the AppImage's temporary mount.

**pipx (if you already have Python):**

```bash
pipx install "./s2g[gui]"           # from a checkout
# or straight from GitHub (private repo: use your SSH key)
pipx install "s2gui[gui] @ git+ssh://git@github.com/olaluwa1243/S2G.git"
s2g install-launcher                # app menu entry + icon
```

Remove the menu entry any time with `s2g install-launcher --remove`.

## Develop

```bash
cd s2g
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,gui]"      # gui = PySide6-Essentials, ~84 MB one-time download
python -m pytest
s2g gui                          # open the app
s2g install-launcher             # add S2G to your app menu + right-click "Open with" on .py files
```

## The app

1. **Home:** open a script, drag & drop a `.py` file, paste a GitHub link, or pick from recent scripts
2. **Script screen:** health report on the left (risk, problems, what gets installed),
   auto-generated form on the right (text, numbers, dropdowns, checkboxes, file/folder pickers,
   masked password boxes). Required fields are marked `*` and highlighted if empty.
   Long forms keep the essentials up top and tuck options that already have a default under
   "More options" (it opens by itself if you saved custom values there or one of them has an error).
   Labels keep acronyms readable: `--mdns-timeout` shows as "mDNS timeout".
   High/critical-risk scripts need a "I trust this" tick before Run unlocks. Values are remembered per script.
3. **Run screen:** clean setup progress, live output, an input bar that appears only when the
   script asks something (masked for passwords/PINs), Stop button, and a result banner.
   Crashes show a plain-English explanation first, with the raw error behind "Show technical details".
   If a module is missing, one click installs it and runs again.
   Terminal colors are shown as real colors; hyperlink codes and other terminal control junk are cleaned out.
   "Copy output" and "Save output…" grab only what the script printed (no setup lines), with
   progress-bar redraws collapsed to their final state.

### Try it

```bash
# health report
s2g analyze tests/samples/sketchy.py

# full run: analyze -> isolated env -> run with live output
s2g run tests/samples/clean_argparse.py --set input_folder=~/Pictures --set width=800

# interactive scripts: answer the prompts as they come
s2g run tests/samples/interactive.py

# list cached environments
s2g envs
```

`s2g run` asks for any required value you didn't pass with `--set`. Risky scripts (high/critical)
need you to type `RUN` before they start.

## What each part does

### 1. Analyzer (Phase 1)
Reads the script and produces a health report:
- **Form fields** from argparse, click, typer, `sys.argv`, `input()`/`getpass()`, `ALL_CAPS` settings
- **Dependencies**: pip names (`cv2` → `opencv-python`), `requirements.txt`, system tools (ffmpeg, tesseract)
- **Bugs**: syntax, Python 2, undefined names, Windows-only code, hardcoded paths, `input()` used as a number
- **Security**: file deletion, commands, hidden/encoded code, SSH keys, browser data, wallets, persistence, webhooks, keyloggers, typosquats

### 2. Env builder (Phase 2)
- One isolated venv per dependency set, **cached and reused** (second run starts instantly)
- Uses `uv` (bundled, very fast), falls back to pip
- If a group install fails, retries package by package to find the culprit and explains why
- Checks Python version and missing system tools (with the `apt install` command)
- Looks up installed packages in the **OSV vulnerability database** (skipped quietly if offline)
- Refuses to install typosquatted packages
- Stored in `~/.local/share/s2g/envs/` (override with `S2G_HOME`)

### 3. Runner (Phase 2)
- Turns form values into the right command (positionals, flags, `store_false`, `nargs`, typer `--no-x`)
- Changes `ALL_CAPS` settings in a **temporary copy**, your original file is never touched
- Streams output live, runs from the script's own folder (so relative files and local imports work)
- **Answers `input()` prompts**: pre-filled answers first, then asks live. On Linux it asks the kernel
  whether the script is waiting on input, so even prompts with no text are caught
- **Stop button**: Ctrl+C first, then force-kills the script and anything it spawned
- Optional time limit
- **Crash translator**: turns tracebacks into plain English with a suggestion

## Use it from code (what the GUI will call)

```python
from s2gui.analyzer import analyze
from s2gui.envbuilder import build_env
from s2gui.runner import ScriptRun, build_plan

report = analyze("tool.py")
env = build_env(report, log=print)
plan = build_plan(report, {"width": 800, "input_folder": "pics"})

run = ScriptRun(env.python, plan,
                on_output=lambda text, stream: print(text, end=""),
                on_waiting=lambda prompt: run.send_input("my answer"))
run.start()
result = run.wait()          # result.success, result.crash.explanation
```

## GitHub intake (Phase 4)

Paste any of these on the Home screen (or pass them to `s2g gui|run|analyze|fetch`):

| Link | What S2G gets |
|---|---|
| `owner/repo` or `https://github.com/owner/repo` | the whole repo (default branch) |
| `https://github.com/owner/repo/tree/<branch>/<folder>` | just that folder, at that branch |
| `https://github.com/owner/repo/blob/<branch>/tool.py` or its raw link | that file + its `requirements.txt`/`pyproject.toml`. If it imports other files from the repo, S2G grabs the whole repo instead |
| `https://gist.github.com/<id>` | every file in the gist |
| `https://anywhere/script.py` | that one file |

- **Nothing downloaded is run.** Archives are unpacked with strict checks: no absolute paths, no `..`, no symlinks, nothing marked executable, 150 MB download / 500 MB unpacked / 20k files caps.
- **Picks the script for you:** main block, takes input, named `main`/`cli`/after the repo, run in the README, listed in `pyproject` scripts. Tests, setup files and examples rank low. If it's not obvious, you choose from a list.
- **Knows the project:** imports of the repo's own files aren't pip-installed; the repo's `requirements.txt` and `pyproject` dependencies (PEP 621 or Poetry) are. Package scripts run with `python -m` automatically.
- **Marks internet code:** a banner shows where a script came from, and anything medium risk or higher needs an "I trust this" tick.
- Downloads live in `~/.local/share/s2g/downloads/`. Fetching the same link again replaces the old copy.
- Public code only for now (no private repos).

Also new in 0.4: argparse mutually exclusive switches (`--passive` / `--active`) show as one choice, and mixed groups refuse two values with a clear message instead of an argparse error.

## Sandbox (Phase 5)

Scripts can run inside a [bubblewrap](https://github.com/containers/bubblewrap) sandbox (`sudo apt install bubblewrap`). Inside it a script sees:

- the system (`/usr`, `/etc`...) read-only, and its Python environment read-only
- its own project folder, read + write (for a downloaded repo, the whole repo)
- a fresh empty home folder and `/tmp`, thrown away after the run
- nothing else from your home folder: no documents, `~/.ssh`, browser data or other projects
- no internet, Bluetooth/D-Bus or screen unless you allow them
- no tokens, passwords or API keys from your environment variables

**Defaults:** code downloaded from GitHub is sandboxed; your own scripts are opt-in (tick "Keep this script in a sandbox"). S2G suggests internet / Bluetooth / windows from the analysis (`import requests` → internet), and files picked in the form are allowed automatically for that run.

**When it blocks something** the run ends with "🛡️ Blocked by the sandbox", what was blocked, and a button like "Allow reading ~/Data and run again". Allowances are remembered per script.

**No bubblewrap?** Everything still works, with a visible "⚠️ Not sandboxed" line.

CLI: `s2g run tool.py --sandbox --allow-net --allow-read ~/Data --allow-write ~/out` (or `--no-sandbox`).

Limits: raw sockets / ARP scans and anything needing root won't work sandboxed; turn the sandbox off for those if you trust the script.

## Look & feel

- **🌙 Dark mode**: the footer on Home switches between *system* (follows your desktop), *light* and *dark*. Your pick is remembered.
- **First launch** shows a short welcome: how S2G works in 4 steps, a theme picker and an "Add S2G to my app menu" box. It only shows once.
- **ℹ️ About** (Home footer) has the version, links and a **Copy system info** button for bug reports.

## Feedback

**💬 Feedback** (Home footer, or About) lets anyone report a bug, suggest an idea or say thanks. It goes to oolayade@yahoo.com:

- **➤ Send** delivers it straight to the inbox through Formspree, with no email app needed (shows up once `FORM_ID` is set in `s2gui/feedback.py`).
- **✉ Email it** opens the user's email app with everything filled in.
- **🐙 Post on GitHub** opens a pre-filled issue (GitHub emails the owner about new issues too).
- **📋 Copy** for anything else.

System info (S2G/Python/desktop versions, no personal data) is attached only if the box stays ticked.

## Updates

- S2G checks GitHub for a new release **once a day** in the background. When there is one, a green **✨ S2G x.y is out** pill shows on Home.
- **ℹ️ About → 🔄 Check for updates** checks right away and shows what's new.
  - **AppImage**: one click downloads the new AppImage and swaps it in place (your apps and settings stay). Then restart.
  - **pipx**: `pipx upgrade s2gui` · **source checkout**: `git pull` (the window gives you the exact command with a Copy button).
- From the terminal: `s2g update`.
- Don't want it? Untick **Check automatically once a day** in the update window. The check only talks to GitHub and sends nothing about you.

## Help & manual

**📖 Help & manual** on the script screen opens a window you can keep next to the form:

- **--help**: what the tool itself prints for `--help` (argparse, optparse, click, typer). It runs in the same sandbox as a normal run, and needs no required fields filled in.
- **📕 Manual**: the tool's real man page if it ships one (`man/tool.1`, `docs/tool.8`...) or one is installed under its name. S2G only shows it if the page actually documents this tool's options, so a script called `test.py` won't get the manual for `/usr/bin/test`. No man page? S2G writes one from the code: synopsis, every option by section, types, defaults and what's required.
- **Find** (Ctrl+F): Enter for next, Shift+Enter for previous.

## Interactive tools (built-in terminal)

Some tools need a real terminal: full-screen menus (curses, Textual, urwid), prompts
with completion (prompt_toolkit), arrow-key pickers (questionary, InquirerPy),
their own shells (`cmd.Cmd`, `code.interact`). S2G spots these and ticks
**Built-in terminal** on the script screen: the script then runs in a real
pseudo-terminal inside S2G (drawn with [pyte](https://github.com/selectel/pyte)).

- Click the terminal and type: arrow keys, Tab, Ctrl+C, history, menus all work
- Ctrl+Shift+C copies, Ctrl+Shift+V pastes, mouse wheel / Shift+PgUp scroll back
- Same environment, sandbox, Stop button and crash explanations as a normal run
- Tick the box yourself for any tool; untick it to get the plain output view back

**⧉ Open in my terminal app** runs the same command (same sandbox) in a separate
window of your own terminal (`$TERMINAL`, else qterminal, gnome-terminal, konsole...).

## Saved apps

Set up a tool once, then run it like an app. On any script page click **📌 Pin as app**,
give it a name and an icon, and it lands under **Your apps** on Home with your form values
and sandbox settings saved (secret fields are never saved).

- Click a tile to open it with everything filled in.
- Right-click → **Run now with saved settings** to skip the form entirely.
- Each tile shows how the last run went (✅ ⚠️ 🛡️ 💥) and its headline.
- Changes you make before running are saved back to the app.

From the terminal:

```bash
s2g pin dnsrecon.py --name dnsrecon --set domain=example.com   # pin without opening the window
s2g apps                      # list your apps
s2g run @dnsrecon             # run one with its saved settings
s2g run @dnsrecon --set domain=example.com   # override a value for this run
s2g unpin dnsrecon            # remove it
```

From the terminal, relative paths like `--set json=out.json` save to the folder you ran `s2g`
from. GitHub links downloaded in the last 7 days are reused; add `--fresh` to download again.


## Folder scan

Got a folder full of tools? Point S2G at it and it lists every runnable one. It only reads the
code, nothing runs.

- In the window: **📁 Scan a folder for tools…** on Home, or drop a folder onto the window.
  Tick the ones you want and hit **📌 Pin selected**, or double-click one to open it.
- In the terminal:

```bash
s2g scan ~/tools              # list them: risk, interface, inputs, and why any can't run
s2g scan ~/tools --pin-all    # pin every one that's ready to run
```

A cloned repo (anything with `pyproject.toml`, `requirements.txt`, `.git`...) counts as one tool,
its best entry script. Loose scripts count when they have a main block or take input.
Virtual environments, hidden folders, tests and examples are skipped.

## AI crash explanations

S2G already explains common crashes itself. For the rest, it can ask an AI to explain what went
wrong in plain English and how to fix it. You bring the AI:

- **Anthropic** (Claude), **OpenAI**, or any OpenAI-style service (Groq, OpenRouter, LM Studio...)
- **Ollama** on your own computer: free, and nothing leaves your machine

Set it up once with the **🤖** link at the bottom of Home, or in the terminal:

```bash
s2g ai setup                  # pick a provider, paste the key (hidden while you type)
s2g ai                        # what's set up
s2g ai test                   # check the key works
s2g run tool.py --explain     # if it crashes, explain it straight away
s2g ai off                    # forget the key
```

Nothing is sent until you ask (the **🤖 Explain with AI** button, or answering yes in the terminal).
What's sent: the error output, the lines of code around the crash, the command and your Python
version. Password fields, API keys and tokens are masked first. The key is stored in
`~/.local/share/s2g/ai.json`, readable only by you, or read from `ANTHROPIC_API_KEY` /
`OPENAI_API_KEY` if you'd rather not save it.

## Wrapper scripts

Many tools ship an entry file that only starts the real code (`from tool import __main__; __main__.main()`), with the options in another file (`tool/cli.py`). S2G follows the project's own imports to find those options, so the form shows them while S2G still runs the entry file. The entry picker also prefers the project's real command (from `[project.scripts]` and the README) over developer helpers like `tools/generate_manpage.py`, and every script can import the project's own packages, even from a subfolder.

## Results, not just output (Phase 6a)

The console shows what a script *prints*. What you usually want is what it *produced*. After every run S2G compares the project folder (and any folders the script may write to) before and after, then shows:

- **📄 Files made or changed**, newest first, logs last, each with a line count and size. Open or Show in folder.
- **A preview** of the selected file: text, CSV, pretty-printed JSON, with links clickable.
- **📊 The headline**: the script's own summary line ("Total URLs found: 12", "Search completed with 10 results") in the result banner.
- The log folds behind **Show log** when there are files to look at.

Works for stopped runs too, so partial results aren't lost. The CLI prints the same headline and file list.

## Layout

```
s2gui/
  __main__.py      s2g CLI (gui / analyze / run / fetch / envs), all accept GitHub links
  analyzer/        Phase 1: inputs, deps, bugs, security
  envbuilder/      Phase 2: cached venvs, installs, tool + vulnerability checks
  runner/          Phase 2: command building, live process, output filter, crash translator
  gui/             Phase 3: window, form builder, run screen, background workers, saved state
  intake/          Phase 4: link parsing, safe download + unpack, picking the script
  sandbox/         Phase 5: bubblewrap command, permissions, suggestions, 'what got blocked'
tests/             156 tests (GUI ones drive the real window headlessly; intake ones use a fake
                   GitHub on localhost, so the suite never touches the internet)
```

## Known limits (for now)

- The sandbox is Linux-only (bubblewrap). Without it scripts run with your normal permissions and the risk gate is the protection.
- Package scripts (inside a folder with `__init__.py` that use relative imports or import their own package, like Sherlock) run as `python -m pkg.module` from the project root. Everything else runs as a plain file from its own folder.
- Repos that need `pip install .` itself (compiled extensions, entry points only) aren't handled yet.
- Crash translator covers the common errors. AI explanations come in Phase 6.

## Roadmap

1. ~~Phase 1: Analyzer~~ ✅
2. ~~Phase 2: Env builder + Runner~~ ✅
3. ~~Phase 3: Basic PySide6 GUI → v0~~ ✅
4. ~~Phase 4: GitHub intake~~ ✅
5. ~~Phase 5: Sandbox (bubblewrap + permissions)~~ ✅
6. Phase 6: ~~Results view~~ ✅, ~~saved apps~~ ✅, ~~folder scan~~ ✅, ~~AI crash translator~~ ✅
