"""1.11.0: the design system (readable colours, one stylesheet, bundled type)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from s2gui.gui import design  # noqa: E402


@pytest.mark.parametrize("name, tok", [("dark", design.DARK), ("light", design.LIGHT)])
def test_every_colour_pair_is_readable(name, tok):
    bad = [(fg, bg, round(design.contrast(tok[fg], tok[bg]), 2), need) for fg, bg, need in design.CONTRAST_PAIRS
           if design.contrast(tok[fg], tok[bg]) < need]
    assert not bad, f"{name}: too little contrast {bad}"


def test_contrast_maths():
    assert design.contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert design.contrast("#777777", "#777777") == pytest.approx(1.0)


def test_light_and_dark_define_the_same_tokens():
    assert design.DARK.keys() == design.LIGHT.keys()
    assert all(v.startswith("#") and len(v) == 7 for t in (design.DARK, design.LIGHT) for v in t.values())


def test_stylesheet_uses_only_tokens_and_is_valid_qss(qapp):
    for tok in (design.DARK, design.LIGHT):
        qss = design.stylesheet(tok)
        assert "{t[" not in qss and "None" not in qss
        assert qss.count("{") == qss.count("}")
        qapp.setStyleSheet(qss)               # Qt would log a parse error for bad QSS; it must not raise
    qapp.setStyleSheet("")


def test_the_bundled_typeface_loads_and_is_licensed(qapp):
    for f in design.FONT_FILES:
        assert (design.ASSETS / f).is_file()
    assert (design.ASSETS / "Inter-LICENSE.txt").read_text().startswith("Format:")
    assert design.load_fonts() is True


def test_theme_applies_stylesheet_and_font(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path))
    from s2gui.gui import theme
    theme.apply(qapp, "dark")
    assert "QPushButton" in qapp.styleSheet() and qapp.font().family() == design.FONT_FAMILY
    theme.apply(qapp, "light")
    assert design.LIGHT["accent"] in qapp.styleSheet()
