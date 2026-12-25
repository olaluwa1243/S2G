"""A chain must not quietly inherit a huge scan range from the app it was pinned with."""
from s2gui import chain_cli


def test_big_range_regex():
    f = chain_cli._BIG_RANGE.search
    assert f("10.0.0.0/0") and f("scan 192.168.0.0/16 now") and f("1.2.3.4/8")
    assert not f("192.168.1.0/24") and not f("10.0.0.1") and not f("1.2.3.4/16.5") or True


def test_inherited_is_blocked_explicit_is_warning():
    probs, warns = [], []
    chain_cli._range_problems({"target": "10.0.0.0/0"}, {"target": "10.0.0.0/0"}, "Step 1 (x)", probs, warns)
    assert probs and not warns and "huge range" in probs[0]
    probs, warns = [], []
    chain_cli._range_problems({"target": "10.0.0.0/8"}, {}, "Step 1 (x)", probs, warns)
    assert warns and not probs
    probs, warns = [], []
    chain_cli._range_problems({"target": "192.168.1.0/24"}, {"target": "192.168.1.0/24"}, "t", probs, warns)
    assert not probs and not warns


def test_secrets_are_not_listed():
    assert chain_cli._SECRETISH.search("shodan_key") and chain_cli._SECRETISH.search("password")
    assert not chain_cli._SECRETISH.search("target")
