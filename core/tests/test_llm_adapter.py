"""Unit tests for pipeline.llm_adapter.

Only the factory + error paths are tested here. Provider backends require network
access and API keys, so they're exercised via Phase 2 integration tests (separate,
opt-in), not in unit tests.
"""

from __future__ import annotations

import pytest

from blpl.core import llm_adapter as la


def test_get_adapter_rejects_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HDM_LLM_PROVIDER", raising=False)
    with pytest.raises(ValueError, match="unknown LLM provider"):
        la.get_adapter(provider="bogus")


def test_get_adapter_honours_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HDM_LLM_PROVIDER", "openai")
    monkeypatch.setenv("HDM_LLM_MODEL", "gpt-test")
    a = la.get_adapter()
    assert a.provider == "openai"
    assert a.model == "gpt-test"


def test_get_adapter_default_is_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HDM_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("HDM_LLM_MODEL", raising=False)
    a = la.get_adapter()
    assert a.provider == "anthropic"


# ---------------------------------------------------------------------------
# The OpenAI backend, against a provider that is played here
# ---------------------------------------------------------------------------


class _Refusal(Exception):
    """A provider's 400, shaped as the SDK shapes one: a status and a message."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


_OPENAI_SAYS_RENAMED = (
    "Error code: 400 - Unsupported parameter: 'max_tokens' is not supported with "
    "this model. Use 'max_completion_tokens' instead."
)
_LOCAL_SERVER_SAYS_UNKNOWN = (
    "Error code: 400 - [{'type': 'extra_forbidden', 'loc': ('body', "
    "'max_completion_tokens'), 'msg': 'Extra inputs are not permitted'}]"
)
_OPENAI_SAYS_NOT_STRICT = (
    "Error code: 400 - Invalid schema for response_format 'structured_output': In "
    "context=('properties', 'rows', 'items'), 'required' is required to be supplied "
    "and to be an array including every key in properties. Missing 'note'."
)


def _provider(monkeypatch: pytest.MonkeyPatch, refuse) -> list[dict]:
    """Stand in for the ``openai`` package, and record each request made.

    ``refuse`` is given a request's arguments and returns the message to refuse
    it with, or None to answer it.
    """
    import sys
    import types

    requests: list[dict] = []

    class _Completions:
        def create(self, **kwargs):
            requests.append(kwargs)
            said = refuse(kwargs)
            if said:
                raise _Refusal(said)
            message = types.SimpleNamespace(content='{"rows": [1]}')
            choice = types.SimpleNamespace(message=message, finish_reason="stop")
            return types.SimpleNamespace(choices=[choice], usage=None)

    class OpenAI:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=_Completions())

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=OpenAI))
    return requests


def _limits(requests: list[dict]) -> list[str]:
    """Which name each request carried its output limit under."""
    return [next(n for n in la._LIMIT_NAMES if n in r) for r in requests]


_SCHEMA = {"type": "object", "properties": {"rows": {"type": "array"}}}


def test_openai_itself_is_sent_the_limit_under_its_current_name(monkeypatch) -> None:
    """OpenAI's reasoning models refuse ``max_tokens`` outright, which failed a
    review panel's OpenAI member before it read a word. Asked of OpenAI itself,
    the limit goes under the name that replaced it, and only that name."""
    requests = _provider(monkeypatch, lambda r: _OPENAI_SAYS_RENAMED if "max_tokens" in r else None)

    got = la._OpenAIAdapter("gpt-test", api_key="k").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    assert _limits(requests) == ["max_completion_tokens"]
    assert requests[0]["max_completion_tokens"] == la._DEFAULT_MAX_TOKENS


def test_a_server_that_only_speaks_the_api_is_sent_the_old_name(monkeypatch) -> None:
    """A local server that knows no other name must not have its limit dropped."""
    requests = _provider(
        monkeypatch, lambda r: _LOCAL_SERVER_SAYS_UNKNOWN if "max_completion_tokens" in r else None
    )

    la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    assert _limits(requests) == ["max_tokens"]


def test_a_refused_limit_name_is_swapped_and_remembered(monkeypatch) -> None:
    """A gateway in front of an OpenAI reasoning model is not ``api.openai.com``
    and is sent the old name first. The refusal says which name it wants; the
    request is made again with it, and the next request starts there."""
    requests = _provider(monkeypatch, lambda r: _OPENAI_SAYS_RENAMED if "max_tokens" in r else None)
    adapter = la._OpenAIAdapter("m", api_key="k", base_url="https://gateway.example/v1")

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert _limits(requests) == ["max_tokens", "max_completion_tokens"]

    adapter.complete_json("s", "u", _SCHEMA)
    assert _limits(requests)[2:] == ["max_completion_tokens"]


def test_the_swap_goes_the_other_way_too(monkeypatch) -> None:
    """``OPENAI_BASE_URL`` can point the SDK at a local server with no base URL
    given here, so the first guess is the new name and the server knows only
    the old one."""
    requests = _provider(
        monkeypatch, lambda r: _LOCAL_SERVER_SAYS_UNKNOWN if "max_completion_tokens" in r else None
    )

    assert la._OpenAIAdapter("m").complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert _limits(requests) == ["max_completion_tokens", "max_tokens"]


def test_a_limit_that_is_too_large_is_not_a_reason_to_rename_it(monkeypatch) -> None:
    """The complaint names the parameter, but it is about the value. Under the
    other name it would be refused again, with a message about a parameter
    nobody sent."""
    too_large = "Error code: 400 - max_tokens is too large: 16384. This model supports at most 8192."
    requests = _provider(monkeypatch, lambda r: too_large)

    with pytest.raises(_Refusal, match="too large"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert _limits(requests) == ["max_tokens"]


def test_a_schema_refused_by_strict_mode_is_asked_again_without_it(monkeypatch) -> None:
    """A schema with an optional property is outside what strict mode takes.
    The refusal is about the request, so asking again the same way cannot
    help; asking without strict mode can."""
    def refuse(r):
        return _OPENAI_SAYS_NOT_STRICT if r["response_format"]["json_schema"]["strict"] else None

    requests = _provider(monkeypatch, refuse)
    adapter = la._OpenAIAdapter("gpt-test", api_key="k")

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert [r["response_format"]["json_schema"]["strict"] for r in requests] == [True, False]
    # The schema itself is sent both times, unchanged.
    assert all(r["response_format"]["json_schema"]["schema"] == _SCHEMA for r in requests)

    adapter.complete_json("s", "u", _SCHEMA)
    assert requests[2]["response_format"]["json_schema"]["strict"] is False


def test_both_refusals_in_a_row_still_end_in_an_answer(monkeypatch) -> None:
    def refuse(r):
        if "max_tokens" in r:
            return _OPENAI_SAYS_RENAMED
        if r["response_format"]["json_schema"]["strict"]:
            return _OPENAI_SAYS_NOT_STRICT
        return None

    requests = _provider(monkeypatch, refuse)

    got = la._OpenAIAdapter("m", api_key="k", base_url="https://gateway.example/v1").complete_json(
        "s", "u", _SCHEMA
    )
    assert got == {"rows": [1]}
    assert len(requests) == 3


def test_a_refusal_that_is_about_neither_is_raised_as_it_came(monkeypatch) -> None:
    """Out of credit, a bad key, a model that does not exist: none of these is
    a way of asking, and none is asked twice."""
    for said, status in (
        ("Error code: 402 - This request requires more credits, or fewer max_tokens.", 402),
        ("Error code: 400 - The model `nope` does not exist", 400),
    ):
        import sys
        import types

        requests: list[dict] = []

        class _Completions:
            def create(self, **kwargs):
                requests.append(kwargs)
                raise _Refusal(said, status)

        class OpenAI:
            def __init__(self, **kwargs):
                self.chat = types.SimpleNamespace(completions=_Completions())

        monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=OpenAI))
        with pytest.raises(_Refusal):
            la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
        assert len(requests) == 1, said
