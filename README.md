<div align="center">

<img src="s2gui/assets/s2g.svg" width="96" alt="S2G icon">

# S2G: Script to GUI

**Run any command line tool without the terminal.**

Open a script, a program or paste a GitHub link. S2G reads it, turns its options into a form,<br>
installs what it needs and runs it in a sandbox. No command line, no setup.

[**⬇ Download for Windows**](https://github.com/olaluwa1243/S2G/releases/latest/download/S2G-windows-x64-setup.exe) · [**⬇ Download for Linux**](https://github.com/olaluwa1243/S2G/releases/latest/download/S2G-x86_64.AppImage) · [Install help](#install) · [What's new](CHANGELOG.md) · [Send feedback](mailto:oolayade@yahoo.com)

<img src="docs/images/s2g-demo.gif" width="820" alt="S2G opening a duplicate-file finder, filling in the folder and running it">

</div>

## Why

Tons of great tools are Python scripts (and Go, Rust, Node, Java or PHP programs): security tools like sqlmap, downloaders, converters, scrapers, little scripts a friend wrote. Using them usually means reading `--help`, setting up a virtual environment, installing packages and getting every flag right.

S2G does all of that for you and gives the tool a proper window.

## What it does

| | |
|---|---|
| 🧰 **Not only Python** (1.4) | Go, Rust, Node.js, Java and PHP command line tools get the same form, built from the tool's own `--help`. Paste a link to a project like [ffuf](https://github.com/ffuf/ffuf) and S2G downloads its ready-made release for your computer, no Go needed. |
| 🧰 **Tool shelf** (1.6) | A hand-picked list of well-known open source tools. One click downloads one, checks it and builds its form. |
| 💾 **Save results your way** (1.6) | Save output as text, Markdown, a web page, JSON or CSV, or let S2G auto-save every run to a folder. |
| 🪟 **Windows friendly** (1.7) | Missing programs show a Windows install command, with an **Install it for me** button. S2G also checks scripts for things that only work on the other system. |
| 🛠️ **Workshop** (1.5) | Write your own script and watch its form appear as you type. Start from a template, follow the live hints, press **Try it**. |
| 📝 **A form for every tool** | Reads argparse, optparse, click, typer, `sys.argv` and `input()` questions. Files get file pickers, choices get dropdowns, and big tools like sqlmap get collapsible sections and a search box. |
| 📦 **Installs what it needs** | Each tool gets its own isolated environment, built automatically with [uv](https://github.com/astral-sh/uv). Your system Python stays clean. |
| 🛡️ **Sandboxed** | Tools run inside [bubblewrap](https://github.com/containers/bubblewrap): they only see their own folder and the files you pick, with no internet unless you allow it. |
| 🔍 **Checked before it runs** | A health report flags bugs, missing packages and risky code (deleting files, sending data out, running shell commands) before anything starts. |
| ⬇️ **Straight from GitHub** | Paste a repo, a file or a gist link. S2G downloads it, finds the tool and checks it. |
| ⌨️ **Interactive tools work** | Menus, arrow keys, Tab completion and password prompts run in a built-in terminal, or open in your own terminal app. |
| 📖 **Help & manual** | Any tool's `--help` and man page, or a manual S2G writes from the code, with search. |
| 📌 **Pin it as an app** | Tools you use a lot become tiles on Home, with your settings saved. |
| 🤖 **Crashes explained** | Plain-English crash explanations, plus optional AI help (Anthropic, OpenAI or a local Ollama). |
| 🌙 **Dark mode, auto-updates, feedback** | Follows your system theme, tells you when a new version is out, and has a feedback button built in. |

<p align="center">
  <img src="docs/images/dark-script.png" width="49%" alt="A tool's health report and generated form">
  <img src="docs/images/light-run.png" width="49%" alt="A finished run with results">
</p>

## Install

### AppImage (recommended, no setup)

1. Download `S2G-<version>-x86_64.AppImage` from the [latest release](https://github.com/olaluwa1243/S2G/releases/latest).
2. Make it runnable and open it:

```bash
chmod +x S2G-*.AppImage
./S2G-*.AppImage
```

The first time it opens, tick **Add S2G to my app menu** and it'll be in your launcher from then on. Updates install from inside the app: press **🔄 Update** at the bottom of the home screen.

> 💡 For the sandbox, install bubblewrap once: `sudo apt install bubblewrap` (Debian, Ubuntu, Kali), `sudo dnf install bubblewrap` (Fedora) or `sudo pacman -S bubblewrap` (Arch).

### Windows (beta)

1. Download `S2G-<version>-windows-x64-setup.exe` from the [latest release](https://github.com/olaluwa1243/S2G/releases/latest) and run it. No admin needed. Prefer no installer? Unzip `S2G-<version>-windows-x64.zip` and double-click `Start S2G.vbs`.
2. Windows may show a blue **"Windows protected your PC"** screen, because the installer isn't code-signed yet. Click **More info**, then **Run anyway**.
3. Open **S2G** from the Start Menu. Later updates install from inside the app (**🔄 Update**, bottom of the home screen).

> ⚠️ **Windows is a beta.** There is **no sandbox on Windows yet** (bubblewrap is Linux only), so scripts run with your full access: only run tools you trust. The built-in terminal and man pages are Linux only too; interactive tools open in a normal Command Prompt window instead. Something broke? Press **💬 Feedback** in the app.

### pipx (if you already have Python 3.10+)

```bash
pipx install "s2gui[gui] @ git+https://github.com/olaluwa1243/S2G.git"
s2g install-launcher    # adds S2G to your app menu
```

## Use it

1. **Open a tool:** pick a `.py` file (or a program, `.js`, `.jar` or `.php`), drop a file or folder on the window, or paste a GitHub link.
2. **Read the report** on the left: what it needs, what it does, anything risky.
3. **Fill in the form** and press **▶ Run**.
4. **Pin it** if you'll use it again.

Prefer the terminal? Everything works there too:

```bash
s2g run tool.py           # analyze, set up and run
s2g analyze tool.py       # just the health report
s2g run https://github.com/ffuf/ffuf   # a Go tool: S2G fetches its release
s2g scan ~/tools          # find every Python tool in a folder
s2g update                # check for a new version
s2g run-chain recon --set target=example.com   # saved apps in a row (see docs/chains.md)
s2g recipe add recon-chain                        # a ready-made chain fitted to your tools (see docs/recipes.md)
s2g n8n setup                                     # free n8n that can run your chains (see docs/n8n.md)
```

<p align="center">
  <img src="docs/images/dark-manual.png" width="49%" alt="The generated manual for a tool">
  <img src="docs/images/updates.png" width="40%" alt="The update window">
</p>

## Feedback

Found a bug, have an idea, or did S2G help you out? Hit **💬 Feedback** in the app, [open an issue](https://github.com/olaluwa1243/S2G/issues), or email **oolayade@yahoo.com**.

## For developers

```bash
git clone https://github.com/olaluwa1243/S2G.git && cd S2G
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,gui]"
python -m pytest
s2g gui
```

How it all works (analyzer, environments, sandbox, runner, packaging): [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

**Releasing:** update `CHANGELOG.md`, bump `version` in `pyproject.toml` and `s2gui/__init__.py`, then push a tag:

```bash
git tag v1.4.2 && git push origin v1.4.2   # use your new version
```

GitHub Actions runs the tests, builds the AppImage and publishes the release. Every S2G out there shows the update within a day.

---

<p align="center">Made by <b>Olayade Omobolarinwa</b> · <a href="LICENSE">MIT License</a></p>
