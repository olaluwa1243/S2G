"""1.13.0: one bundled line-icon set, tinted by theme; S2G's own emoji become icons, a person's own emoji stay."""
import re
from pathlib import Path

import pytest

from s2gui.gui import icons

ROOT = Path(__file__).resolve().parent.parent


def test_every_mapped_icon_is_bundled():
    missing = sorted({n for n in icons.GLYPHS.values() if not icons.exists(n)})
    assert not missing, missing


def test_every_icon_name_used_in_code_exists():
    names = set(re.findall(r'(?:set_icon|icons\.label|glyph)\([^,)]*?"([a-z0-9-]+)"', "".join(
        p.read_text() for p in (ROOT / "s2gui" / "gui").glob("*.py"))))
    names -= {"icon", "waiting"}          # variable names caught by the pattern, not icon names
    assert not [n for n in names if not icons.exists(n)]


def test_license_ships_with_the_icons():
    assert (ROOT / "s2gui" / "assets" / "icons" / "LICENSE-lucide.txt").read_text().startswith("ISC")
    assert "assets/icons/*" in (ROOT / "pyproject.toml").read_text()


def test_pixmap_is_tinted_and_retints_on_theme_change(qapp):
    from s2gui.gui import theme
    theme.apply(qapp, "dark")
    a = icons.pixmap("house", icons.theme_color("accent"), 18).toImage()
    theme.apply(qapp, "light")
    b = icons.pixmap("house", icons.theme_color("accent"), 18).toImage()
    assert not a.isNull() and not b.isNull() and a != b


def test_lead_and_auto_button(qapp):
    from PySide6.QtWidgets import QPushButton
    assert icons.lead("🏠  Home") == ("🏠", "Home")
    assert icons.lead("⚠️ careful") == ("⚠", "careful")
    assert icons.lead("plain")[0] == ""
    b = QPushButton("🛠️ Workshop")
    icons.auto_button(b)
    assert b.text() == "Workshop" and not b.icon().isNull()
    own = QPushButton("🐙 my own")          # an emoji with no S2G icon is left alone
    icons.auto_button(own)
    assert own.text() == "🐙 my own"


def test_status_line_turns_leading_emoji_into_an_icon(qapp):
    s = icons.StatusLine("✅ Done.")
    assert s.msg.text() == "Done." and not s.mark.isHidden() or s.mark.pixmap() is not None
    s.setText("Plain words")
    assert s.msg.text() == "Plain words" and s.mark.isHidden()


def test_glyph_keeps_a_persons_own_emoji(qapp):
    assert icons.glyph("🧩", 20).property("icon_name") == "puzzle"
    own = icons.glyph("🐙", 20)
    assert own.text() == "🐙" and not own.property("icon_name")
