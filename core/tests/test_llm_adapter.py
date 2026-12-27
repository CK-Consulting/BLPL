"""Unit tests for pipeline.llm_adapter.

Only the factory + error paths are tested here. Provider backends require network
access and API keys, so they're exercised via Phase 2 integration tests (separate,
opt-in), not in unit tests.
"""

from __future__ import annotations

import json

import pytest

from blpl.core import limits
from blpl.core import llm_adapter as la


@pytest.fixture(autouse=True)
def _no_server_states_its_limits(monkeypatch):
    """An adapter asks a server with an address of its own how much it reads
    and writes. No test here has a server to ask; the ones about how much reply
    is asked for say what theirs answers."""
    monkeypatch.setattr(limits, "describe", lambda *a, **kw: (None, None))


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


class _Stream:
    """A streamed reply: chunks to iterate, and whether it was hung up on.

    A stream that has been closed fails the read that was waiting on it, as a
    closed connection does. ``held_open`` is the server that keeps the
    connection alive after its chunks and sends no more of them: the read
    waits, and only a hanging up ends it.
    """

    def __init__(self, chunks, *, held_open: bool = False) -> None:
        import threading

        self._chunks = chunks
        self._held_open = held_open
        self._hung_up = threading.Event()
        self.closed = False

    def __iter__(self):
        for chunk in self._chunks:
            if self.closed:
                raise ConnectionError("the connection was closed")
            yield chunk
        if self._held_open:
            self._hung_up.wait(10)
            raise ConnectionError("the connection was closed")

    def close(self) -> None:
        self.closed = True
        self._hung_up.set()


def _chunk(content=None, *, finish=None, usage=None, reasoning=None):
    """One chunk of a streamed reply, in the shape the SDK gives it."""
    import types

    if content is None and finish is None and reasoning is None:
        # The chunk that carries the usage has no choices at all.
        return types.SimpleNamespace(choices=[], usage=usage)
    delta = types.SimpleNamespace(content=content, reasoning_content=reasoning)
    choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=usage)


def _answer():
    """``{"rows": [1]}``, arriving in pieces as a reply does."""
    return [_chunk('{"ro'), _chunk('ws": '), _chunk("[1]}", finish="stop")]


def _as_a_whole(chunks):
    """The same reply as it comes when it is not streamed: one object."""
    import types

    choices = [c for chunk in chunks for c in chunk.choices]
    message = types.SimpleNamespace(content="".join(c.delta.content or "" for c in choices))
    finish = next((c.finish_reason for c in choices if c.finish_reason), None)
    usage = next((chunk.usage for chunk in chunks if chunk.usage is not None), None)
    choice = types.SimpleNamespace(message=message, finish_reason=finish)
    return types.SimpleNamespace(choices=[choice], usage=usage)


def _provider(monkeypatch: pytest.MonkeyPatch, refuse, reply=_answer) -> list[dict]:
    """Stand in for the ``openai`` package, and record each request made.

    ``refuse`` is given a request's arguments and returns the message to refuse
    it with, or None to answer it. ``reply`` makes the chunks of an answer, or
    the stream itself; a request that does not ask for a stream is given the
    same answer whole. The streams handed out are kept on the returned list as
    ``.streams``, and the arguments each client was built with as ``.clients``.
    """
    import sys
    import types

    class _Requests(list):
        streams: list[_Stream]
        clients: list[dict]

    requests = _Requests()
    requests.streams = []
    requests.clients = []

    class _Completions:
        def create(self, **kwargs):
            requests.append(kwargs)
            said = refuse(kwargs)
            if said:
                raise _Refusal(said)
            made = reply()
            if not kwargs.get("stream"):
                return _as_a_whole(made)
            stream = made if isinstance(made, _Stream) else _Stream(made)
            requests.streams.append(stream)
            return stream

    class OpenAI:
        def __init__(self, **kwargs):
            requests.clients.append(kwargs)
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
    # Asked once more, for the amount the refusal named, and under the same name.
    assert _limits(requests) == ["max_tokens", "max_tokens"]
    assert _asked(requests) == [16_384, 8_192]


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


# ---------------------------------------------------------------------------
# The reply is read as it is written
# ---------------------------------------------------------------------------


def test_a_reply_is_asked_for_as_a_stream_and_put_together(monkeypatch) -> None:
    """The answer is the content, in order. A reasoning model's thinking and
    the chunk that carries the usage arrive in the same stream and are not
    part of it."""
    def reply():
        return [
            _chunk(reasoning="Let me look at the rows."),
            _chunk('{"ro'),
            _chunk('ws": '),
            _chunk("[1]}", finish="stop"),
            _chunk(usage={"completion_tokens": 9}),
        ]

    requests = _provider(monkeypatch, lambda r: None, reply)

    got = la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    assert requests[0]["stream"] is True
    assert requests[0]["stream_options"] == {"include_usage": True}
    assert requests.streams[0].closed


def test_the_wait_is_for_silence_and_not_for_the_whole_answer(monkeypatch) -> None:
    """A review panel's local member read its evidence in three minutes and was
    still thinking when ten minutes ran out, three times over. The ten minutes
    are still what the client is built with. Asked for a stream, they bound
    one silence, and the whole reply has the longer limit to itself."""
    requests = _provider(monkeypatch, lambda r: None)

    got = la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    assert requests[0]["stream"] is True
    assert requests.clients[0]["timeout"] == la._SILENCE_S == 600
    assert la._REPLY_DEADLINE_S == 5400


def _deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the whole-reply limit a twentieth of a second."""
    monkeypatch.setattr(la, "_REPLY_DEADLINE_S", 0.05)


def test_a_reply_that_does_not_end_is_stopped_and_hung_up_on(monkeypatch) -> None:
    """Steady output is waited for, but not for ever. Past the deadline the
    connection is closed, so the server stops too, and the error says how far
    the reply had got."""
    import itertools

    requests = _provider(monkeypatch, lambda r: None, lambda: (_chunk("x") for _ in itertools.count()))
    _deadline(monkeypatch)

    with pytest.raises(TimeoutError, match=r"had not finished its reply after \S+ minutes, with \d+ char"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert len(requests) == 1  # a deadline is not a reason to ask again
    assert requests.streams[0].closed


def test_a_stream_held_open_with_no_chunk_coming_is_hung_up_on_too(monkeypatch) -> None:
    """A server can keep a connection alive with comments and send no chunk.
    Bytes arrive, so the silence limit does not trip; nothing is handed over,
    so nothing that waits for the next chunk ever runs. The deadline has to
    end that from outside the read."""
    requests = _provider(
        monkeypatch, lambda r: None, lambda: _Stream([_chunk('{"ro')], held_open=True)
    )
    _deadline(monkeypatch)

    with pytest.raises(TimeoutError, match="with 4 characters of it written"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert len(requests) == 1
    assert requests.streams[0].closed


def test_a_reply_that_was_whole_is_kept_when_the_server_never_hangs_up(monkeypatch) -> None:
    """The answer arrived with its finish reason, and then the connection was
    left open. Hanging up on that is not a reason to throw the answer away."""
    requests = _provider(monkeypatch, lambda r: None, lambda: _Stream(_answer(), held_open=True))
    _deadline(monkeypatch)

    got = la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    assert requests.streams[0].closed


def test_a_budget_spent_on_reasoning_is_still_said_to_be_that(monkeypatch) -> None:
    """A streamed reply carries its usage only when asked to. Without it, a
    model that thought its whole budget away reads as one that said nothing."""
    import types

    def reply():
        details = types.SimpleNamespace(reasoning_tokens=16384)
        usage = types.SimpleNamespace(completion_tokens=16384, completion_tokens_details=details)
        return [_chunk(reasoning="…"), _chunk(finish="length"), _chunk(usage=usage)]

    requests = _provider(monkeypatch, lambda r: None, reply)

    with pytest.raises(RuntimeError, match="16384 of 16384 completion tokens went to reasoning"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert len(requests) == la._JSON_ATTEMPTS


def test_thinking_that_the_usage_does_not_count_is_counted_from_the_stream(monkeypatch) -> None:
    """A local server streamed 16,384 tokens of its model's thinking, no
    answer, and a usage with no reasoning in it. What arrived says where the
    budget went even when the count does not."""
    import types

    def reply():
        usage = types.SimpleNamespace(completion_tokens=3, completion_tokens_details=None)
        return [
            _chunk(reasoning="Which pin "),
            _chunk(reasoning="is EN?"),
            _chunk(reasoning=" Hmm.", finish="length"),
            _chunk(usage=usage),
        ]

    _provider(monkeypatch, lambda r: None, reply)

    with pytest.raises(RuntimeError, match="21 characters of reasoning arrived and no answer"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)


def test_a_server_that_does_not_know_stream_options_is_asked_without_it(monkeypatch) -> None:
    said = (
        "Error code: 400 - [{'type': 'extra_forbidden', 'loc': ('body', "
        "'stream_options'), 'msg': 'Extra inputs are not permitted'}]"
    )
    requests = _provider(monkeypatch, lambda r: said if "stream_options" in r else None)
    adapter = la._OpenAIAdapter("m", base_url="http://box:8000/v1")

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert ["stream_options" in r for r in requests] == [True, False]
    assert all(r["stream"] is True for r in requests)

    adapter.complete_json("s", "u", _SCHEMA)
    assert "stream_options" not in requests[2]


# ---------------------------------------------------------------------------
# The shape of the reply is said in the prompt too
# ---------------------------------------------------------------------------


def test_a_server_that_only_speaks_the_api_is_told_the_shape_in_words(monkeypatch) -> None:
    """``response_format`` is advisory on such a server. A local one took the
    field and answered a review in Markdown; asked again for JSON, it wrote
    JSON with keys of its own, because the model had never seen the schema."""
    requests = _provider(monkeypatch, lambda r: None)

    la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("Review it.", "u", _SCHEMA)

    system, user = requests[0]["messages"]
    assert system["role"] == "system"
    assert system["content"].startswith("Review it.\n\n")
    assert json.dumps(_SCHEMA) in system["content"]
    assert user == {"role": "user", "content": "u"}
    # And still in the request, for the servers that do enforce it.
    assert requests[0]["response_format"]["json_schema"]["schema"] == _SCHEMA


def test_openai_itself_enforces_the_schema_and_is_not_told_it_twice(monkeypatch) -> None:
    requests = _provider(monkeypatch, lambda r: None)

    la._OpenAIAdapter("m").complete_json("Review it.", "u", _SCHEMA)

    assert requests[0]["messages"][0] == {"role": "system", "content": "Review it."}


def test_the_shape_is_said_once_however_often_the_request_is_made(monkeypatch) -> None:
    """The re-ask after an unusable reply adds its own sentence at the end. The
    system message it follows is the one already sent, so a server that keeps
    what it has read does not read the prompt again."""
    replies = iter([[_chunk("## Findings", finish="stop")], _answer()])
    requests = _provider(monkeypatch, lambda r: None, lambda: next(replies))

    got = la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    first, second = (r["messages"] for r in requests)
    assert second[:2] == first
    assert second[0]["content"].count(json.dumps(_SCHEMA)) == 1
    assert len(second) == 3 and "could not be parsed as JSON" in second[2]["content"]


def test_a_reply_that_is_thrown_away_is_said_to_be_and_why(monkeypatch, capsys) -> None:
    """An unusable reply was asked for again without a word, and what was
    wrong with it was kept only for the error raised if every attempt failed.
    A local model spent 29 minutes on a reply that was thrown away, and the
    run's log was as silent for the 29 after it: the only sign of the second
    request was the model's own server reading the same prompt again."""
    long_reply = "## Findings\n" + "- U1 has no decoupling\n" * 20 + "That is the review."
    replies = iter([[_chunk(long_reply, finish="stop")], _answer()])
    _provider(monkeypatch, lambda r: None, lambda: next(replies))

    la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    said = capsys.readouterr().err
    assert "m: attempt 1: reply was not JSON" in said
    # How it starts, how it ends and how long it was: a reply that is JSON and
    # then a sentence fails at its end, and a report in Markdown at its start.
    assert "it begins '## Findings" in said
    assert "ends " in said and "That is the review.'" in said
    assert f"{len(long_reply)} characters" in said
    assert "asking again (2 of 3)" in said


def test_a_reply_that_is_used_is_not_remarked_on(monkeypatch, capsys) -> None:
    _provider(monkeypatch, lambda r: None)
    la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert capsys.readouterr().err == ""


def test_the_last_attempt_is_reported_by_the_error_and_not_twice(monkeypatch, capsys) -> None:
    """Nothing is asked again after it, so there is nothing to announce."""
    _provider(monkeypatch, lambda r: None, lambda: [_chunk("## Findings", finish="stop")])

    with pytest.raises(RuntimeError, match="no usable JSON in 3 attempts.*attempt 3"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)

    said = capsys.readouterr().err
    assert said.count("asking again") == 2 and "attempt 3" not in said


# ---------------------------------------------------------------------------
# A provider that will not stream
# ---------------------------------------------------------------------------

_OPENAI_SAYS_NOT_VERIFIED = (
    "Error code: 400 - {'error': {'message': 'Your organization must be verified to "
    "stream this model. Please go to: https://platform.openai.com/settings/organization/"
    "general and click on Verify Organization. If you just verified, it can take up to 15 "
    "minutes for access to propagate.', 'type': 'invalid_request_error', 'param': "
    "'stream', 'code': 'unsupported_value'}}"
)


def test_a_provider_that_will_not_stream_is_asked_for_the_reply_whole(monkeypatch) -> None:
    """OpenAI does not stream some of its reasoning models to an organisation it
    has not verified, and answers the same request whole. Asking for a stream
    must not cost a reviewer that used to answer."""
    requests = _provider(monkeypatch, lambda r: _OPENAI_SAYS_NOT_VERIFIED if r.get("stream") else None)
    adapter = la._OpenAIAdapter("gpt-reasoning")

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert [r.get("stream") for r in requests] == [True, None]
    # ``stream_options`` is refused without ``stream``, so it goes too.
    assert "stream_options" not in requests[1]
    assert requests.streams == []

    adapter.complete_json("s", "u", _SCHEMA)
    assert "stream" not in requests[2]  # learned once


def test_a_whole_reply_that_is_empty_still_says_why(monkeypatch) -> None:
    """The reason a reply had nothing in it is read off a whole reply as it is
    off a streamed one."""
    import types

    def reply():
        details = types.SimpleNamespace(reasoning_tokens=16384)
        usage = types.SimpleNamespace(completion_tokens=16384, completion_tokens_details=details)
        return [_chunk(finish="length"), _chunk(usage=usage)]

    _provider(monkeypatch, lambda r: _OPENAI_SAYS_NOT_VERIFIED if r.get("stream") else None, reply)

    with pytest.raises(RuntimeError, match="16384 of 16384 completion tokens went to reasoning"):
        la._OpenAIAdapter("gpt-reasoning").complete_json("s", "u", _SCHEMA)


def test_an_error_that_mentions_upstream_is_not_a_refusal_to_stream(monkeypatch) -> None:
    said = "Error code: 400 - the upstream provider rejected the request"
    requests = _provider(monkeypatch, lambda r: said)

    with pytest.raises(_Refusal, match="upstream provider"):
        la._OpenAIAdapter("m", base_url="http://box:8000/v1").complete_json("s", "u", _SCHEMA)
    assert len(requests) == 1


# ---------------------------------------------------------------------------
# What a provider said beside its message
# ---------------------------------------------------------------------------


class _Refused(Exception):
    """A refusal as the client library raises it: the provider's message is the
    exception's text, and the rest of the error body is kept on ``body``."""

    def __init__(self, message: str, body: object) -> None:
        super().__init__(message)
        self.body = body


_OPENROUTER_SAYS_NO_CREDIT = (
    "Error code: 402 - This request requires more credits, or fewer max_tokens. "
    "You requested up to 16384 tokens, but can only afford 5333. To increase, "
    "visit https://openrouter.ai/settings/credits and upgrade to a paid account"
)
_OPENROUTER_HINT = (
    "Lower max_tokens or the prompt size, or add credits at "
    "https://openrouter.ai/settings/credits."
)


def _refused_for_one_request() -> _Refused:
    return _Refused(
        _OPENROUTER_SAYS_NO_CREDIT,
        {
            "code": 402,
            "message": _OPENROUTER_SAYS_NO_CREDIT.split(" - ", 1)[1],
            "metadata": {
                "reason": "weight_exceeds_budget",
                "limit_source": "openrouter_credits",
                "remedy_hint": _OPENROUTER_HINT,
            },
        },
    )


def test_a_refusal_says_which_limit_refused_it() -> None:
    """The message reads the same for an empty account and for one request
    priced above what the account may have in flight. The field beside it is
    what tells them apart, and it was being dropped."""
    text = la.error_text(_refused_for_one_request())

    # The words that name the limit come first, so a summary that keeps only
    # the start of the line still has them.
    assert text.startswith(
        "_Refused (reason=weight_exceeds_budget, limit_source=openrouter_credits): "
        "Error code: 402 - This request requires more credits"
    )
    assert text.endswith(f"[remedy_hint: {_OPENROUTER_HINT}]")


def test_the_whole_error_body_is_read_as_well_as_the_error_inside_it() -> None:
    inner = _refused_for_one_request().body
    assert "limit_source=openrouter_credits" in la.error_text(
        _Refused("Error code: 402 - no", {"error": inner})
    )


@pytest.mark.parametrize(
    "body",
    [
        None,
        "upstream said no",
        {"code": 400, "message": "no"},
        {"code": 400, "message": "no", "metadata": None},
        {"code": 400, "message": "no", "metadata": {}},
        {"code": 400, "message": "no", "metadata": {"reasons": ["a", "b"], "detail": {"x": 1}}},
    ],
)
def test_an_error_with_nothing_beside_its_message_reads_as_it_did(body) -> None:
    assert la.error_text(_Refused("Error code: 400 - no", body)) == "_Refused: Error code: 400 - no"
    assert la.error_text(RuntimeError("connection refused")) == "RuntimeError: connection refused"


def test_a_page_of_upstream_detail_is_cut_to_a_line() -> None:
    """A router forwards the upstream provider's own payload, which can be a
    page of HTML. One line of it is evidence; the page buries the message."""
    text = la.error_text(
        _Refused(
            "Error code: 502 - Provider returned error",
            {"metadata": {"provider_name": "Upstream", "raw": "<html>\n  gateway  timeout " * 200}},
        )
    )

    assert text.startswith("_Refused (provider_name=Upstream): Error code: 502")
    assert "\n" not in text
    assert text.endswith("…]") and len(text) < 420


# -- Headers an endpoint's requests carry beside its key ----------------------

# What an identity proxy in front of a model server asks of a program: its own
# credential, in two headers of its own naming, on every request.
_PROXY_SAYS_WHO = {"CF-Access-Client-Id": "abc.access", "CF-Access-Client-Secret": "s3cret-value"}


def test_an_endpoints_headers_ride_on_the_client_it_is_asked_through(monkeypatch) -> None:
    """A model server with no login of its own is put behind a proxy that has
    one, and the proxy answers only a request carrying its credential. A key
    alone goes out as ``Authorization: Bearer``, which is not what it reads."""
    requests = _provider(monkeypatch, lambda r: None)

    adapter = la.build_adapter(
        "openai-compatible", "m", base_url="https://box.example/v1", headers=_PROXY_SAYS_WHO
    )
    adapter.complete_json("s", "u", _SCHEMA)

    assert requests.clients[-1]["default_headers"] == _PROXY_SAYS_WHO
    # The server itself still wants no key, and the SDK still wants a value.
    assert requests.clients[-1]["api_key"] == "not-required"


def test_an_endpoint_with_no_headers_builds_its_client_as_it_did(monkeypatch) -> None:
    requests = _provider(monkeypatch, lambda r: None)

    la.build_adapter("openai", "gpt-test", api_key="k").complete_json("s", "u", _SCHEMA)

    assert "default_headers" not in requests.clients[-1]


def test_a_chain_entry_names_the_variable_its_headers_ride_in(monkeypatch) -> None:
    """Like its key: the values are in a variable of the entry's own, and the
    chain, which is logged and stored, only names it."""
    requests = _provider(monkeypatch, lambda r: None)
    monkeypatch.setenv("BLPL_LLM_HEADERS_SECRET__X", json.dumps(_PROXY_SAYS_WHO))
    monkeypatch.setenv(
        "HDM_LLM_CHAIN",
        json.dumps([{"provider": "openai-compatible", "model": "m",
                     "base_url": "https://box.example/v1",
                     "headers_env": "BLPL_LLM_HEADERS_SECRET__X"}]),
    )

    la.get_adapter().complete_json("s", "u", _SCHEMA)

    assert requests.clients[-1]["default_headers"] == _PROXY_SAYS_WHO


def test_an_entry_that_names_no_headers_has_none(monkeypatch) -> None:
    assert la.entry_headers({"provider": "openai"}) is None
    # Named, and the variable is not there: a chain read outside the run it
    # was made for. Nothing to send, and nothing to fail on.
    monkeypatch.delenv("BLPL_LLM_HEADERS_SECRET__GONE", raising=False)
    assert la.entry_headers({"headers_env": "BLPL_LLM_HEADERS_SECRET__GONE"}) is None


@pytest.mark.parametrize(
    "held",
    [
        "s3cret-value",                              # not JSON at all
        json.dumps(["CF-Access-Client-Secret", "s3cret-value"]),  # not an object
        json.dumps({"CF-Access-Client-Secret": {"is": "s3cret-value"}}),  # not text
        json.dumps({"": "s3cret-value"}),            # a header with no name
    ],
)
def test_headers_that_cannot_be_read_are_refused_without_being_repeated(monkeypatch, held) -> None:
    """Sending a request without them would be refused by the proxy a long way
    from the cause. The refusal here names the variable and never its content,
    which is a credential and would land in a run's log."""
    monkeypatch.setenv("BLPL_LLM_HEADERS_SECRET__X", held)

    with pytest.raises(ValueError) as refused:
        la.entry_headers({"headers_env": "BLPL_LLM_HEADERS_SECRET__X"})

    assert "BLPL_LLM_HEADERS_SECRET__X" in str(refused.value)
    assert "s3cret-value" not in str(refused.value)


def test_anthropic_and_ollama_clients_carry_the_headers_too(monkeypatch) -> None:
    """The proxy does not care which API the server behind it speaks."""
    import sys
    import types

    built: dict[str, dict] = {}

    class _Stop(Exception):
        pass

    def client_of(kind):
        def build(**kwargs):
            built[kind] = kwargs
            raise _Stop  # the request itself is not what is being checked
        return build

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=client_of("anthropic")))
    monkeypatch.setitem(sys.modules, "ollama", types.SimpleNamespace(Client=client_of("ollama")))

    for kind in ("anthropic", "ollama"):
        adapter = la.build_adapter(kind, "m", base_url="https://box.example", headers=_PROXY_SAYS_WHO)
        with pytest.raises(_Stop):
            adapter.complete_json("s", "u", _SCHEMA)

    assert built["anthropic"]["default_headers"] == _PROXY_SAYS_WHO
    assert built["ollama"]["headers"] == _PROXY_SAYS_WHO


# ---------------------------------------------------------------------------
# How much reply an endpoint is asked for
# ---------------------------------------------------------------------------

_USUAL = la._DEFAULT_MAX_TOKENS


def _asked(requests: list[dict]) -> list[int]:
    """The most tokens of reply each request asked for."""
    return [next(r[n] for n in la._LIMIT_NAMES if n in r) for r in requests]


def _cut():
    """A reply that ran out before it began: thinking, and then the limit."""
    return [_chunk(reasoning="…"), _chunk(finish="length")]


def _states(monkeypatch, window, output) -> list[tuple]:
    """A server that says this of its model. Returns what it was asked with."""
    asked: list[tuple] = []

    def describe(base_url, api_key, model, headers=None):
        asked.append((base_url, api_key, model, dict(headers or {})))
        return window, output

    monkeypatch.setattr(limits, "describe", describe)
    return asked


def test_an_endpoint_is_asked_for_as_much_as_its_owner_said_it_gives(monkeypatch) -> None:
    """Every endpoint was asked for 16,384, a figure sized for a bill of
    materials written by a model that did not think first. A reviewer that
    thinks spent all of it before its first word and was asked again for the
    same; asked for 40,000 it wrote the whole review."""
    requests = _provider(monkeypatch, lambda r: None)

    adapter = la.build_adapter("openai", "gpt-test", api_key="k", max_output_tokens=40_000)
    adapter.complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [40_000]


def test_a_chain_entry_says_how_much_its_endpoint_gives(monkeypatch) -> None:
    requests = _provider(monkeypatch, lambda r: None)
    monkeypatch.setenv(
        "HDM_LLM_CHAIN",
        json.dumps([{"provider": "openai", "model": "m", "max_output_tokens": 40_000}]),
    )

    la.get_adapter().complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [40_000]


@pytest.mark.parametrize("said", [None, 0, -5, "40000", True, 1.5])
def test_an_entry_that_states_no_usable_limit_has_none(said) -> None:
    """A chain is JSON that someone may have written by hand."""
    assert la.entry_output_limit({"provider": "openai", "max_output_tokens": said}) is None
    assert la.entry_output_limit({"provider": "openai"}) is None


def test_a_router_that_states_a_models_output_cap_is_asked_for_it(monkeypatch) -> None:
    """A router's listing says what the model behind it will write, and it is
    the only party that knows. It is asked once for the adapter's life, and
    the way the model will be: with the endpoint's key, through whatever
    stands in front of it."""
    asked = _states(monkeypatch, 1_048_576, 65_536)
    requests = _provider(monkeypatch, lambda r: None)
    adapter = la.build_adapter(
        "openai-compatible", "vendor/m", api_key="k",
        base_url="https://router.example/v1", headers=_PROXY_SAYS_WHO,
    )

    adapter.complete_json("s", "u", _SCHEMA)
    adapter.complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [65_536, 65_536]
    assert asked == [("https://router.example/v1", "k", "vendor/m", _PROXY_SAYS_WHO)]


def test_what_its_owner_said_beats_what_the_server_states(monkeypatch) -> None:
    _states(monkeypatch, 1_048_576, 65_536)
    requests = _provider(monkeypatch, lambda r: None)

    la.build_adapter(
        "openai-compatible", "m", base_url="https://router.example/v1", max_output_tokens=20_000
    ).complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [20_000]


def test_a_server_that_gives_its_window_as_its_cap_is_asked_for_the_usual(monkeypatch) -> None:
    """A local server listed 81,920 for both. That is its window said twice:
    asked for all of it, there is no room left for the question."""
    _states(monkeypatch, 81_920, 81_920)
    requests = _provider(monkeypatch, lambda r: None)

    la.build_adapter("openai-compatible", "m", base_url="http://box:8000/v1").complete_json(
        "s", "u", _SCHEMA)

    assert _asked(requests) == [_USUAL]


def test_a_hosted_provider_at_its_usual_address_is_not_asked_about_itself(monkeypatch) -> None:
    asked = _states(monkeypatch, 1_000, 1_000)
    requests = _provider(monkeypatch, lambda r: None)

    la.build_adapter("openai", "gpt-test", api_key="k").complete_json("s", "u", _SCHEMA)

    assert asked == [] and _asked(requests) == [_USUAL]


def test_a_server_that_cannot_be_asked_about_itself_is_still_sent_the_request(monkeypatch) -> None:
    def describe(*a, **kw):
        raise OSError("no route to host")

    monkeypatch.setattr(limits, "describe", describe)
    requests = _provider(monkeypatch, lambda r: None)

    got = la.build_adapter("openai-compatible", "m", base_url="http://box:8000/v1").complete_json(
        "s", "u", _SCHEMA)

    assert got == {"rows": [1]} and _asked(requests) == [_USUAL]


def test_a_reply_cut_before_it_could_be_used_is_asked_again_for_twice_as_much(
    monkeypatch, capsys
) -> None:
    """Asked again for the same amount, a model that thought its budget away
    thinks it away again: three attempts, three times the cost, nothing kept."""
    replies = iter([_cut(), _answer(), _answer()])
    requests = _provider(monkeypatch, lambda r: None, lambda: next(replies))
    adapter = la.build_adapter("openai", "gpt-test", api_key="k")

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert _asked(requests) == [_USUAL, 2 * _USUAL]
    assert f"asking again for up to {2 * _USUAL:,} tokens (2 of 3)" in capsys.readouterr().err

    # What it took is where the next request starts.
    adapter.complete_json("s", "u", _SCHEMA)
    assert _asked(requests)[2:] == [2 * _USUAL]


def test_a_reply_cut_part_way_through_its_answer_is_asked_again_for_more_too(monkeypatch) -> None:
    replies = iter([[_chunk('{"rows": [1, 2', finish="length")], _answer()])
    requests = _provider(monkeypatch, lambda r: None, lambda: next(replies))

    got = la.build_adapter("openai", "gpt-test", api_key="k").complete_json("s", "u", _SCHEMA)

    assert got == {"rows": [1]}
    assert _asked(requests) == [_USUAL, 2 * _USUAL]


def test_a_reply_that_was_whole_and_unusable_is_asked_again_for_the_same(monkeypatch) -> None:
    """It did not run out of room. It wrote something else."""
    replies = iter([[_chunk("## Findings", finish="stop")], _answer()])
    requests = _provider(monkeypatch, lambda r: None, lambda: next(replies))

    la.build_adapter("openai", "gpt-test", api_key="k").complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [_USUAL, _USUAL]


@pytest.mark.parametrize("by", ["its owner", "its server"])
def test_a_limit_that_was_stated_is_not_raised_when_a_reply_is_cut(monkeypatch, by) -> None:
    """Someone who knows said how much there is. More than that is a request
    the server refuses, or one whoever pays for it did not agree to."""
    requests = _provider(monkeypatch, lambda r: None, _cut)
    if by == "its owner":
        adapter = la.build_adapter("openai", "gpt-test", api_key="k", max_output_tokens=20_000)
    else:
        _states(monkeypatch, 200_000, 20_000)
        adapter = la.build_adapter("openai-compatible", "m", base_url="https://router.example/v1")

    with pytest.raises(RuntimeError, match="no usable JSON in 3 attempts"):
        adapter.complete_json("s", "u", _SCHEMA)

    assert _asked(requests) == [20_000, 20_000, 20_000]


def test_more_is_not_asked_for_than_the_window_has_room_for(monkeypatch) -> None:
    """A window is the question and the answer together. A server that does
    not refuse the sum writes until the window is full and stops part-way, and
    a slow one takes an hour to do it."""
    _states(monkeypatch, 30_000, None)
    requests = _provider(monkeypatch, lambda r: None, _cut)
    question = "x" * 28_000  # 10,000 tokens, at the 2.8 characters a pack is sized by

    with pytest.raises(RuntimeError):
        la.build_adapter("openai-compatible", "m", base_url="http://box:8000/v1").complete_json(
            "s", question, _SCHEMA)

    first, second, third = _asked(requests)
    assert first == _USUAL
    # Raised, to what the question leaves of the window and no further.
    assert _USUAL < second <= 30_000 - 10_000
    assert third == second


def test_no_less_is_asked_for_than_before_however_little_room_there_is(monkeypatch) -> None:
    """The room is an estimate, made to err towards too little. It decides how
    far past the usual amount to go, and never that a request which was being
    answered should now ask for less."""
    _states(monkeypatch, 20_000, None)
    requests = _provider(monkeypatch, lambda r: None, _cut)

    with pytest.raises(RuntimeError):
        la.build_adapter("openai-compatible", "m", base_url="http://box:8000/v1").complete_json(
            "s", "x" * 28_000, _SCHEMA)

    assert _asked(requests) == [_USUAL, _USUAL, _USUAL]


def test_a_stated_cap_is_asked_for_only_as_far_as_the_question_leaves_room(monkeypatch) -> None:
    """A model with 100,000 tokens of window and 64,000 of reply, asked a
    question past half its window and for the whole cap, is asked for more
    than it holds. Its server refuses a request it answered when every
    endpoint was asked for 16,384."""
    _states(monkeypatch, 100_000, 64_000)
    requests = _provider(monkeypatch, lambda r: None)
    adapter = la.build_adapter("openai-compatible", "m", base_url="https://router.example/v1")

    adapter.complete_json("s", "x" * 140_000, _SCHEMA)  # 50,000 tokens
    adapter.complete_json("s", "u", _SCHEMA)

    long_question, short_question = _asked(requests)
    assert _USUAL < long_question <= 100_000 - 50_000
    assert short_question == 64_000


def test_a_refusal_that_names_the_real_limit_is_asked_again_at_it(monkeypatch) -> None:
    """The provider is the only party that knows, and says so when it refuses.
    That is one more way of asking, and what it taught is kept."""
    def refuse(r):
        asked = _asked([r])[0]
        if asked > 32_000:
            return (f"Error code: 400 - max_tokens is too large: {asked}. This model supports "
                    f"at most 32000 completion tokens, whereas you provided {asked}.")
        return None

    requests = _provider(monkeypatch, refuse)
    adapter = la.build_adapter("openai", "gpt-test", api_key="k", max_output_tokens=40_000)

    assert adapter.complete_json("s", "u", _SCHEMA) == {"rows": [1]}
    assert _asked(requests) == [40_000, 32_000]

    adapter.complete_json("s", "u", _SCHEMA)
    assert _asked(requests)[2:] == [32_000]


def test_a_limit_is_not_raised_without_end(monkeypatch) -> None:
    """A server that takes any number and a model that never answers would be
    asked for twice as much on every attempt, for as long as the adapter lives."""
    requests = _provider(monkeypatch, lambda r: None, _cut)
    adapter = la.build_adapter("openai", "gpt-test", api_key="k")

    for _ in range(3):
        with pytest.raises(RuntimeError):
            adapter.complete_json("s", "u", _SCHEMA)

    assert _asked(requests)[:4] == [_USUAL, 2 * _USUAL, 4 * _USUAL, 8 * _USUAL]
    assert set(_asked(requests)[4:]) == {la._MOST_ON_ITS_OWN} == {8 * _USUAL}


def _anthropic(monkeypatch) -> list[dict]:
    """Stand in for the ``anthropic`` package, and record each request made."""
    import sys
    import types

    requests: list[dict] = []

    class _Messages:
        def create(self, **kwargs):
            requests.append(kwargs)
            block = types.SimpleNamespace(
                type="tool_use", name="emit_structured_output", input={"rows": [1]}
            )
            return types.SimpleNamespace(
                stop_reason="tool_use", content=[block],
                usage=types.SimpleNamespace(output_tokens=5),
            )

    class Anthropic:
        def __init__(self, **kwargs):
            self.messages = _Messages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Anthropic))
    return requests


def test_an_anthropic_endpoint_that_gives_less_is_asked_for_less(monkeypatch) -> None:
    """A model whose limit is 4,096 refuses a request for 16,384, every time."""
    requests = _anthropic(monkeypatch)

    la.build_adapter("anthropic", "m", api_key="k", max_output_tokens=4_096).complete_json(
        "s", "u", _SCHEMA)

    assert requests[0]["max_tokens"] == 4_096


def test_an_anthropic_endpoint_that_gives_more_is_asked_for_the_usual(monkeypatch) -> None:
    """Its reply is asked for whole, and the SDK refuses to wait for a whole
    reply of more than about 21,000 tokens. Until that reply is streamed, a
    larger limit is one this request cannot use."""
    requests = _anthropic(monkeypatch)

    la.build_adapter("anthropic", "m", api_key="k", max_output_tokens=64_000).complete_json(
        "s", "u", _SCHEMA)
    la.build_adapter("anthropic", "m", api_key="k").complete_json("s", "u", _SCHEMA)

    assert [r["max_tokens"] for r in requests] == [_USUAL, _USUAL]
