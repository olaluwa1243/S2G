"""Phase 4: link parsing, safe download/extract, entry detection. Uses a fake local GitHub."""
import threading

import pytest

from s2gui import intake
from s2gui.analyzer import analyze
from s2gui.intake import FetchError, fetch, find_entries, parse_link, safe_extract

from conftest import REPO, FakeGitHub, make_tar  # noqa: E402


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize("link,kind,owner,repo,ref,path", [
    ("psf/requests", "repo", "psf", "requests", "", ""),
    ("https://github.com/psf/requests.git", "repo", "psf", "requests", "", ""),
    ("github.com/a/b/tree/dev/tools", "repo", "a", "b", "dev", "tools"),
    ("https://github.com/a/b/blob/main/x/y.py", "file", "a", "b", "main", "x/y.py"),
    ("https://raw.githubusercontent.com/a/b/main/y.py", "file", "a", "b", "main", "y.py"),
    ("git@github.com:a/b.git", "repo", "a", "b", "", ""),
    ("https://github.com/a/b/issues", "repo", "a", "b", "", ""),
])
def test_parse_links(link, kind, owner, repo, ref, path):
    s = parse_link(link)
    assert (s.kind, s.owner, s.repo, s.ref, s.path) == (kind, owner, repo, ref, path)


def test_parse_gist_and_plain():
    assert parse_link("https://gist.github.com/sosa/0123456789abcdef0123").gist_id == "0123456789abcdef0123"
    assert parse_link("https://example.com/x/tool.py").kind == "url"


@pytest.mark.parametrize("bad", ["", "https://github.com/a", "https://example.com/page",
                                 "https://github.com/a/b/blob/main/README.md", "ftp://x/y.py"])
def test_parse_rejects(bad):
    with pytest.raises(FetchError):
        parse_link(bad)


# ---------------------------------------------------------------- extraction
def test_safe_extract_blocks_escapes(tmp_path):
    dest = tmp_path / "d"
    dest.mkdir()
    files, _ = safe_extract(make_tar({"ok.py": "print(1)\n"}, evil=True), dest)
    assert files == 1
    assert (dest / "ok.py").exists()
    assert not (dest / "link.py").exists()
    assert not (tmp_path / "escaped.py").exists()
    assert not (dest / "ok.py").stat().st_mode & 0o111  # never executable


def test_safe_extract_subfolder(tmp_path):
    safe_extract(make_tar(REPO), tmp_path, "sub")
    assert [p.name for p in tmp_path.iterdir()] == ["other.py"]


# ---------------------------------------------------------------- entries
def test_find_entries_ranks_the_real_tool(tmp_path):
    for name, body in REPO.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    es = find_entries(tmp_path, "tool")
    names = [e.rel(tmp_path) for e in es]
    assert names[0] == "tool.py"
    assert "setup.py" not in names and "tests/test_tool.py" not in names and "helpers.py" not in names
    assert "examples/demo.py" not in names[:2]
    assert "the README runs it" in es[0].reasons


# ---------------------------------------------------------------- fetching
def test_fetch_repo_then_analyze(gh):
    logs = []
    got = fetch(parse_link("me/tool"), log=logs.append)
    assert got.best.path.name == "tool.py" and got.obvious
    assert (got.folder / ".s2g-origin.json").exists()
    assert intake.origin_of(got.best.path)["url"] == "https://github.com/me/tool"
    r = analyze(got.best.path)
    assert r.pip_packages == ["requests"]                        # helpers is local, not pip
    assert any(d.import_name == "helpers" and d.kind == "local" for d in r.dependencies)
    assert any("Unpacking" in l for l in logs)


def test_fetch_twice_reuses_unless_fresh(gh):
    logs = []
    a = fetch(parse_link("me/tool"))
    (a.folder / "junk.py").write_text("x")
    b = fetch(parse_link("me/tool"), log=logs.append)
    assert b.folder == a.folder and (b.folder / "junk.py").exists() and b.bytes == 0
    assert any("Using the copy downloaded today" in x for x in logs)
    assert [e.path for e in b.entries] == [e.path for e in a.entries]
    c = fetch(parse_link("me/tool"), fresh=True)
    assert c.folder == a.folder and not (c.folder / "junk.py").exists() and c.bytes > 0
    assert not b.folder.with_name(b.folder.name + ".partial").exists()


def test_fetch_tree_ref(gh):
    got = fetch(parse_link("https://github.com/me/tool/tree/dev/sub"))
    assert [e.path.name for e in got.entries] == ["other.py"]


def test_fetch_single_file_that_needs_its_repo(gh):
    logs = []
    got = fetch(parse_link("https://github.com/me/tool/blob/main/tool.py"), log=logs.append)
    # tool.py imports helpers -> S2G switched to the whole repo, but keeps the linked file first
    assert any("whole project" in l for l in logs)
    assert (got.folder / "helpers.py").exists()
    assert got.best.path.name == "tool.py" and "the file you linked" in got.best.reasons


def test_fetch_single_standalone_file(gh):
    got = fetch(parse_link("https://raw.githubusercontent.com/me/solo/main/solo.py"))
    assert [e.path.name for e in got.entries] == ["solo.py"]
    assert analyze(got.best.path).interface == "sys.argv"


def test_fetch_gist(gh):
    got = fetch(parse_link("https://gist.github.com/sosa/0123456789abcdef0123"))
    assert got.best.path.name == "hello.py"
    assert analyze(got.best.path).inputs[0].source == "input()"


def test_fetch_errors_are_friendly(gh):
    with pytest.raises(FetchError, match="Not found"):
        fetch(parse_link("me/missing"))
    with pytest.raises(FetchError, match="web page"):
        fetch(parse_link("https://raw.githubusercontent.com/me/web/main/page.py"))
    # nothing half-downloaded left behind
    dl = intake.downloads_dir()
    assert not any(p.name.endswith(".partial") for p in dl.iterdir())


def test_size_limit(gh, monkeypatch):
    monkeypatch.setattr(intake, "MAX_ARCHIVE_BYTES", 100)
    with pytest.raises(FetchError, match="too big"):
        fetch(parse_link("me/tool"))


def test_cancel(gh):
    ev = threading.Event()
    ev.set()
    with pytest.raises(intake.Cancelled):
        fetch(parse_link("me/tool"), cancel=ev)


def test_file_needing_repo_falls_back_when_repo_unavailable(gh):
    FakeGitHub.routes.pop("/gh/me/tool/archive/main.tar.gz")
    logs = []
    got = fetch(parse_link("https://github.com/me/tool/blob/main/tool.py"), log=logs.append)
    assert [p.name for p in got.folder.glob("*.py")] == ["tool.py"]
    assert any("Keeping just the file" in l for l in logs) and got.notes
    r = analyze(got.best.path)
    assert "helpers" not in r.pip_packages  # known to be a repo file, never pip-installed
    assert intake.origin_of(got.best.path)["notes"]


def test_other_language_projects_get_a_clear_message(gh):
    FakeGitHub.routes["/gh/me/gotool/archive/HEAD.tar.gz"] = make_tar({
        "go.mod": "module example.com/gotool\n", "main.go": "package main\nfunc main() {}\n"})
    FakeGitHub.routes["/gh/me/nodetool/archive/HEAD.tar.gz"] = make_tar({
        "package.json": "{}", "index.js": "console.log(1)\n"})
    FakeGitHub.routes["/gh/me/plain/archive/HEAD.tar.gz"] = make_tar({"README.md": "hi\n"})
    with pytest.raises(FetchError, match="looks like a Go project"):
        fetch(parse_link("me/gotool"))
    with pytest.raises(FetchError, match="JavaScript"):
        fetch(parse_link("me/nodetool"))
    with pytest.raises(FetchError, match="no Python scripts"):
        fetch(parse_link("me/plain"))


def test_version_flag(capsys):
    import sys
    from s2gui import __main__ as m, __version__
    old = sys.argv
    sys.argv = ["s2g", "--version"]
    try:
        with pytest.raises(SystemExit) as e:
            m._main()
    finally:
        sys.argv = old
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out
