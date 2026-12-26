# Changelog

What's new in each version. The section for a version becomes its GitHub Release notes,
and that's what S2G shows people in **🔄 Check for updates**, so write it for users.

## 1.14.2

- 🎯 **Results never go into a setting.** A real run put the hosts file into nmap's `--ports` option, which can only fail. S2G now knows that a field named like a port, exclude, script, profile, speed, proxy, password or token setting is not the place for a list from an earlier step. Recipes won't offer those fields, a recipe handed one explains why, and a chain you already saved with that mistake is stopped before it runs, with a plain message.

## 1.14.1

- 🧯 **Recipes no longer offer tick boxes as a step's input.** A tick box like dnsrecon's `--shodan` or `-a` can't receive a domain or a file, but the Recipes window used to list it, and a chain built on it could never work. Now only text and file fields are offered, a recipe that is handed a tick box says so, and a tool with no fitting field shows "no obvious input, so this may be the wrong tool" instead of inviting a guess. This was the cause of the "would not reach the command" errors on chains built from Recipes.

## 1.14.0

- ⚠️ **"Done" no longer lies.** If a step finishes without an error but found nothing (nmap says `0 hosts up`, a converter passed on 0 hosts, an output file is empty), S2G marks the step with a warning, says so in the final line and the report, and puts a warning on the chain's Home card. The exit code stays 0, so your automations don't break.
- 🔁 **Run history and compare.** Every run now remembers how it went. `s2g chain history NAME` lists past runs, and `s2g chain diff NAME` shows what changed since last time: new hosts and subdomains, things that went away, per file. After each run S2G tells you in one line whether the results moved. The chain window has a new **Changes** tab that does the same, and lets you pick which earlier run to compare against.
- 🧭 **Scope guard (optional).** `s2g scope add example.com 10.0.0.0/24` lists the targets you are allowed to test. Once the list has something in it, a chain refuses to start against a target outside it, and says how to add it if you meant it. A domain covers its subdomains. Leave the list empty and nothing changes. `s2g scope list | check | rm | clear`.
- Two runs started in the same second (a trigger, a script) now each get their own folder.

## 1.13.0

- 🎛️ **A sharper, calmer look.** S2G's own buttons, sidebar, cards and status marks now use one set of clean line icons (Lucide, ISC licence, bundled, works offline) that change colour with the theme, instead of emoji. The emoji you picked for your own apps and chains stay exactly as you chose them.
- 🟢 **Run window reads like a console.** Step marks are real status icons (done, running, failed, skipped), the running step glows and breathes, settings and paths use a monospace font, and the progress bar glides instead of jumping.
- ✨ **Small touches.** The active sidebar item gets an accent bar, cards light up on hover, and icons re-tint the moment you switch theme.
- 💡 Your saved theme is kept. If S2G still looks light, press **Theme** at the bottom until it says dark.

## 1.12.3

- 👀 **Step cards show what each step will be given.** Before you press Run, every card in the chain window now lists its settings, like `domain = {target}, json = {work}/subdomains.json`, so a wrong field is visible at a glance.

## 1.12.2

- 🗄️ **Converters can read SQLite databases.** dnsrecon's `--db` output is a database, and reading it as raw bytes glued neighbouring values into fake hostnames (`klassroom.cvtxtv`). Converters now read it cell by cell. Any other binary file is refused with a clear message instead of producing nonsense.
- 🎯 **Recipes pick a sensible output field.** They now prefer a JSON or plain output over a database field, so the next step gets something it can read.
- 🛑 **A value that never reaches the command blocks the chain.** If a step sets a field from your parameter (like `domain={target}`) but that value doesn't appear in the command S2G would run, the check stops and says which field, instead of quietly scanning something else.

## 1.12.1

- 🧹 **One click out of the "huge range" block.** When a check refuses a chain because a saved app carries something like `target=10.0.0.0/0`, the run window now shows a button to clear that saved value and check again. On the command line: `s2g app show NAME` and `s2g app unset NAME field`.

## 1.12.0

- 📖 **Recipes.** Ready-made chains that fit onto *your* tools. Click **📖 Recipes** in the sidebar, pick one (subdomains to port scan, crawl and check links, harvest emails and look them up...), and S2G matches each step to one of your saved apps and finds the right input and output fields. If it can't tell which field to use, it asks instead of guessing. On the command line: `s2g recipe list | show | add`. You can write your own recipe files too, see `docs/recipes.md`.
- 🖥️ **A new chain run window.** Every step is a live card: waiting, running with a ticking timer, done with the file it made, failed with the reason, or skipped. A progress bar sits above them, and below there are three tabs: **Results** (a table of every file, double-click to open), **Report** (the run report, right inside S2G) and **Log**.
- 🧱 **Quieter internals.** The window now gets progress from the chain runner through a small event stream that is only switched on by the window, so people and scripts see exactly the same output as before.

## 1.11.0

- 🎨 **A real design, finally.** S2G now has its own look: a dark pro console theme (the new default), a matching light theme, and one consistent set of colours, spacing and rounded corners across every window. Dark, Follow system and Light are still one click away at the bottom of the sidebar. If you picked a theme before, S2G keeps it.
- 🧭 **Sidebar navigation.** Home, Open a tool, New chain, Automation, Workshop, Tool shelf and Scan a folder are always one click away on the left, with keyboard shortcuts: Ctrl+H, Ctrl+O, Ctrl+N. AI setup, Update, Theme, Feedback and About moved to the bottom of the sidebar, and the version footer can no longer get cut off on small windows.
- 🗂️ **Cards instead of text stacks.** Your apps and chains are now proper cards: big icon, bold name, last run and result on quiet lines underneath.
- 🔤 **One font everywhere.** S2G bundles the Inter font (SIL Open Font License), so it looks the same on Kali, Ubuntu, Windows and macOS.
- ♿ **Readable by design.** Every text and background colour pair is tested against WCAG AA contrast, in both themes.
- 🛡️ **Chains no longer inherit a huge scan range.** If a chain step doesn't set a field, it uses what the app was pinned with. Now, if that inherited value is a huge network range (like `10.0.0.0/0`), the chain refuses to run and tells you to set it in the step. A huge range typed straight into the chain only gets a warning. Dry runs also list which values each step inherits from its saved app.

## 1.10.0

- 🔀 **Converters: one tool's output becomes the next tool's input.** New chain steps like `convert:hosts` read a file (a dnsrecon JSON, an nmap XML...) and pull out just the hostnames, IPs, URLs, emails, open ports, a JSON path, a CSV column or a pattern, one per line, ready for the next tool. No code is run. If a converter finds nothing, the chain stops there instead of scanning an empty list.
- ✨ **The AI builder knows the converters**, so "find subdomains, then scan them" now drafts the converter step between the two tools.
- 📄 **A report after every chain run.** `report.html` and `report.md` land in the run folder with the result, timings, parameters and a preview of each file. A new **📄 Report** button in the run window opens it.

## 1.9.0

- ⚡ **n8n automation, set up for you.** Home now has **⚡ Automate with n8n** (and **⚡ n8n** in the footer). Press **Set up n8n for me** and S2G installs free, self-hosted n8n on your computer (Docker on Linux if you have it, otherwise Node.js), only reachable from this computer, then opens it.
- 🔌 **Let n8n run your chains.** A new local trigger (off until you turn it on) lets n8n start your saved chains through a normal HTTP Request node. It listens on this computer only, needs a secret token, only runs saved chains with their declared parameters, and never makes a risky tool trusted for you.
- 📋 **Ready workflow.** Pick a chain, press **Copy workflow**, paste it on n8n's canvas. Add a Schedule Trigger in front and it runs on its own.
- 🖥️ Terminal too: `s2g n8n setup`, `s2g serve`, `s2g n8n template NAME`. See docs/n8n.md.

## 1.8.1

- 🔗 **Chains now live on the Home screen.** A new **Your chains** row sits under Your apps. Click a chain to fill in its parameters, press **Run**, and watch the output live. Stop it any time, then open the results folder in one click. No terminal needed.
- ✨ **Describe a chain in plain English.** Press **＋ New chain**, say what you want ("look up a domain's DNS, then scan the host"), and your AI drafts it from your saved apps. It only sees app names and field names, never the values you saved. S2G checks the draft (and asks the AI to fix mistakes once) and nothing is saved or run until you press Save. No AI set up? Write or edit the chain as plain JSON in the same window.
- 🧪 **Check first** in the run window runs nothing and shows every command a chain would run.
- ⚠️ **Dry runs warn about output paths outside the run folder**, for example an app pinned with `output_file=scan.txt`, and suggest `{work}/scan.txt`.
- ⏹️ **Ctrl+C on a chain now says "Stopped by you"** instead of showing a crash code.

## 1.8.0

- 🔗 **Chains: run saved apps one after another.** Pin your tools as apps, then link them: the first tool saves a file, the next one picks it up. Make one in the terminal:
  `s2g chain new recon --param target --step subs domain={target} out={work}/subs.txt --step ports hosts-file={prev}`
  and run it with `s2g run-chain recon --set target=example.com`.
- 🧪 **`--dry-run` shows every command first.** S2G checks the whole chain before it runs anything (apps exist, field names are real, nothing required is blank, risky tools are allowed) and lists each problem at once. Nothing starts until the chain is clean.
- 📂 **Results land in one folder per run**, with a `chain.log` of everything that was printed. S2G keeps the newest 30 runs of each chain, or use `--out FOLDER` to choose your own.
- 🛟 A failed step stops the chain and skips the rest (add `keep_going` to a step to carry on). Each step uses its app's own sandbox settings.
- 📤 **Chains are plain JSON**: `s2g chain export recon` and `s2g chain import recon.json` to share or back them up.
- This is the first part of a bigger automation feature. The chain window and "describe it in plain English" come next.

## 1.7.4

- 🔐 **Fixed "certificate verify failed" on some Windows PCs.** Pasting a GitHub link could end with `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` even though github.com opened fine in the browser (a missing root certificate, or an antivirus or company proxy re-signing web traffic). S2G now trusts the same certificates your computer and browser trust, for downloads, update checks, the Tool shelf and installing a tool's packages.

## 1.7.3

- 🌿 **Tools with subcommands now get a proper form.** A CLI like `r2s scan <target>` or `tool export <file>` shows a **Command** dropdown, and only the options of the command you pick appear below it. Before, every command's options were piled into one list and shared names (like `target`) were duplicated. Options are passed in the order argparse expects: the tool's own options, then the command, then the command's options. Nested commands work too.
- 📦 **No more fake packages named `__version__`.** `from . import __version__` (and other imports from the same package) are no longer mistaken for pip packages.

## 1.7.2

- 🪟 **Fixed the Windows one-click update.** After downloading, a black terminal window popped up and sat there. The update helper now runs hidden, matches S2G's process exactly, and stops waiting after about a minute so the install always goes ahead.

## 1.7.1

Fixes from the first real Windows test.

- 📦 **Finds packages a script needs through its own project files.** If a script imports another file from the same project, S2G now reads that file's imports too, and it reads `install_requires` from `setup.py` and `setup.cfg`. This fixes tools like holehe that crashed with "needs tqdm".
- 🧼 Questions a script asks no longer show raw colour codes in the "Script is asking" bar.
- 🪟 On Windows, `cls` no longer says "Harmless on Linux". `clear` now gets a short Windows note.
- ✍️ The sandbox message no longer repeats itself, the generated manual no longer calls typed-in questions "required", and repeated Workshop hints show once with a count.
- 🏷️ The tagline now says "Run any command line tool without the terminal."

## 1.7.0

- 🪟 **Windows now tells you what a tool needs, in Windows words.** Missing programs like ffmpeg, git, Node.js, Java or nmap show a `winget install` command instead of a Linux `apt` one.
- ⬇ **"Install it for me" button** (Windows with winget): S2G installs the missing program, refreshes its search path, and you press Run again. No restart needed.
- 🧪 **Platform-aware checks.** On Windows, scripts that use Windows-only modules (winsound, msvcrt, win32api) are no longer wrongly blocked, and Linux-only ones (fcntl, termios, pwd, os.fork) are flagged with a clear message before they crash.
- 🧰 Tools that need a C compiler point to the Microsoft C++ Build Tools on Windows.

## 1.6.2

- 📚 **Script collections now work.** Paste a repo that is a big shelf of separate scripts (like a "Python-Scripts" repo) and S2G lists every tool in it, with a ready/not-ready badge, instead of squashing it into one. Pin the ones you want straight from the list.
- 🔎 Real single-program projects (with a `pyproject.toml` or a package) are still treated as one tool.

## 1.6.1

- 🎮 Clearer crash messages when a tool needs an NVIDIA graphics card (or any missing system library) that your computer doesn't have, instead of a wall of technical text.

## 1.6.0

- 🧰 **Tool shelf**: a hand-picked list of well-known open source tools (sqlmap, ffuf, nuclei, yt-dlp and more). Press **➕ Add** and S2G downloads it, checks it and builds its form. Every tool has a **source** link so you can see where it comes from first.
- 💾 **Save results as the file type you want**: plain text, Markdown, web page, JSON or spreadsheet (CSV). S2G remembers your last type and folder.
- 🔁 **Auto-save**: tick the box on the results screen and every run is saved for you in a folder you pick.
- ↻ The shelf can fetch a newer list any time, so new tools show up without a new version.

## 1.5.0

- 🛠️ **Workshop**: write your own Python script and watch its form appear as you type. Start from a template (argparse, click, typer or plain questions), fix what the hints point out, then press **▶ Try it** to run it like any other tool.
- 💡 Live hints tell you what to fix: bugs with line numbers, options with no description, an empty form, and what each piece of code turns into (the "What makes what" cheat sheet).
- ✏️ New **Edit in Workshop** button on any Python script, so you can tweak it and see the form change.
- 🧪 Your Workshop scripts are saved in your S2G folder and never overwritten.

## 1.4.3

- 🔗 Download links on the project page now always point at the newest version, one click, no hunting through files.
- 🪟 This is the first version you can reach with the Windows one-click update (from 1.4.2).

## 1.4.2

- 🔄 **An Update button on the home screen**, bottom row. It turns green and says "Update to X" when a new version is out.
- ⬇️ **One-click updates** for pipx and pip installs: S2G updates itself, then you press Restart.
- 🪟 **Windows one-click update** (new, tested on CI only so far): S2G downloads the installer, closes, updates and opens again. If anything goes wrong it opens the download page instead.
- 🗣️ A program that exits with an error (often just a usage message) now says "The program exited with an error" instead of "Crashed". Python scripts still say crashed.

## 1.4.1

- 🏷️ Programs with only short options (like ffuf's `-u`, `-w`, `-mc`) now get readable labels such as "Target URL (-u)", instead of "U" and "W".
- 📏 The download summary now counts the release file too, not just the source code.

## 1.4.0

- 🧰 **Tools that aren't Python.** Go, Rust, Node.js, Java and PHP command line tools now get the same form as Python scripts. S2G reads the tool's own `--help`, so it works for most tools without special support.
- ⬇️ **Paste a link to a Go or Rust project** (like ffuf) and S2G downloads the ready-made release for your computer. Nothing is built and nothing runs while downloading.
- 🛡️ Downloaded programs run in the sandbox like everything else. Because S2G can't read a compiled program's code, they show a 🟡 medium risk badge. Reading a tool's `--help` also happens inside the sandbox, with no internet.
- 📝 Every program form ends with **Other options**, for anything the form missed, typed exactly like in a terminal. Tools with commands (like `uv`) get a **Command** dropdown.
- 🔎 Node.js, Java and PHP need to be installed (S2G tells you how if they aren't). Node and PHP projects with missing packages get a warning with the install command. S2G doesn't run `npm install` or `composer install` for you yet.
- ℹ️ Not yet: building from source (a Go project with no release), web apps, and folder scan for non-Python tools.

## 1.3.2

- 🧭 Paste a link to a project that isn't Python (like ffuf) and S2G now says what it is, for example "That looks like a Go project", instead of a confusing "no Python scripts" error.
- 🔢 New `s2g --version` shows which version you're running.

## 1.3.1

- 🪟 Fixed a Windows crash: the health report's box characters couldn't print in a Windows console. S2G now always prints UTF-8. This is the first version with the Windows installer and zip attached.

## 1.3.0

- 🪟 **Windows (beta)**: S2G now runs on Windows 10 and 11. Installer or portable zip, Start Menu entry, Stop button, "Open in my terminal app" (Command Prompt) and update checks all work.
- ⚠️ Windows has **no sandbox yet** and no built-in terminal tab. S2G says so in the footer and before you run a tool.

## 1.2.0

- 💬 **Feedback**: report a bug, suggest an idea or say thanks, right from S2G (Home footer or About).
- 🔄 **Check for updates**: S2G checks once a day and shows a green "new version" pill on Home. AppImage users update in one click.
- 🌙 **Dark mode**: follow your system, or pick light or dark.
- 👋 **Welcome screen** and **About** page for new users.
- 📖 **Help & manual**: any tool's `--help` and its man page (or one S2G writes from the code), with search.
- ⌨️ **Built-in terminal** for interactive tools (menus, arrow keys, Tab completion), or open them in your own terminal app.
- 🗂️ Big tools like sqlmap get collapsible sections and an option search.
- 📦 Install as an AppImage or with pipx, with a menu entry and icon.
