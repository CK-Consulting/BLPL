"""Whether a request that changes something came from this app's own pages.

A request can prove who it is two ways. A Bearer token in the Authorization
header is put there by this app's JavaScript and by nothing else: a page on
another site cannot read it or add it. The ``__session`` cookie is different.
A browser attaches it to every request to this origin, including one a page
on another site makes with a form or a fetch, so a cookie alone proves who
the person is and nothing about what asked. Accepting it on a POST meant any
site a signed-in person visited could delete a project or start a run as
them.

The browser does say where such a request came from: the Origin header, on
every cross-origin request and every same-origin one that is not a plain
navigation, and the Referer as the older form of the same fact. So a request
that changes state and is carried by the cookie alone must name an origin,
and it must be ours.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

# Methods that only read. A GET that changed something would be its own bug;
# a navigation to /kicad/ is a cookie-only GET and has to keep working.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def configured_origins() -> set[str]:
    """Origins named in the deployment's settings: BLPL_ALLOWED_ORIGINS, and
    the ones passkeys are already bound to (BLPL_WEBAUTHN_ORIGIN)."""
    out = set()
    for name in ("BLPL_ALLOWED_ORIGINS", "BLPL_WEBAUTHN_ORIGIN"):
        for o in os.environ.get(name, "").split(","):
            if o.strip():
                out.add(o.strip().rstrip("/").lower())
    return out


def _origin_of(value: str | None) -> str:
    """``scheme://host[:port]`` of an Origin or Referer header, lower-cased;
    empty for a missing, opaque (``null``) or unreadable one."""
    if not value or value.strip().lower() == "null":
        return ""
    u = urlparse(value.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        return ""
    return f"{u.scheme}://{u.netloc}".lower()


def same_site(origin: str | None, referer: str | None, host: str | None,
              allowed: set[str] | None = None) -> bool:
    """True when the request names this app as where it came from.

    ``host`` is the Host header as the proxy passed it on. The hostname is
    compared, not the port: nginx forwards ``$host`` without one, and a cookie
    is not scoped to a port either, so a page on another port of this host
    could already send it.
    """
    source = _origin_of(origin) or _origin_of(referer)
    if not source:
        # No way to tell where it came from. A browser always says for the
        # requests this guards, so silence is refused rather than trusted.
        return False
    if source in (configured_origins() if allowed is None else allowed):
        return True
    ours = (host or "").strip().lower()
    ours = ours.rsplit(":", 1)[0] if ours.count(":") == 1 else ours     # host:port, not IPv6
    return bool(ours) and (urlparse(source).hostname or "") == ours.strip("[]")
