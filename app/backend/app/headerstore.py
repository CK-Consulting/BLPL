"""The headers one user's requests to one endpoint carry beside its key.

A model server with no login of its own gets put behind a proxy that has one,
and such a proxy answers only a request carrying its own credential, in
headers of its own naming: Cloudflare Access wants ``CF-Access-Client-Id`` and
``CF-Access-Client-Secret``. A key cannot say that. It goes out as
``Authorization: Bearer``, which is the server's to read, not the proxy's.

The values are credentials, so everything keystore says about a key holds
here: every function takes a user, the value is sealed under that user's own
master key, it can be read only while they are unlocked, and it exists in the
clear only inside a request, on its way to a run's environment or an
in-process client. It must never reach an HTTP response body.

What differs is that the name is kept in the clear. It is not the secret, and
the settings screen lists what is set while the account is locked.

The associated data is the endpoint's id and the header's name, so a value
opens only as the header it was stored as, on the endpoint it was stored for.

What is stored is checked when it is stored. A name or a value that an HTTP
client would refuse to send is a run that fails at its first request, long
after the settings screen said "saved".
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import vault
from .models import EndpointHeader, User

#: How many headers one endpoint may have. A proxy asks for one or two.
MAX_HEADERS = 8
MAX_NAME = 64
#: Room for a signed token; a service token's secret is a few dozen characters.
MAX_VALUE = 4096

# A header name is an HTTP token (RFC 9110 §5.6.2).
_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# Printable ASCII and nothing else. The clients encode a header as ASCII and
# refuse what does not fit, and a control character is how one header becomes
# two: a line break in a value is a second header nobody reviewed.
_VALUE = re.compile(r"^[\x20-\x7e]+$")

# What describes the request itself. The HTTP client says these, from the
# request it actually built; a stored one would contradict it.
_FRAMING = frozenset({
    "host", "content-length", "content-type", "content-encoding",
    "transfer-encoding", "connection", "keep-alive", "upgrade", "te", "trailer",
    "proxy-connection",
})


class HeaderError(ValueError):
    """A header that cannot be stored, with the reason. Never quotes a value."""


def check_name(name: str) -> str:
    """The name as it will be stored, or HeaderError saying what is wrong."""
    name = (name or "").strip()
    if not name:
        raise HeaderError("a header needs a name")
    if len(name) > MAX_NAME:
        raise HeaderError(f"a header name is at most {MAX_NAME} characters")
    if not _NAME.match(name):
        raise HeaderError(
            f"{name!r} is not a header name: letters, digits and - _ . only, "
            "with no spaces and no colon"
        )
    if name.lower() in _FRAMING:
        raise HeaderError(
            f"{name} describes the request itself and is set by the HTTP client; "
            "it cannot be stored for an endpoint"
        )
    return name


def check_value(value: str) -> str:
    """The value as it will be stored, or HeaderError. The message never
    repeats what was typed: it is a credential, and messages are logged."""
    value = (value or "").strip()
    if not value:
        raise HeaderError("a header needs a value")
    if len(value) > MAX_VALUE:
        raise HeaderError(f"a header value is at most {MAX_VALUE} characters")
    if not _VALUE.match(value):
        raise HeaderError(
            "a header value is one line of plain ASCII text: no line breaks, "
            "no control characters, no accented or non-Latin letters"
        )
    return value


def checked(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Headers offered for one request rather than stored, held to what a
    stored one is held to: typed or stored, they end up in the same request.
    One name is one header however it is capitalised, under the spelling given
    last."""
    out: dict[str, str] = {}
    for name, value in (headers or {}).items():
        name, value = check_name(name), check_value(value)
        for held in [k for k in out if k.lower() == name.lower()]:
            del out[held]
        out[name] = value
    if len(out) > MAX_HEADERS:
        raise HeaderError(f"an endpoint has at most {MAX_HEADERS} headers")
    return out


def _aad(endpoint: str, name: str) -> str:
    """What a value is sealed as. The name in the one spelling names are
    compared in, so respelling a header does not orphan its ciphertext."""
    return f"{endpoint}#header#{name.lower()}"


def _rows(session: Session, user: User, endpoint: str):
    return session.scalars(
        select(EndpointHeader)
        .where(EndpointHeader.user_id == user.id, EndpointHeader.endpoint == endpoint)
        .order_by(EndpointHeader.name_key)
    ).all()


def put(
    session: Session, master_key: bytes, user: User, endpoint: str, name: str, value: str
) -> None:
    """Store (or replace) one header for one of this user's endpoints."""
    name, value = check_name(name), check_value(value)
    rows = _rows(session, user, endpoint)
    existing = next((r for r in rows if r.name_key == name.lower()), None)
    if existing is None and len(rows) >= MAX_HEADERS:
        raise HeaderError(f"an endpoint has at most {MAX_HEADERS} headers; remove one first")
    nonce, ciphertext = vault.encrypt_secret(master_key, _aad(endpoint, name), value)
    if existing is None:
        session.add(EndpointHeader(
            user_id=user.id, endpoint=endpoint, name=name, name_key=name.lower(),
            nonce=nonce, ciphertext=ciphertext,
        ))
    else:
        # In place, and under the spelling just typed.
        existing.name = name
        existing.nonce, existing.ciphertext = nonce, ciphertext


def get_all(session: Session, master_key: bytes, user: User, endpoint: str) -> dict[str, str]:
    """This user's headers for one endpoint, in the clear. Empty when it has none.

    The ONLY callers are the ones putting them into a run's environment or an
    in-process client. They must never reach an HTTP response body.
    """
    return {
        row.name: vault.decrypt_secret(
            master_key, _aad(endpoint, row.name), row.nonce, row.ciphertext
        )
        for row in _rows(session, user, endpoint)
    }


def names(session: Session, user: User) -> dict[str, list[str]]:
    """Which headers each of this user's endpoints has: names, never values.

    Needs no master key, so the settings screen can show what is set while
    the account is locked.
    """
    out: dict[str, list[str]] = {}
    for row in session.scalars(
        select(EndpointHeader)
        .where(EndpointHeader.user_id == user.id)
        .order_by(EndpointHeader.endpoint, EndpointHeader.name_key)
    ):
        out.setdefault(row.endpoint, []).append(row.name)
    return out


def delete(session: Session, user: User, endpoint: str, name: str) -> bool:
    """Forget one header. Needs no master key, as forgetting a key does not."""
    key = (name or "").strip().lower()
    row = next((r for r in _rows(session, user, endpoint) if r.name_key == key), None)
    if row is None:
        return False
    session.delete(row)
    return True
