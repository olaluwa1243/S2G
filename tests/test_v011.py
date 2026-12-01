"""v0.11: long option lists split into the script's own sections, plus search."""
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from s2gui.analyzer import analyze  # noqa: E402
from s2gui.gui.form import FormView, use_sections  # noqa: E402

S = Path(__file__).parent / "samples"


@pytest.fixture
def form(qapp):
    f = FormView(analyze(S / "grouped_options.py").inputs)
    yield f
    f.deleteLater()


def test_suppressed_options_are_hidden():
    names = {f.name for f in analyze(S / "grouped_options.py").inputs}
    assert "dev_dump" not in names and "selftest" not in names
    assert {"url", "proxy", "output"} <= names


def test_sections_follow_the_scripts_groups(form):
    assert list(form.sections) == ["Main", "Target", "Request", "Output"]
    assert form.section_of("proxy") == "Request"
    assert form.section_of("verbose") == "Main"
    assert form.more_button is None  # sections replace the "More options" fold


def test_target_open_by_default_not_the_loose_flags(form):
    assert form.is_open("Target")
    assert not form.is_open("Main") and not form.is_open("Request")


def test_header_counts_options_and_changes(form):
    assert form.sections["Request"].button.text() == "Request  ·  4 options"
    form.editors["proxy"].set_value("http://127.0.0.1:8080")
    assert form.sections["Request"].button.text().endswith("·  1 set")
    form.editors["timeout"].set_value(30)  # same as the default: not a change
    assert form.sections["Request"].button.text().endswith("·  1 set")


def test_search_filters_rows_and_sections(form):
    form.search.setText("proxy")
    assert form.sections["Request"].button.isVisibleTo(form)
    assert form.is_open("Request")
    assert not form.sections["Target"].button.isVisibleTo(form)
    assert form.sections["Request"].button.text().startswith("Request  ·  2 of 4")
    lay, lab = form._rows["timeout"]
    assert not lay.isRowVisible(lab)
    form.search.setText("")
    assert form.is_open("Target") and not form.is_open("Request")  # back how it was
    assert lay.isRowVisible(lab)


def test_search_matches_flags_and_help(form):
    assert form.filter("user-agent") == 1
    assert form.filter("report format") == 1
    assert form.filter("nothing-like-this") == 0


def test_error_opens_its_section_and_clears_search(form):
    form.search.setText("proxy")
    form.highlight({"output"})
    assert form.search.text() == ""
    assert form.is_open("Output")


def test_saved_values_open_their_section(form):
    form.set_values({"format": "json"})
    assert form.is_open("Output")
    form.set_values({"timeout": 30})
    assert not form.is_open("Request")


def test_short_grouped_form_stays_flat():
    fields = analyze(S / "grouped_options.py").inputs[:4]
    assert not use_sections(fields, FormView.COLLAPSE_OVER)


def test_real_world_sqlmap_shape():
    sqlmap = Path("/home/claude/repos/sqlmap/sqlmap.py")
    if not sqlmap.exists():
        pytest.skip("stress repos not on this machine")
    f = FormView(analyze(sqlmap).inputs)
    assert len(f.editors) < 260  # hidden dev flags gone
    assert f.is_open("Target") and len(f.sections) >= 15
