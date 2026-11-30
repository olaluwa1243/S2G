"""AI crash translator: turns a crash into plain English with a fix, using the AI you pick.

Providers: Anthropic, OpenAI (or anything that speaks its API: Groq, OpenRouter, LM Studio...)
and Ollama on your own machine. No extra packages: plain HTTPS with urllib.

What gets sent: the error output, a few lines of code around the crash, the command with
secret values masked, and your Python/OS version. Never your environment variables, files
or keys. The key itself is stored in ~/.local/share/s2g/ai.json, readable only by you.
"""
from __future__ import annotations

import json
import os
import platform
import re
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from .envbuilder import data_dir

PROVIDERS = {
    # name: (label, default base url, default model, needs key)
    "anthropic": ("Anthropic (Claude)", "https://api.anthropic.com", "claude-haiku-5-5", True),
    "openai": ("OpenAI or compatible", "https://api.openai.com/v1", "gpt-4o-mini", True),
    "ollama": ("Ollama (on this computer)", "http://localhost:11434", "llama3.2", False),
}
KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
TIMEOUT = 60
MAX_PROMPT = 14_000


class AIError(Exception):
    pass


@dataclass
class AIConfig:
    provider: str = ""
    api_key: str = ""
    model: str = ""
    base_url: str = ""

    @property
    def ready(self) -> bool:
        if self.provider not in PROVIDERS:
            return False
        return bool(self.key) or not PROVIDERS[self.provider][3]

    @property
    def key(self) -> str:
        return self.api_key or os.environ.get(KEY_ENV.get(self.provider, ""), "")

    @property
    def model_name(self) -> str:
        return self.model or (PROVIDERS[self.provider][2] if self.provider in PROVIDERS else "")

    @property
    def url(self) -> str:
        return (self.base_url or (PROVIDERS[self.provider][1] if self.provider in PROVIDERS else "")).rstrip("/")

    def describe(self) -> str:
        if not self.provider:
            return "not set up"
        return f"{PROVIDERS[self.provider][0]}, {self.model_name}"


# ------------------------------------------------------------------ settings
def _file() -> Path:
    return data_dir() / "ai.json"


def load() -> AIConfig:
    try:
        d = json.loads(_file().read_text())
        return AIConfig(**{k: str(v) for k, v in d.items() if k in AIConfig.__dataclass_fields__})
    except (OSError, ValueError, TypeError):
        return AIConfig()


def save(cfg: AIConfig) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(asdict(cfg), fh, indent=1)
    os.replace(tmp, f)
    os.chmod(f, 0o600)


def clear() -> None:
    try:
        _file().unlink()
    except OSError:
        pass


def mask_key(k: str) -> str:
    return "" if not k else (k[:6] + "…" + k[-4:] if len(k) > 14 else "•" * len(k))


# ------------------------------------------------------------------ privacy
_TOKENS = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9\-]{10,}|"
    r"AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,})")
_KEYVAL = re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)(\s*[=:]\s*)(\S+)")


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Masks secret values from the form and anything that looks like a token or password."""
    for s in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        text = text.replace(s, "••••")
    text = _TOKENS.sub("••••", text)
    text = _KEYVAL.sub(lambda m: m.group(1) + m.group(2) + "••••", text)
    home = str(Path.home())
    return text.replace(home, "~") if len(home) > 1 else text


# ------------------------------------------------------------------ the prompt
SYSTEM = (
    "You help people who run Python tools but may not be programmers. A tool just crashed. "
    "Explain it in plain, friendly English and say exactly what to do. Rules:\n"
    "- Reply in Markdown with exactly these sections: **What happened**, **Why**, **How to fix it**.\n"
    "- Under 170 words. No preamble.\n"
    "- 'How to fix it' is 1-3 numbered steps. Prefer fixes in what they control: the form values, "
    "input files, missing packages (give the pip name), internet or file access. Only suggest editing "
    "the tool's code when nothing else can work, and then show the smallest change.\n"
    "- If the cause is unclear, say what you'd check first. Never invent details not in the error."
)


def _excerpt(file: Optional[str], line: Optional[int], radius: int = 12) -> str:
    if not file or not line:
        return ""
    p = Path(file)
    if not p.is_file() or "site-packages" in p.parts:
        return ""
    try:
        lines = p.read_text(errors="ignore").splitlines()
    except OSError:
        return ""
    lo, hi = max(1, line - radius), min(len(lines), line + radius)
    out = [f"{'>>' if n == line else '  '} {n:>4} | {lines[n - 1]}" for n in range(lo, hi + 1)]
    return "\n".join(out)


def build_prompt(script: str, command: str, errors: str, output: str = "", crash=None,
                 report=None, secrets: tuple[str, ...] = (), sandboxed: Optional[bool] = None) -> str:
    parts = [f"Tool: {Path(script).name}"]
    if report is not None:
        parts.append(f"Interface: {report.interface}; packages: {', '.join(report.pip_packages) or 'none'}")
    parts.append(f"Python {sys.version.split()[0]} on {platform.system()} {platform.release()}")
    if sandboxed is not None:
        parts.append("Ran inside a sandbox (no access to the user's other files; internet only if allowed)"
                     if sandboxed else "Ran without a sandbox")
    parts.append(f"Command: {command}")
    if crash is not None:
        parts.append(f"Error: {crash.error_type}: {crash.detail}")
        code = _excerpt(crash.file, crash.line)
        if code:
            parts.append(f"Code around the crash ({Path(crash.file).name}, line {crash.line}):\n{code}")
    err = errors.strip()
    if len(err) > 7000:
        err = "…\n" + err[-7000:]
    parts.append("Error output:\n" + (err or "(none)"))
    out = "\n".join(output.strip().splitlines()[-25:])
    if out:
        parts.append("Last things it printed:\n" + out[-2500:])
    text = "\n\n".join(parts)
    return redact(text, secrets)[:MAX_PROMPT]


# ------------------------------------------------------------------ calling the AI
def _post(url: str, body: dict, headers: dict, local: bool) -> dict:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"content-type": "application/json", **headers})
    handlers = [urllib.request.ProxyHandler({})] if local else []
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace"))
            msg = (msg.get("error") or {}).get("message") if isinstance(msg.get("error"), dict) \
                else msg.get("error") or msg
        except Exception:
            msg = ""
        hint = {401: "the API key was rejected", 403: "the key isn't allowed to use this",
                404: "that model or address wasn't found", 429: "rate limit or out of credit"}.get(e.code, "")
        raise AIError(f"The AI service said no ({e.code}{': ' + hint if hint else ''}). {msg or ''}".strip())
    except urllib.error.URLError as e:
        raise AIError(f"Couldn't reach {url.split('/')[2]}: {e.reason}")
    except (TimeoutError, OSError) as e:
        raise AIError(f"The AI didn't answer in time ({e}).")
    except ValueError:
        raise AIError("The AI sent back something that isn't JSON.")


def ask(cfg: AIConfig, prompt: str, system: str = SYSTEM, max_tokens: int = 700) -> str:
    if not cfg.ready:
        raise AIError("AI isn't set up yet. Add a provider and key in settings.")
    p, url, model = cfg.provider, cfg.url, cfg.model_name
    local = any(h in url for h in ("://localhost", "://127.0.0.1", "://[::1]"))
    if p == "anthropic":
        d = _post(f"{url}/v1/messages",
                  {"model": model, "max_tokens": max_tokens, "system": system,
                   "messages": [{"role": "user", "content": prompt}]},
                  {"x-api-key": cfg.key, "anthropic-version": "2023-06-01"}, local)
        text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    elif p == "openai":
        d = _post(f"{url}/chat/completions",
                  {"model": model, "max_tokens": max_tokens,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
                  {"authorization": f"Bearer {cfg.key}"}, local)
        text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    elif p == "ollama":
        d = _post(f"{url}/api/chat",
                  {"model": model, "stream": False,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
                  {}, local)
        text = (d.get("message") or {}).get("content") or ""
    else:
        raise AIError(f"Unknown provider {p!r}")
    text = text.strip()
    if not text:
        raise AIError("The AI answered with nothing. Try again or pick another model.")
    return text


def test(cfg: AIConfig) -> str:
    """A tiny round trip to check the key and model work."""
    return ask(cfg, "Reply with just: OK", system="You are a connection test.", max_tokens=10)


def explain_crash(cfg: AIConfig, **prompt_args) -> str:
    return ask(cfg, build_prompt(**prompt_args))
