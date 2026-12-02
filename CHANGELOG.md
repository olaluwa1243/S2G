# Changelog

What's new in each version. The section for a version becomes its GitHub Release notes,
and that's what S2G shows people in **🔄 Check for updates**, so write it for users.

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
