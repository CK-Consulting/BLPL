"""Being let into the admin side, as distinct from being allowed to be.

Holding an admin role (instanceroles) says an account *may* administer. This
says that the person at the keyboard has just proved, with a passkey, that
they are that account, and has asked to go in. The two are separate on
purpose. A workspace session lasts a working day and is opened with a
passphrase or a passkey to decrypt design files; the admin side changes the
server for everyone, so it is entered deliberately, by a touch, and it lets
go on its own.

A passkey, not the passphrase: the passphrase can be typed by anyone who has
learned it, from anywhere, while a passkey is a device the administrator has
to be holding. An admin with no passkey enrolled cannot enter until they add
one from their account settings, which is the intended friction.

Held in memory, per Clerk session, like ``unlock.Unlocked`` and for the same
reason: the API runs a single process, and a restart sending every
administrator back through the door costs one touch each. Nothing here is a
secret. The master key the passkey unwraps along the way is checked and
dropped; entering the admin side does not unlock the workspace, and unlocking
the workspace does not enter the admin side.

Two limits. The idle one slides: fifteen minutes without a request and the
door closes (``BLPL_ADMIN_IDLE_MINUTES``). The absolute one does not: eight
hours after the touch, another is needed whatever happened in between, so a
script keeping a session warm cannot hold the door open indefinitely.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Mapping

DEFAULT_IDLE_MINUTES = 15
MIN_IDLE_MINUTES = 5
MAX_IDLE_MINUTES = 120
_MAX_SECONDS = 8 * 3600


def idle_minutes(env: Mapping[str, str] | None = None) -> int:
    """The deployment's idle limit, clamped. A value that is not a number is
    the default rather than an error: a typo here must not be what locks every
    administrator out, or what leaves the door open all day."""
    from . import adminconfig  # it imports instanceroles, which imports models

    env = os.environ if env is None else env
    try:
        value = int((env.get("BLPL_ADMIN_IDLE_MINUTES") or "").strip())
    except ValueError:
        value = DEFAULT_IDLE_MINUTES
    # An administrator's own setting, made from inside, over the deployment's.
    value = adminconfig.number("BLPL_ADMIN_IDLE_MINUTES", value)
    return max(MIN_IDLE_MINUTES, min(MAX_IDLE_MINUTES, value))


@dataclass
class _Held:
    idle_until: float
    until: float


class Entered:
    """The sessions currently inside the admin side."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[str, _Held] = {}

    def put(self, session_key: str) -> None:
        now = time.time()
        with self._lock:
            self._held[session_key] = _Held(now + idle_minutes() * 60, now + _MAX_SECONDS)

    def check(self, session_key: str) -> bool:
        """Whether this session is inside, extending its idle limit if so."""
        now = time.time()
        with self._lock:
            held = self._held.get(session_key)
            if held is None:
                return False
            if held.idle_until < now or held.until < now:
                self._held.pop(session_key, None)
                return False
            held.idle_until = now + idle_minutes() * 60
            return True

    def peek(self, session_key: str) -> bool:
        """The same answer without extending anything, for a page asking
        whether it is still inside. A status poll must not be what keeps an
        unattended browser in."""
        now = time.time()
        with self._lock:
            held = self._held.get(session_key)
            return held is not None and held.idle_until >= now and held.until >= now

    def drop(self, session_key: str) -> None:
        with self._lock:
            self._held.pop(session_key, None)

    def drop_all_for(self, prefix: str) -> None:
        """Every session of one account: what losing the role must do."""
        with self._lock:
            for key in [k for k in self._held if k.startswith(prefix)]:
                self._held.pop(key, None)
