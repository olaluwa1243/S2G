"""Feedback: bug reports, ideas and praise, sent to the maker of S2G.

Routes, best first:
  send()       : straight to the maker's inbox through a form service (Formspree), no email app needed.
                 Only works once FORM_ID is filled in (or S2G_FEEDBACK_URL is set).
  mailto_url() : opens the user's own email app, everything pre-filled.
  issue_url()  : a pre-filled GitHub issue (GitHub emails the maker about it too).
Nothing is sent unless the user presses a button, and only what's shown in the window.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import __version__

EMAIL = "oolayade@yahoo.com"
REPO = "olaluwa1243/S2G"
FORM_ID = "xzerlqln"   # Formspree form id, e.g. "xyzabcd" from https://formspree.io/f/xyzabcd
KINDS = {"bug": "🐞 Something's broken", "idea": "💡 An idea", "praise": "💚 Just saying thanks", "other": "💬 Something else"}
MAX_URL = 6000  # mail apps and browsers choke on very long links


class FeedbackError(Exception):
    pass


@dataclass
class Feedback:
    kind: str
    message: str
    reply_to: str = ""
    system_info: str = ""

    @property
    def subject(self) -> str:
        first = " ".join(self.message.strip().split())[:60]
        label = {"bug": "Bug", "idea": "Idea", "praise": "Thanks", "other": "Feedback"}.get(self.kind, "Feedback")
        return f"[S2G {__version__}] {label}: {first}" if first else f"[S2G {__version__}] {label}"

    def body(self) -> str:
        parts = [self.message.strip()]
        if self.reply_to:
            parts.append(f"Reply to: {self.reply_to}")
        if self.system_info:
            parts.append("---\n" + self.system_info)
        return "\n\n".join(parts)

    def validate(self) -> None:
        if len(self.message.strip()) < 3:
            raise FeedbackError("Write a few words first.")
        if self.reply_to and ("@" not in self.reply_to or " " in self.reply_to.strip()):
            raise FeedbackError("That email address doesn't look right (or leave it empty).")


def endpoint() -> str:
    url = os.environ.get("S2G_FEEDBACK_URL", "").strip()
    if url:
        return url
    return f"https://formspree.io/f/{FORM_ID}" if FORM_ID else ""


def can_send_directly() -> bool:
    return bool(endpoint())


def send(fb: Feedback, opener=urllib.request.urlopen) -> None:
    """Straight to the maker's inbox. Raises FeedbackError with a human message."""
    fb.validate()
    url = endpoint()
    if not url:
        raise FeedbackError("Direct sending isn't set up in this version. Use email or GitHub instead.")
    data = {"_subject": fb.subject, "message": fb.body(), "kind": fb.kind, "version": __version__}
    if fb.reply_to:
        data["email"] = fb.reply_to  # Formspree uses this as Reply-To
    req = urllib.request.Request(url, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": f"S2G/{__version__}"})
    try:
        with opener(req, timeout=15) as r:
            if not 200 <= getattr(r, "status", 200) < 300:
                raise FeedbackError(f"The feedback service answered {r.status}.")
    except urllib.error.HTTPError as e:
        raise FeedbackError(f"The feedback service refused it ({e.code}). Try email instead.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FeedbackError("Couldn't reach the feedback service. Check your internet, or use email.") from e


def _trim(fb: Feedback, room: int) -> str:
    body = fb.body()
    return body if len(body) <= room else body[:room] + "\n\n[cut short: the full text didn't fit in a link]"


def mailto_url(fb: Feedback) -> str:
    q = lambda s: urllib.parse.quote(s, safe="")  # noqa: E731
    base = f"mailto:{EMAIL}?subject={q(fb.subject)}&body="
    room = MAX_URL - len(base)
    body = _trim(fb, room)
    while len(q(body)) > room and len(body) > 200:  # percent-encoding makes it longer
        body = _trim(fb, int(len(body) * 0.8))
    return base + q(body)


def issue_url(fb: Feedback) -> str:
    label = {"bug": "bug", "idea": "enhancement"}.get(fb.kind)
    params = {"title": fb.subject.split("] ", 1)[-1], "body": _trim(fb, 4000)}
    if label:
        params["labels"] = label
    return f"https://github.com/{REPO}/issues/new?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
