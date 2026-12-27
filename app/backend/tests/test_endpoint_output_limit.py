"""How much reply an endpoint gives, told to the run that asks it.

An endpoint can state the most tokens its model writes in one reply, and the
chat has asked for that much since it could. A pipeline run was never told:
every structured request asked for 16,384 whatever the endpoint said, and a
review panel's member that thinks before it writes spent all of it thinking,
three times, and reviewed nothing.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import llm_resolver  # noqa: E402
from app.appconfig import AppConfig, Endpoint  # noqa: E402

from conftest import (  # noqa: E402
    enqueue_only, give_endpoint, init_body, key_url, put_llm, queued_env, sign_in,
)


def test_an_endpoint_resolved_for_a_task_keeps_what_it_was_said_to_give() -> None:
    cfg = AppConfig(
        endpoints={
            "thinks": Endpoint(name="thinks", kind="openai", model="g", max_output_tokens=64_000),
            "plain": Endpoint(name="plain", kind="openai", model="g"),
        },
        tasks={"default": ["thinks", "plain"]},
    )

    thinks, plain = llm_resolver.resolve_chain(cfg, {"thinks", "plain"})

    assert thinks.max_output_tokens == 64_000
    assert plain.max_output_tokens is None


def _two_endpoints(client) -> None:
    """A signed-in user with two keyed endpoints, one of which states how much
    reply it gives."""
    sign_in(client)
    give_endpoint(name="plain", kind="openai", model="g")
    give_endpoint(
        name="thinks", kind="openai", model="g", max_output_tokens=64_000,
        tasks={"stage1": ["thinks", "plain"], "review_panel": ["thinks", "plain"]},
    )
    for name in ("plain", "thinks"):
        client.put(key_url(name), json={"value": f"sk-{name}"})


def test_a_run_is_told_how_much_reply_each_endpoint_gives(client) -> None:
    _two_endpoints(client)
    client.post("/api/projects/init", json=init_body("scratch"))

    enqueue_only(client, "/api/projects/scratch/stages/stage1")
    chain = json.loads(queued_env("scratch")["HDM_LLM_CHAIN"])

    assert [c["endpoint"] for c in chain] == ["thinks", "plain"]
    assert chain[0]["max_output_tokens"] == 64_000
    # An endpoint that states none says nothing about it at all, and is asked
    # as it always was.
    assert "max_output_tokens" not in chain[1]


def test_a_run_of_several_stages_is_told_for_each_stages_endpoints(client) -> None:
    _two_endpoints(client)
    client.post("/api/projects/init", json=init_body("scratch"))

    enqueue_only(client, "/api/projects/scratch/pipeline?from_stage=stage0&to_stage=stage8")
    chains = json.loads(queued_env("scratch")["HDM_LLM_CHAINS"])

    assert chains["stage1"][0]["max_output_tokens"] == 64_000


def test_the_limit_saved_in_settings_is_the_one_a_run_is_told(client) -> None:
    """Through the request the settings screen makes, and back out of it."""
    _two_endpoints(client)
    shown = client.get("/api/settings").json()["endpoints"]
    for e in shown:
        if e["name"] == "plain":
            e["max_output_tokens"] = 40_000
    assert put_llm(client, {"endpoints": shown}).status_code == 200

    limits = {e["name"]: e["max_output_tokens"] for e in client.get("/api/settings").json()["endpoints"]}
    assert limits == {"plain": 40_000, "thinks": 64_000}

    client.post("/api/projects/init", json=init_body("scratch"))
    enqueue_only(client, "/api/projects/scratch/stages/stage1")
    chain = json.loads(queued_env("scratch")["HDM_LLM_CHAIN"])
    assert [c.get("max_output_tokens") for c in chain] == [64_000, 40_000]


@pytest.mark.parametrize("nonsense", [0, -1])
def test_a_limit_that_is_no_amount_is_refused_when_it_is_saved(client, nonsense) -> None:
    """Stored, it would be handed to every run and ignored there, and the
    screen would go on showing it as the endpoint's limit."""
    _two_endpoints(client)
    shown = client.get("/api/settings").json()["endpoints"]
    shown[0]["max_output_tokens"] = nonsense

    refused = put_llm(client, {"endpoints": shown})

    assert refused.status_code in (400, 422)
    assert "max_output_tokens" in refused.text
