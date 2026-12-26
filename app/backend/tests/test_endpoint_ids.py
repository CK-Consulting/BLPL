"""An endpoint is its id; its name is what a person calls it.

The name was the identity once: a task route was a list of names, a key was
filed under the name and sealed with it, and the API took it in its paths.
Renaming an endpoint therefore lost its key and emptied every route to it,
without a word, and two names that differed only in punctuation read their
keys from one variable.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import appconfig, keystore, llm_resolver, llmconfig, vault
from app.models import EndpointHeader, LlmEndpoint, LlmTaskRoute, ProviderKey

KEY = b"k" * 32
A, B, C = (llmconfig.new_id() for _ in range(3))


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    # Everything filed under an endpoint's id, which removing one clears.
    for table in (LlmEndpoint, LlmTaskRoute, ProviderKey, EndpointHeader):
        table.__table__.create(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


class _User:
    def __init__(self, user_id: int = 1) -> None:
        self.id = user_id


def _ep(endpoint_id: str, name: str, **kw) -> appconfig.Endpoint:
    return appconfig.Endpoint(name=name, kind=kw.pop("kind", "anthropic"), model="m",
                              id=endpoint_id, **kw)


def _cfg(tasks: dict | None = None, **named: str) -> appconfig.AppConfig:
    """``_cfg(work=A, home=B)``: endpoints by name, keyed by their ids."""
    endpoints = {i: _ep(i, n) for n, i in named.items()}
    return appconfig.AppConfig(endpoints=endpoints,
                               tasks=tasks or {"default": list(endpoints)})


def test_a_config_is_keyed_by_id_and_carries_the_name_for_people(session) -> None:
    llmconfig.save(session, _User(), _cfg(work=A, home=B, tasks={"default": [B, A]}))
    cfg = llmconfig.load(session, _User())
    assert set(cfg.endpoints) == {A, B}
    assert cfg.endpoints[A].name == "work" and cfg.endpoints[A].id == A
    assert cfg.tasks == {"default": [B, A]}
    assert cfg.labels(cfg.chain_for("default")) == ["home", "work"]
    # An id that is not one of these endpoints is shown as it is.
    assert cfg.label("gone") == "gone"


def test_renaming_an_endpoint_keeps_its_key_and_every_route_to_it(session) -> None:
    """The failure this change exists for. A rename was a delete and an
    insert: the key stayed filed under the old name, where nothing looked
    again, and project routes named an endpoint that no longer existed."""
    user = _User()
    llmconfig.save(session, user, _cfg(work=A, home=B, tasks={"default": [A, B]}))
    keystore.put(session, KEY, user, A, "sk-work")
    llmconfig.save_project_overrides(session, user, 7, {"stage1": [A]})
    row_id = session.scalar(select(LlmEndpoint.id).where(LlmEndpoint.uid == A))

    llmconfig.save(session, user, _cfg(office=A, home=B, tasks={"default": [A, B]}))

    cfg = llmconfig.load(session, user, 7)
    assert cfg.endpoints[A].name == "office"
    # The same row, not a new one that happens to carry the id.
    assert session.scalar(select(LlmEndpoint.id).where(LlmEndpoint.uid == A)) == row_id
    assert keystore.get(session, KEY, user, A) == "sk-work"
    assert cfg.tasks == {"default": [A, B], "stage1": [A]}
    chain = llm_resolver.resolve_chain(cfg, keystore.endpoints_with_keys(session, user), "stage1")
    assert [(rp.id, rp.name) for rp in chain] == [(A, "office")]


def test_deleting_an_endpoint_takes_its_key_and_its_place_in_project_routes(session) -> None:
    """Project routes are not part of what the settings screen saves, so a
    deleted endpoint used to stay in them as a name that resolved to nothing,
    and its key stayed in the table with no endpoint to belong to."""
    user = _User()
    llmconfig.save(session, user, _cfg(work=A, home=B, spare=C, tasks={"default": [A]}))
    for endpoint_id in (A, B):
        keystore.put(session, KEY, user, endpoint_id, "sk")
    llmconfig.save_project_overrides(session, user, 7, {"stage1": [B, A], "chat": [B]})

    llmconfig.save(session, user, _cfg(work=A, spare=C, tasks={"default": [A]}))

    assert keystore.endpoints_with_keys(session, user) == {A}
    # stage1 keeps what is left of its chain; chat had only the deleted
    # endpoint, and with no route of its own it falls back to the default.
    assert llmconfig.project_overrides(session, user, 7) == {"stage1": [A]}


def test_a_name_can_pass_from_one_endpoint_to_another_in_one_save(session) -> None:
    """Names are unique per user in the database, and rows are written in an
    order the session chooses. Swapping two names, or deleting "local" and
    adding a new "local", must not trip over the name it is about to free."""
    user = _User()
    llmconfig.save(session, user, _cfg(work=A, home=B))

    llmconfig.save(session, user, _cfg(home=A, work=B))
    cfg = llmconfig.load(session, user)
    assert (cfg.endpoints[A].name, cfg.endpoints[B].name) == ("home", "work")

    llmconfig.save(session, user, _cfg(home=A, work=C))  # B deleted, C takes its name
    cfg = llmconfig.load(session, user)
    assert {i: ep.name for i, ep in cfg.endpoints.items()} == {A: "home", C: "work"}


def test_two_endpoints_cannot_share_a_name_and_an_endpoint_must_have_one(session) -> None:
    with pytest.raises(ValueError, match="both named 'work'"):
        llmconfig.save(session, _User(), appconfig.AppConfig(
            endpoints={A: _ep(A, "work"), B: _ep(B, "work")}, tasks={"default": [A]}))
    for bad in ("", "   ", " work", "work ", "x" * 129):
        with pytest.raises(ValueError, match="name"):
            llmconfig.save(session, _User(), appconfig.AppConfig(
                endpoints={A: _ep(A, bad)}, tasks={"default": [A]}))
    assert llmconfig.load(session, _User()).endpoints == {}


def test_a_new_endpoints_id_is_a_uuid_and_cannot_be_someone_elses(session) -> None:
    """A client names a new endpoint's id so the chains in the same request
    can refer to it. That id is held to one spelling, and one that already
    belongs to another person's endpoint is refused without saying whose."""
    llmconfig.save(session, _User(1), _cfg(work=A))
    with pytest.raises(ValueError, match="already in use"):
        llmconfig.save(session, _User(2), _cfg(mine=A))
    for bad in ("work", A.upper(), A.replace("-", ""), "{" + A + "}"):
        with pytest.raises(ValueError, match="not an endpoint id"):
            llmconfig.save(session, _User(2), _cfg(mine=bad))
    assert llmconfig.load(session, _User(2)).endpoints == {}
    assert llmconfig.load(session, _User(1)).endpoints[A].name == "work"
    assert llmconfig.is_endpoint_id(A) and not llmconfig.is_endpoint_id(None)


def test_each_endpoint_reads_its_key_from_a_variable_no_other_has() -> None:
    """Named after the endpoint's name, "my-ep", "my.ep" and "MY_EP" were one
    variable, so three endpoints shared whichever key was written last, and a
    name with a space in it was not a variable name at all."""
    ids = [llmconfig.new_id() for _ in range(3)]
    cfg = appconfig.AppConfig(
        endpoints={i: _ep(i, n) for i, n in zip(ids, ("my-ep", "my.ep", "my ep"))},
        tasks={"default": ids})
    chain = llm_resolver.resolve_chain(cfg, set(ids))
    names = [rp.key_env for rp in chain]
    assert len(set(names)) == 3
    for name in names:
        assert name.startswith("BLPL_LLM_KEY__") and name.replace("_", "").isalnum()
    # Stable: the same endpoint always reads the same variable.
    assert names[0] == llm_resolver.key_env_var(ids[0])


def test_a_message_about_a_route_names_endpoints_the_way_their_owner_does() -> None:
    cfg = appconfig.AppConfig(endpoints={A: _ep(A, "work"), B: _ep(B, "home", vision=False)},
                              tasks={"default": [A], "vision": [B]})
    with pytest.raises(llm_resolver.NoUsableProvider) as refused:
        llm_resolver.resolve_primary(cfg, {B}, "default")
    assert "['work']" in str(refused.value) and "['home']" in str(refused.value)
    assert A not in str(refused.value) and B not in str(refused.value)
    (warning,) = cfg.warnings()
    assert "home" in warning and B not in warning


def test_a_key_stored_under_a_name_still_opens_and_is_resealed_to_the_id(session) -> None:
    """Keys stored while the name was the identity are sealed with the name as
    their associated data, and only their owner's master key can re-seal
    them. The migration files them under the id and records the name; they
    open as they are, and storing the key again binds it to the id."""
    user = _User()
    llmconfig.save(session, user, _cfg(work=A))
    nonce, ciphertext = vault.encrypt_secret(KEY, "work", "sk-old")
    session.add(ProviderKey(user_id=1, endpoint=A, sealed_as="work",
                            nonce=nonce, ciphertext=ciphertext))
    session.flush()

    assert keystore.get(session, KEY, user, A) == "sk-old"
    # Renamed, it still opens: the name it was sealed as is on the key's row.
    llmconfig.save(session, user, _cfg(office=A))
    assert keystore.get(session, KEY, user, A) == "sk-old"

    keystore.put(session, KEY, user, A, "sk-new")
    session.flush()
    row = session.scalar(select(ProviderKey).where(ProviderKey.endpoint == A))
    assert row.sealed_as is None
    assert vault.decrypt_secret(KEY, A, row.nonce, row.ciphertext) == "sk-new"
    assert keystore.get(session, KEY, user, A) == "sk-new"
