"""Trust the same certificates the computer's browser trusts.

Python ships its own idea of which certificate authorities to believe. On a Windows PC that
hasn't yet fetched a root certificate (Windows adds them on demand), or behind an antivirus
or company proxy that re-signs web traffic, Chrome loads github.com fine while Python says
"unable to get local issuer certificate". `truststore` makes Python ask the operating system
instead, exactly like the browser does. If it isn't installed we change nothing."""
from __future__ import annotations

_done = False


def setup() -> bool:
    """Make every HTTPS request in this process use the operating system's trust store.
    Safe to call more than once. Returns True when the system store is in use."""
    global _done
    if _done:
        return True
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # not installed, or an unusual Python: keep the defaults
        return False
    _done = True
    return True


def uv_env() -> dict[str, str]:
    """Same idea for uv, which downloads Python packages: use the system certificates too."""
    return {"UV_NATIVE_TLS": "1"}
