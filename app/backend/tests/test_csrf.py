"""A cookie says who the person is, not what asked.

The session cookie rides on every request to this origin, including one made
by a page on another site. Until this, any such page could POST as a signed-in
person. A Bearer token cannot be forged that way and is left alone.
"""

from __future__ import annotations

import pytest

from app import csrf
from conftest import init_body, sign_in


def _cookie_only(client):
    """The same session, carried the way a browser carries it to any request:
    by cookie, with no Authorization header."""
    token = client.headers.pop("Authorization").split(" ", 1)[1]
    client.cookies.set("__session", token)
    return client


def test_a_cross_site_post_carried_by_the_cookie_is_refused(client) -> None:
    sign_in(client)
    _cookie_only(client)
    r = client.post("/api/projects/init", json=init_body("scratch"),
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["detail"] == "cross-site request refused"
    assert client.get("/api/projects").json() == []          # nothing was created


def test_a_cookie_post_that_does_not_say_where_it_came_from_is_refused(client) -> None:
    sign_in(client)
    _cookie_only(client)
    assert client.post("/api/projects/init", json=init_body("scratch")).status_code == 403
    assert client.post("/api/projects/init", json=init_body("scratch"),
                       headers={"Origin": "null"}).status_code == 403


def test_the_apps_own_page_can_still_post_with_the_cookie(client) -> None:
    sign_in(client)
    _cookie_only(client)
    # TestClient's Host is "testserver".
    r = client.post("/api/projects/init", json=init_body("scratch"),
                    headers={"Origin": "http://testserver"})
    assert r.status_code == 200
    # An older browser names the page, not the origin.
    r = client.post("/api/projects/init", json=init_body("second"),
                    headers={"Referer": "http://testserver/projects/new"})
    assert r.status_code == 200


def test_reading_with_the_cookie_needs_no_origin(client) -> None:
    # A navigation to /kicad/ is a cookie-only GET, and so is every image and
    # download link. None of them changes anything.
    sign_in(client)
    _cookie_only(client)
    assert client.get("/api/projects").status_code == 200
    assert client.get("/api/authz/gate").status_code in (200, 204, 403)   # decided on its merits


def test_a_bearer_token_is_not_asked_where_it_came_from(client) -> None:
    # Only this app's JavaScript can put it there.
    sign_in(client)
    r = client.post("/api/projects/init", json=init_body("scratch"),
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 200


def test_an_unauthenticated_caller_still_gets_401_not_a_hint(client) -> None:
    r = client.post("/api/projects/init", json=init_body("x"),
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 401


@pytest.mark.parametrize("origin, referer, host, allowed, ok", [
    ("https://blpl.example.com", None, "blpl.example.com", set(), True),
    ("https://blpl.example.com", None, "blpl.example.com:443", set(), True),
    # nginx forwards $host without the port the browser used.
    ("http://box.local:1800", None, "box.local", set(), True),
    ("https://evil.example", None, "blpl.example.com", set(), False),
    # A subdomain, or a name that merely contains ours, is another site.
    ("https://blpl.example.com.evil.example", None, "blpl.example.com", set(), False),
    ("https://x.blpl.example.com", None, "blpl.example.com", set(), False),
    (None, "https://blpl.example.com/p/1", "blpl.example.com", set(), True),
    (None, "https://evil.example/blpl.example.com", "blpl.example.com", set(), False),
    (None, None, "blpl.example.com", set(), False),
    ("null", None, "blpl.example.com", set(), False),
    ("file:///etc/passwd", None, "blpl.example.com", set(), False),
    # Behind a proxy that rewrites Host, the configured origin is what counts.
    ("https://blpl.example.com", None, "backend:8000", {"https://blpl.example.com"}, True),
    ("https://blpl.example.com", None, "backend:8000", set(), False),
])
def test_same_site(origin, referer, host, allowed, ok) -> None:
    assert csrf.same_site(origin, referer, host, allowed) is ok


def test_configured_origins_come_from_either_setting(monkeypatch) -> None:
    monkeypatch.setenv("BLPL_WEBAUTHN_ORIGIN", "https://a.example/, https://b.example")
    monkeypatch.setenv("BLPL_ALLOWED_ORIGINS", "https://C.example")
    assert csrf.configured_origins() == {"https://a.example", "https://b.example", "https://c.example"}
