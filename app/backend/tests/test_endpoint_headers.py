"""Headers an endpoint's requests carry beside its key.

A model server with no login of its own gets put behind a proxy that has one,
and the proxy answers only a request carrying its own credential, in headers
of its own naming: Cloudflare Access wants ``CF-Access-Client-Id`` and
``CF-Access-Client-Secret``. An endpoint had a key and nothing else, and a key
goes out as ``Authorization: Bearer``, which such a proxy does not read.

The values are credentials, so they are kept the way a key is: sealed under
their owner's master key, bound to the endpoint and the header they were
stored for, listed by name only, and handed to a run in a variable of the
endpoint's own that the chain names and never contains.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import appconfig, headerstore, llm_resolver, llmconfig, vault
from app.models import EndpointHeader, LlmEndpoint, LlmTaskRoute, ProviderKey

KEY = b"k" * 32
A, B = (llmconfig.new_id() for _ in range(2))
ACCESS = {"CF-Access-Client-Id": "abc.access", "CF-Access-Client-Secret": "s3cret-value"}


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    for table in (LlmEndpoint, LlmTaskRoute, ProviderKey, EndpointHeader):
        table.__table__.create(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


class _User:
    def __init__(self, user_id: int = 1) -> None:
        self.id = user_id


def _store(session, user, endpoint: str = A, headers: dict = ACCESS) -> None:
    for name, value in headers.items():
        headerstore.put(session, KEY, user, endpoint, name, value)
    session.flush()


# -- the store ----------------------------------------------------------------


def test_a_value_is_sealed_and_opens_only_as_the_header_it_was_stored_as(session) -> None:
    user = _User()
    _store(session, user)

    assert headerstore.get_all(session, KEY, user, A) == ACCESS
    rows = {r.name: r for r in session.scalars(select(EndpointHeader))}
    assert all(b"s3cret-value" not in r.ciphertext for r in rows.values())

    # Bound to the header it belongs to: the secret's bytes moved under the
    # other name fail to open instead of sending a credential as an id.
    ident, secret = rows["CF-Access-Client-Id"], rows["CF-Access-Client-Secret"]
    ident.nonce, ident.ciphertext = secret.nonce, secret.ciphertext
    session.flush()
    with pytest.raises(vault.VaultError):
        headerstore.get_all(session, KEY, user, A)


def test_a_value_does_not_open_under_another_endpoint_or_another_key(session) -> None:
    user = _User()
    _store(session, user)

    # Another endpoint has none of its own, and is not handed this one's.
    assert headerstore.get_all(session, KEY, user, B) == {}
    assert headerstore.get_all(session, KEY, _User(2), A) == {}
    # The same row refiled under another endpoint no longer authenticates.
    for row in session.scalars(select(EndpointHeader)):
        row.endpoint = B
    session.flush()
    with pytest.raises(vault.VaultError):
        headerstore.get_all(session, KEY, user, B)
    with pytest.raises(vault.VaultError):
        headerstore.get_all(session, b"x" * 32, user, B)


def test_a_name_is_one_header_however_it_is_capitalised(session) -> None:
    """Header names are not case-sensitive. Two rows for one header would both
    be sent, and which value the proxy read would be its own business."""
    user = _User()
    headerstore.put(session, KEY, user, A, "CF-Access-Client-Id", "old")
    headerstore.put(session, KEY, user, A, "cf-access-client-id", "new")
    session.flush()

    assert headerstore.get_all(session, KEY, user, A) == {"cf-access-client-id": "new"}
    assert headerstore.delete(session, user, A, "CF-ACCESS-CLIENT-ID") is True
    assert headerstore.delete(session, user, A, "CF-ACCESS-CLIENT-ID") is False
    assert headerstore.get_all(session, KEY, user, A) == {}


def test_names_are_listed_without_the_key_that_opens_the_values(session) -> None:
    """The settings screen shows what is set while the account is locked."""
    user = _User()
    _store(session, user)
    _store(session, _User(2), B, {"X-Other": "theirs"})

    assert headerstore.names(session, user) == {
        A: ["CF-Access-Client-Id", "CF-Access-Client-Secret"]
    }
    assert headerstore.names(session, _User(3)) == {}


@pytest.mark.parametrize(
    ("name", "value", "says"),
    [
        ("", "v", "name"),
        ("Two Words", "v", "name"),
        ("Name:", "v", "name"),
        ("X-" + "a" * 200, "v", "name"),
        # The request's own framing, which the HTTP client must be the one to say.
        ("Host", "elsewhere.example", "Host"),
        ("content-length", "0", "content-length"),
        ("Transfer-Encoding", "chunked", "Transfer-Encoding"),
        ("X-Token", "", "value"),
        ("X-Token", "   ", "value"),
        # One header only: a line break in a value is a second header smuggled in.
        ("X-Token", "a\r\nX-Injected: 1", "value"),
        ("X-Token", "café", "value"),
        ("X-Token", "v" * 9000, "value"),
    ],
)
def test_a_header_a_request_cannot_carry_is_refused_when_it_is_stored(
    session, name, value, says
) -> None:
    """Refused here, with the reason, and not when a run is under way and the
    HTTP client refuses to build the request."""
    with pytest.raises(headerstore.HeaderError) as refused:
        headerstore.put(session, KEY, _User(), A, name, value)

    assert says.lower() in str(refused.value).lower()
    # What was typed as a value is a credential: the refusal does not repeat it.
    if len(value.strip()) > 3:
        assert value not in str(refused.value)
    assert headerstore.names(session, _User()) == {}


def test_an_endpoint_has_room_for_a_handful_of_headers_and_no_more(session) -> None:
    user = _User()
    for n in range(headerstore.MAX_HEADERS):
        headerstore.put(session, KEY, user, A, f"X-H{n}", "v")
    session.flush()
    with pytest.raises(headerstore.HeaderError, match="at most"):
        headerstore.put(session, KEY, user, A, "X-One-More", "v")
    # Replacing one that is there is not one more.
    headerstore.put(session, KEY, user, A, "x-h0", "again")


def test_deleting_an_endpoint_takes_its_headers(session) -> None:
    user = _User()
    ep = lambda i, n: appconfig.Endpoint(name=n, kind="openai-compatible", model="m", id=i,
                                         base_url="https://box.example/v1", auth="none")
    both = appconfig.AppConfig(endpoints={A: ep(A, "box"), B: ep(B, "spare")},
                               tasks={"default": [A, B]})
    llmconfig.save(session, user, both)
    _store(session, user, A)
    _store(session, user, B, {"X-Spare": "kept"})

    llmconfig.save(session, user, appconfig.AppConfig(endpoints={B: ep(B, "spare")},
                                                     tasks={"default": [B]}))

    assert headerstore.names(session, user) == {B: ["X-Spare"]}


def test_each_endpoint_reads_its_headers_from_a_variable_no_other_has() -> None:
    from app.sandbox import driver

    a, b = llm_resolver.headers_env_var(A), llm_resolver.headers_env_var(B)
    assert a != b and a != llm_resolver.key_env_var(A)
    assert a.replace("_", "").isalnum() and a == a.upper()
    # Its name says it is a secret, so it is one of the things a workspace's
    # standing environment refuses, and reaches a run only as a run's own.
    assert driver.looks_secret(a)
    rp = llm_resolver.ResolvedProvider(provider="openai-compatible", model="m", id=A)
    assert rp.headers_env == a


# -- through the app ----------------------------------------------------------

from conftest import (  # noqa: E402
    enqueue_only, give_endpoint, init_body, key_url, queued_env, sign_in,
)


def _box(client, **routes) -> str:
    """A signed-in user with a hosted endpoint, and a model server of their
    own behind a proxy: no key, two headers. Returns the server's id."""
    sign_in(client)
    give_endpoint(name="cloud")
    client.put(key_url("cloud"), json={"value": "sk-cloud"})
    box = give_endpoint(
        name="box", kind="openai-compatible", model="m", auth="none",
        base_url="https://box.example/v1", tasks=routes or {"stage1": ["box", "cloud"]},
    )
    for name, value in ACCESS.items():
        r = client.put(f"/api/settings/secrets/{box}/headers/{name}", json={"value": value})
        assert r.status_code == 200, r.text
    return box


def _as_the_user(fn):
    """Call ``fn(session, user, master_key)`` the way a request handler is."""
    import app.db
    import app.main as main
    import app.unlock as unlock_mod
    from app.models import User

    master = main.unlocked.get(unlock_mod.session_key_for("user_test", {}))
    with app.db.SessionFactory() as s:
        user = s.scalar(select(User).where(User.clerk_user_id == "user_test"))
        return fn(s, user, master)


def test_settings_lists_a_headers_name_and_never_its_value(client) -> None:
    box = _box(client)

    shown = {e["id"]: e for e in client.get("/api/settings").json()["endpoints"]}
    assert shown[box]["headers"] == ["CF-Access-Client-Id", "CF-Access-Client-Secret"]
    assert [e["headers"] for e in shown.values() if e["id"] != box] == [[]]
    assert "s3cret-value" not in client.get("/api/settings").text

    gone = client.delete(f"/api/settings/secrets/{box}/headers/cf-access-client-id")
    assert gone.json() == {"ok": True, "removed": True}
    shown = {e["id"]: e for e in client.get("/api/settings").json()["endpoints"]}
    assert shown[box]["headers"] == ["CF-Access-Client-Secret"]


def test_a_header_is_stored_for_an_endpoint_that_has_been_saved(client) -> None:
    """Like a key: one sent for an id that is no endpoint of this user's would
    sit in the table with nothing to send it."""
    import uuid

    sign_in(client)
    r = client.put(f"/api/settings/secrets/{uuid.uuid4()}/headers/X-Token", json={"value": "v"})
    assert r.status_code == 404 and "save" in r.json()["detail"]


def test_a_header_that_cannot_be_sent_is_refused_with_the_reason(client) -> None:
    box = _box(client)

    r = client.put(f"/api/settings/secrets/{box}/headers/Host", json={"value": "elsewhere"})
    assert r.status_code == 400 and "Host" in r.json()["detail"]
    r = client.put(f"/api/settings/secrets/{box}/headers/X-Token", json={"value": "a\nb"})
    assert r.status_code == 400 and "value" in r.json()["detail"]


def test_a_run_is_handed_the_headers_in_a_variable_its_chain_names(client) -> None:
    """The chain is logged and stored; the values are not in it. They ride in a
    variable of the endpoint's own, as its key does, and the entry names it."""
    box = _box(client)
    client.post("/api/projects/init", json=init_body("scratch"))

    enqueue_only(client, "/api/projects/scratch/stages/stage1")
    env = queued_env("scratch")

    chain = json.loads(env["HDM_LLM_CHAIN"])
    var = llm_resolver.headers_env_var(box)
    assert [c["endpoint"] for c in chain] == ["box", "cloud"]
    assert chain[0]["headers_env"] == var and json.loads(env[var]) == ACCESS
    # An endpoint with none says nothing about headers at all.
    assert "headers_env" not in chain[1]
    assert not any(k.startswith("BLPL_LLM_HEADERS") for k in env if k != var)
    assert "s3cret-value" not in env["HDM_LLM_CHAIN"]


def test_what_a_run_is_handed_is_what_the_pipeline_reads(client, monkeypatch) -> None:
    """The two halves agree: the field the app writes into a chain entry and
    the variable it fills are the ones the pipeline looks for and can read."""
    from blpl.core import llm_adapter

    _box(client)
    client.post("/api/projects/init", json=init_body("scratch"))
    enqueue_only(client, "/api/projects/scratch/stages/stage1")
    env = queued_env("scratch")
    for name, value in env.items():
        if name.startswith(llm_resolver.HEADERS_ENV_PREFIX):
            monkeypatch.setenv(name, value)

    box, cloud = json.loads(env["HDM_LLM_CHAIN"])
    assert llm_adapter.entry_headers(box) == ACCESS
    assert llm_adapter.entry_headers(cloud) is None


def test_a_run_of_several_stages_carries_the_headers_of_each_stages_endpoints(client) -> None:
    """One child runs stage0 and stage1, routed to different endpoints. Only
    the keys were copied across from each task's chain, so the endpoint
    stage1 is routed to would have been asked without its headers."""
    box = _box(client, stage0=["cloud"], stage1=["box"])
    client.post("/api/projects/init", json=init_body("routed"))

    enqueue_only(client, "/api/projects/routed/pipeline?from_stage=stage0&to_stage=stage8")
    env = queued_env("routed")

    var = llm_resolver.headers_env_var(box)
    chains = json.loads(env["HDM_LLM_CHAINS"])
    assert [c.get("headers_env") for c in chains["stage1"]] == [var]
    assert [c.get("headers_env") for c in chains["stage0"]] == [None]
    assert json.loads(env[var]) == ACCESS


def test_a_run_in_a_workspace_is_given_the_headers_its_chains_name() -> None:
    """A run's secrets are picked by name out of what was queued, and only
    those its chains name. A variable nothing names stays behind."""
    from app.sandbox import jobs

    chain = [{"provider": "openai-compatible", "endpoint": "box", "model": "m",
              "base_url": "https://box.example/v1", "key_env": "",
              "headers_env": "BLPL_LLM_HEADERS_SECRET__BOX"}]
    queued = {
        "HDM_LLM_CHAIN": json.dumps(chain),
        "HDM_LLM_CHAINS": json.dumps({"stage1": [dict(chain[0], headers_env="BLPL_LLM_HEADERS_SECRET__TWO")]}),
        "BLPL_LLM_HEADERS_SECRET__BOX": json.dumps(ACCESS),
        "BLPL_LLM_HEADERS_SECRET__TWO": json.dumps({"X-Two": "2"}),
        "BLPL_LLM_HEADERS_SECRET__UNUSED": json.dumps({"X-Other": "not-in-a-chain"}),
        "BLPL_SERVER_KEY": "k" * 44,
    }

    got = jobs.operation_inject(["python", "-m", "blpl.core.cli", "stage1"], queued)

    assert got == {k: v for k, v in queued.items()
                   if k not in ("BLPL_LLM_HEADERS_SECRET__UNUSED", "BLPL_SERVER_KEY")}


def test_a_chat_turn_and_a_tool_ask_the_endpoint_with_its_headers(client) -> None:
    """Chat, and the tools a turn dispatches, call the endpoint from this
    process and never see a run's environment."""
    import app.main as main

    _box(client, default=["box"], chat=["box"])

    def built(s, user, master):
        return (
            main._chat_chain(s, user, master)[0],
            main._chat_endpoint(s, user, master),
            main._task_endpoints(s, user, master, "default")[0],
        )

    for endpoint in _as_the_user(built):
        assert endpoint.name == "box" and dict(endpoint.headers) == ACCESS


def test_an_endpoint_is_asked_for_its_window_through_the_proxy(client, monkeypatch) -> None:
    import app.main as main

    box = _box(client)
    asked: list[tuple] = []
    monkeypatch.setattr(main.limits, "describe", lambda *a: asked.append(a) or (81_920, None))
    main._DISCOVERED_CONTEXT.pop(box, None)

    assert _as_the_user(lambda s, user, master: main._context_of(s, user, master, box)) == 81_920
    assert asked[0][:3] == ("https://box.example/v1", None, "m")
    assert dict(asked[0][3]) == ACCESS
    main._DISCOVERED_CONTEXT.pop(box, None)


def _proxy(monkeypatch, pages: dict) -> list[dict]:
    """A model server behind a proxy: an address in ``pages`` answers a request
    carrying the two headers, and everything else is refused with 403."""
    import io
    import urllib.error

    import app.main as main

    sent: list[dict] = []

    class Resp(io.BytesIO):
        landed = ""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def geturl(self):
            return self.landed

    def urlopen(req, timeout=None):
        headers = {k.lower(): v for k, v in req.header_items()}
        sent.append({"url": req.full_url, **headers})
        known = all(headers.get(k.lower()) == v for k, v in ACCESS.items())
        if known and req.full_url in pages:
            page = pages[req.full_url]
            # A page that is not JSON is given as (where the request ended up, body).
            landed, body = page if isinstance(page, tuple) else (req.full_url, json.dumps(page))
            resp = Resp(body.encode())
            resp.landed = landed
            return resp
        code = 403 if not known else 404
        raise urllib.error.HTTPError(req.full_url, code, "Forbidden", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(main.urllib.request, "urlopen", urlopen)
    return sent


def test_listing_a_saved_endpoints_models_goes_through_the_proxy(client, monkeypatch) -> None:
    """"list models" on a saved endpoint is asked with its stored key; behind a
    proxy it has to be asked with its stored headers as well, or the one
    button that would show the endpoint works says it is refused."""
    box = _box(client)
    sent = _proxy(monkeypatch, {
        "https://box.example/v1/models": {"data": [{"id": "m"}]},
        "https://box.example/v1/chat/completions": {"choices": []},
    })

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1", "id": box})

    assert r.status_code == 200, r.text
    assert r.json()["models"] == ["m"]
    # Every request of the probe, the one that tries an image included.
    assert len(sent) == 2
    assert all(s["cf-access-client-secret"] == "s3cret-value" for s in sent)


def test_a_refused_listing_says_to_check_the_headers_as_well_as_the_key(client, monkeypatch) -> None:
    """An endpoint with no headers stored, behind a proxy that wants some."""
    sign_in(client)
    _proxy(monkeypatch, {})

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1"})

    assert r.status_code == 502
    said = r.json()["detail"]
    assert "answered HTTP 403" in said and "check the API key" in said
    assert "request headers" in said


def test_an_ollama_servers_capabilities_are_asked_through_the_proxy(monkeypatch) -> None:
    import app.main as main

    sent = _proxy(monkeypatch, {"https://box.example/api/show": {"capabilities": ["tools"]}})

    caps = main._model_capabilities("ollama", "https://box.example/api/tags", ["m"], dict(ACCESS))

    assert caps == {"m": ["tools"]}
    assert sent[0]["cf-access-client-id"] == "abc.access"


def test_a_listing_names_itself_rather_than_leaving_urllib_to(client, monkeypatch) -> None:
    """urllib's own name, "Python-urllib/3.x", is one Cloudflare's Browser
    Integrity Check answers 403 before it looks at a credential, so a server
    behind a Cloudflare hostname listed nothing whatever headers it was sent.
    Every request of the probe says what is asking."""
    box = _box(client)
    sent = _proxy(monkeypatch, {
        "https://box.example/v1/models": {"data": [{"id": "m"}]},
        "https://box.example/v1/chat/completions": {"choices": []},
    })

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1", "id": box})

    assert r.status_code == 200, r.text
    assert len(sent) == 2
    assert all(s["user-agent"].startswith("BLPL/") for s in sent)


def test_the_other_addresses_a_listing_tries_are_asked_under_the_same_name(client, monkeypatch) -> None:
    """Added as kind ollama, the server is asked for /api/tags, has none, and
    is then asked where else its list is. Those requests go through the same
    proxy, so they need the same name."""
    box = _box(client)
    sent = _proxy(monkeypatch, {"https://box.example/v1/models": {"data": [{"id": "m"}]}})

    r = client.post("/api/settings/llm/models",
                    json={"kind": "ollama", "base_url": "https://box.example", "id": box})

    assert r.status_code == 502
    assert r.json()["detail"]["suggest"] == {"kind": "openai-compatible", "base_url": "https://box.example/v1"}
    assert [s["url"] for s in sent] == ["https://box.example/api/tags", "https://box.example/v1/models"]
    assert all(s["user-agent"].startswith("BLPL/") for s in sent)


def test_a_user_agent_stored_on_the_endpoint_replaces_the_apps_own(client, monkeypatch) -> None:
    """A proxy with a rule of its own about who may ask is the endpoint
    owner's to satisfy, with a header like any other."""
    box = _box(client)
    assert client.put(f"/api/settings/secrets/{box}/headers/user-agent",
                      json={"value": "fleet-probe/2"}).status_code == 200
    sent = _proxy(monkeypatch, {"https://box.example/v1/models": {"data": []}})

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1", "id": box})

    assert r.status_code == 200, r.text
    assert [s["user-agent"] for s in sent] == ["fleet-probe/2"]


def test_a_login_page_in_place_of_a_list_is_named_as_one(client, monkeypatch) -> None:
    """A proxy that does not like its credential may send the request on to a
    sign-in page, which answers 200. That read "could not reach ...
    (JSONDecodeError ...)" about a server that had just been reached. The
    reply names where the request ended up, and nothing of that address but
    the host."""
    box = _box(client)
    _proxy(monkeypatch, {"https://box.example/v1/models": (
        "https://team.login.example/cdn-cgi/access/login/box.example?kid=abc&meta=eyJhbGciOi",
        "<!DOCTYPE html><title>Sign in</title>",
    )})

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1", "id": box})

    assert r.status_code == 502
    said = r.json()["detail"]
    assert "sent the request on to team.login.example" in said
    assert "request headers" in said
    assert "could not reach" not in said and "JSONDecodeError" not in said
    assert "kid=" not in said and "eyJ" not in said


def test_a_page_at_the_address_itself_is_not_called_unreachable(client, monkeypatch) -> None:
    box = _box(client)
    _proxy(monkeypatch, {"https://box.example/v1/models": ("https://box.example/v1/models", "<html>hello</html>")})

    r = client.post("/api/settings/llm/models",
                    json={"kind": "openai-compatible", "base_url": "https://box.example/v1", "id": box})

    assert r.status_code == 502
    said = r.json()["detail"]
    assert "answered, but not with a model list" in said
    assert "could not reach" not in said


# -- headers typed while an endpoint is being added ---------------------------


def _list(client, **more):
    return client.post("/api/settings/llm/models", json={
        "kind": "openai-compatible", "base_url": "https://box.example/v1", **more})


def test_an_endpoint_being_added_is_listed_with_the_headers_typed_for_it(client, monkeypatch) -> None:
    """A header could be stored only for an endpoint already saved, so a
    server behind a proxy could not be listed while it was being added, which
    is the moment the listing is for. Headers typed into the form travel with
    the request, as a typed key does."""
    sign_in(client)
    sent = _proxy(monkeypatch, {
        "https://box.example/v1/models": {"data": [{"id": "m"}]},
        "https://box.example/v1/chat/completions": {"choices": []},
    })

    r = _list(client, headers=ACCESS)

    assert r.status_code == 200, r.text
    assert r.json()["models"] == ["m"]
    assert len(sent) == 2
    assert all(s["cf-access-client-secret"] == "s3cret-value" for s in sent)


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        ({"Host": "elsewhere.example"}, "describes the request itself"),
        ({"X-Token": "one\r\nX-Smuggled: two"}, "one line"),
        ({"not a name": "v"}, "is not a header name"),
        ({f"X-{i}": "v" for i in range(headerstore.MAX_HEADERS + 1)}, f"at most {headerstore.MAX_HEADERS}"),
    ],
)
def test_a_typed_header_is_held_to_what_a_stored_one_is(client, monkeypatch, headers, reason) -> None:
    """Typed or stored, it ends up in the same request."""
    sign_in(client)
    sent = _proxy(monkeypatch, {"https://box.example/v1/models": {"data": []}})

    r = _list(client, headers=headers)

    assert r.status_code == 400
    assert reason in r.json()["detail"]
    assert "X-Smuggled" not in r.text  # the value is not repeated
    assert sent == []  # and nothing was asked


def test_a_typed_header_stands_in_for_the_stored_one_of_its_name_and_is_not_kept(client, monkeypatch) -> None:
    """So a replacement can be tried before it replaces one that works, as a
    typed key can. One name is one header however it is capitalised."""
    box = _box(client)
    sent = _proxy(monkeypatch, {"https://box.example/v1/models": {"data": []}})

    r = _list(client, id=box, headers={"cf-access-client-secret": "replacement"})

    # The proxy here knows the stored secret and no other, so it refuses this.
    assert r.status_code == 502
    assert sent[0]["cf-access-client-secret"] == "replacement"
    assert sent[0]["cf-access-client-id"] == "abc.access"

    # Asked again with nothing typed, the stored one is what goes.
    sent.clear()
    assert _list(client, id=box).status_code == 200
    assert sent[0]["cf-access-client-secret"] == "s3cret-value"
    listed = next(e for e in client.get("/api/settings").json()["endpoints"] if e["id"] == box)
    assert sorted(listed["headers"]) == sorted(ACCESS)
