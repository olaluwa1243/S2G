"""1.7.4: Python trusts the certificates the operating system trusts, so GitHub loads in S2G
whenever it loads in the browser (fixes CERTIFICATE_VERIFY_FAILED on some Windows PCs)."""
from __future__ import annotations

import builtins
import ssl

import pytest

from s2gui import tls


def _reset():
    try:
        import truststore
        truststore.extract_from_ssl()      # other tests may have started the GUI, which injects it
    except Exception:
        pass
    tls._done = False


@pytest.fixture(autouse=True)
def _clean():
    _reset()
    yield
    _reset()


def test_setup_switches_python_to_the_system_trust_store():
    pytest.importorskip("truststore")
    import truststore
    original = ssl.SSLContext
    assert tls.setup() is True
    assert ssl.SSLContext is truststore.SSLContext and ssl.SSLContext is not original
    assert tls.setup() is True                      # calling twice is fine


def test_setup_is_harmless_when_truststore_is_missing(monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "truststore":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    assert tls.setup() is False                     # keeps Python's own certificates, no crash


def test_uv_is_told_to_use_system_certificates(monkeypatch):
    from s2gui import envbuilder
    seen = {}

    class P:
        stdout = iter([])
        def wait(self, *a, **k): return 0
        returncode = 0
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(envbuilder.subprocess, "Popen", lambda cmd, **k: seen.update(k) or P())
    try:
        envbuilder._run(["uv", "--version"], lambda s: None)
    except Exception:
        pass
    assert seen["env"]["UV_NATIVE_TLS"] == "1"
