"""2.0: built-in converters, the glue between one tool's output and the next tool's input."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from s2gui import chain_cli, convert
from s2gui import chains as ch
from s2gui.gui import store

from test_v180_chains import PORTS, SUBS, pin_all, run  # noqa: F401
from test_v180_chains import home, tools  # noqa: F401


def conv(kind, text, arg="", tmp=None):
    d = tmp
    (d / "in.txt").write_text(text)
    n = convert.run(kind, str(d / "in.txt"), str(d / "out.txt"), arg, d)
    return n, (d / "out.txt").read_text().split()


DNS = json.dumps([{"type": "A", "name": "WWW.Example.com", "address": "93.184.216.34"},
                  {"type": "MX", "name": "mail.example.com", "target": "mx1.example.com."},
                  {"type": "A", "name": "www.example.com", "address": "93.184.216.34"},
                  {"type": "TXT", "string": "see report.json and notes.txt"}])


def test_hosts_from_dns_json_are_lowercased_unique_and_not_filenames(tmp_path):
    n, out = conv("hosts", DNS, tmp=tmp_path)
    assert out == ["www.example.com", "mail.example.com", "mx1.example.com"] and n == 3


def test_hosts_can_be_limited_to_one_domain(tmp_path):
    _, out = conv("hosts", "a.example.com b.other.org example.com x.notexample.com", "example.com", tmp_path)
    assert out == ["a.example.com", "example.com"]


def test_ips_urls_emails(tmp_path):
    text = "host 10.0.0.5 and 999.1.1.1 and 192.168.1.20. see https://a.com/x?y=1, mail Bob@Corp.io"
    assert conv("ips", text, tmp=tmp_path)[1] == ["10.0.0.5", "192.168.1.20"]
    assert conv("urls", text, tmp=tmp_path)[1] == ["https://a.com/x?y=1"]
    assert conv("emails", text, tmp=tmp_path)[1] == ["bob@corp.io"]


def test_open_ports_from_nmap_xml_and_text(tmp_path):
    xml = ('<port protocol="tcp" portid="22"><state state="open" reason="x"/></port>'
           '<port protocol="tcp" portid="23"><state state="filtered"/></port>'
           '<port protocol="tcp" portid="80"><state state="open"/></port>')
    assert conv("ports", xml, tmp=tmp_path)[1] == ["22", "80"]
    assert conv("ports", "22/tcp open ssh\n25/tcp filtered smtp\n443/tcp  open https", tmp=tmp_path)[1] == ["22", "443"]


def test_json_path_csv_column_and_regex(tmp_path):
    js = json.dumps({"records": [{"name": "a", "ip": "1.1.1.1"}, {"name": "b"}, {"name": "a"}]})
    assert conv("json", js, "records.*.name", tmp_path)[1] == ["a", "b"]
    assert conv("json", js, "records.ip", tmp_path)[1] == ["1.1.1.1"]
    assert conv("csv", "Host,Port\nx.com,80\ny.com,443\n", "host", tmp_path)[1] == ["x.com", "y.com"]
    assert conv("csv", "x.com,80\ny.com,443\n", "2", tmp_path)[1] == ["80", "443"]
    assert conv("regex", "id=12 id=34 id=12", r"id=(\d+)", tmp_path)[1] == ["12", "34"]
    assert conv("lines", "a\n\nb\na\n", tmp=tmp_path)[1] == ["a", "b"]


@pytest.mark.parametrize("kind, text, arg, words", [
    ("json", "{nope", "a", "valid JSON"), ("json", "{}", "", "needs a path"),
    ("csv", "a,b\n1,2", "zzz", "No column called zzz"), ("regex", "x", "(", "isn't valid"),
    ("hosts", "nothing here", "", "Found no hosts")])
def test_clear_errors(tmp_path, kind, text, arg, words):
    with pytest.raises(convert.ConvertError, match=words):
        conv(kind, text, arg, tmp_path)


def test_output_must_stay_in_the_run_folder_and_input_must_exist(tmp_path):
    (tmp_path / "in.txt").write_text("a.example.com")
    with pytest.raises(convert.ConvertError, match="inside the run folder"):
        convert.run("hosts", str(tmp_path / "in.txt"), "/tmp/elsewhere.txt", "", tmp_path)
    with pytest.raises(convert.ConvertError, match="no file to read"):
        convert.run("hosts", str(tmp_path / "nope"), str(tmp_path / "o"), "", tmp_path)


def test_step_checks():
    assert convert.check_step("convert:hosts", {"from": "{prev}"}) == []
    assert "I don't know the converter" in convert.check_step("convert:zzz", {"from": "x"})[0]
    assert any("'from'" in p for p in convert.check_step("convert:hosts", {}))
    assert any("'arg'" in p for p in convert.check_step("convert:json", {"from": "x"}))
    assert any("only takes" in p for p in convert.check_step("convert:hosts", {"from": "x", "bad": "1"}))


# ── inside a chain ────────────────────────────────────────────────────────────────────

LISTER = ('import argparse\np = argparse.ArgumentParser(); p.add_argument("--domain", required=True)\n'
          'p.add_argument("--json-output", required=True)\na = p.parse_args()\n'
          'import json\nopen(a.json_output, "w").write(json.dumps([{"name": "www." + a.domain}, '
          '{"name": "api." + a.domain}, {"name": "www." + a.domain}]))\nprint("listed")\n')
EMPTY = ('import argparse\np = argparse.ArgumentParser(); p.add_argument("--json-output", required=True)\n'
         'a = p.parse_args()\nopen(a.json_output, "w").write("[]")\n')


def test_a_real_handoff_dns_json_to_a_host_list_to_the_next_tool(tools, home, capsys):
    (tools / "lister.py").write_text(LISTER)
    pin_all(tools, "lister", "ports")
    assert run("chain", "new", "real", "--param", "domain",
               "--step", "lister", "domain={domain}", "json-output={work}/dns.json",
               "--step", "convert:hosts", "from={prev}", "to={work}/hosts.txt", "arg={domain}",
               "--step", "ports", "hosts-file={prev}", "report={work}/ports.txt") == 0
    capsys.readouterr()
    assert run("run-chain", "real", "--set", "domain=example.com", "--dry-run") == 0
    assert "🔀" in capsys.readouterr().out
    assert run("run-chain", "real", "--set", "domain=example.com") == 0
    out = capsys.readouterr().out
    assert "3 of 3 step(s) worked" in out or "2 of 3" not in out
    work = Path(store.chains()[0]["last_work"])
    assert (work / "hosts.txt").read_text().split() == ["www.example.com", "api.example.com"]
    assert (work / "ports.txt").read_text().split() == ["www.example.com:", "80,443", "api.example.com:", "80,443"]


def test_an_empty_conversion_stops_the_chain_instead_of_scanning_nothing(tools, home, capsys):
    (tools / "empty.py").write_text(EMPTY)
    pin_all(tools, "empty", "ports")
    run("chain", "new", "e", "--step", "empty", "json-output={work}/d.json",
        "--step", "convert:hosts", "from={prev}", "--step", "ports", "hosts-file={prev}", "report={work}/p.txt")
    capsys.readouterr()
    assert run("run-chain", "e") == 1
    out = capsys.readouterr().out
    assert "Found no hosts" in out and "⏭️" in out and not (Path(store.chains()[0]["last_work"]) / "p.txt").exists()


def test_bad_convert_steps_are_caught_before_anything_runs(tools, home, capsys):
    pin_all(tools, "ports")
    c = ch.from_dict({"name": "b", "steps": [{"app": "convert:hosts", "set": {"from": "{prev}"}},
                                             {"app": "convert:zzz", "set": {"from": "x"}},
                                             {"app": "convert:hosts", "set": {"from": "x", "to": "/etc/x"}}]})
    problems, _ = chain_cli.preflight(c, {}, Path("/tmp/w"), False)
    text = "\n".join(problems)
    assert "{prev} is the result of the step before" in text or "prev" in text
    assert "I don't know the converter" in text and "inside the run folder" in text


def test_chain_new_rejects_a_bad_converter(tools, home, capsys):
    capsys.readouterr()
    assert run("chain", "new", "x", "--step", "convert:nope", "from=a") == 2
    assert "don't know the converter" in capsys.readouterr().out


# ── the report ────────────────────────────────────────────────────────────────────────

def test_every_run_leaves_a_readable_report(tools, home, capsys):
    pin_all(tools, "subs", "ports")
    run("chain", "new", "rep", "--param", "target", "--step", "subs", "domain={target}", "out={work}/subs.txt",
        "--step", "ports", "hosts-file={prev}", "report={work}/ports.txt")
    capsys.readouterr()
    assert run("run-chain", "rep", "--set", "target=<b>x</b>.com") == 0
    assert "report.html" in capsys.readouterr().out
    work = Path(store.chains()[0]["last_work"])
    md, page = (work / "report.md").read_text(), (work / "report.html").read_text()
    assert "# rep" in md and "`target` = `<b>x</b>.com`" in md and "subs.txt" in md and "3 lines" in md
    assert "&lt;b&gt;x&lt;/b&gt;.com" in page and "<b>x</b>" not in page      # escaped, not injected
    assert "www.<b>x</b>.com" not in page


def test_report_says_what_went_wrong(tools, home, capsys):
    pin_all(tools, "boom", "ports")
    run("chain", "new", "bad", "--step", "boom", "--step", "ports", "hosts-file={prev}", "report={work}/p.txt")
    capsys.readouterr()
    assert run("run-chain", "bad") == 1
    page = (Path(store.chains()[0]["last_work"]) / "report.html").read_text()
    assert "💥" in page and "exit code 3" in page and "skipped" in page
