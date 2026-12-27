"""Pluggable LLM adapter for Stages 0 and 1.

Supported providers (pick via HDM_LLM_PROVIDER env or `get_adapter(provider=...)`):
    - "anthropic": uses the anthropic SDK with tool-use for JSON schema enforcement.
    - "openai":    uses the openai SDK with response_format json_schema.
    - "ollama":    uses the ollama SDK with the `format` parameter (structured outputs).

Each backend implements the same interface:
    complete_json(system: str, user: str, output_schema: dict, model: str | None) -> dict

Provider SDKs are imported lazily so they are only required when that provider is used.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from . import limits


class LLMAdapter(Protocol):
    provider: str
    model: str

    def complete_json(
        self, system: str, user: str, output_schema: dict, model: str | None = None
    ) -> dict:
        """Return a JSON object conforming to output_schema.

        Backends that support strict JSON schema must use it. Callers also re-validate
        the result against the same schema; schema enforcement here is a belt-and-suspenders
        guard, not a replacement for jsonschema validation.
        """
        ...


_DEFAULT_MODELS = {
    "anthropic": "claude-opus-5",
    "openai": "gpt-4o-2024-08-06",
    "ollama": "llama3.3",
}

# Structured BOM output runs ~250 tokens per component, so a 46-component board
# needs ~12k. The old 8192 cap silently truncated those responses.
#
# Where an endpoint starts when nothing says how much it gives, and not the
# limit on every endpoint, which it was: a model that thinks before it writes
# can spend this much before its first word. See ``_OpenAIAdapter._size``.
_DEFAULT_MAX_TOKENS = 16384

# How far a limit nobody stated is raised when replies keep being cut. Past
# the 128,000 that the largest hosted model asked so far said it gives, and
# a bound for the case nothing else bounds: a server that takes any number,
# in front of a model that never answers, is otherwise asked for twice as much
# on every attempt for as long as the adapter lives.
_MOST_ON_ITS_OWN = 8 * _DEFAULT_MAX_TOKENS

# Three is enough for a provider having a bad moment and few enough that a
# model which simply cannot answer this prompt fails quickly rather than
# burning the batch three times over on every batch.
_JSON_ATTEMPTS = 3


class TruncatedResponse(RuntimeError):
    """The model hit its output limit mid-response, so the result is incomplete."""


# How much of one sentence a provider sent beside its message is quoted. A hint
# is a line; the upstream payload a router sometimes forwards can be a page.
_SAID_CHARS = 300
# The longest value still read as a word that names something, such as
# ``openrouter_in_flight_budget``, rather than as a sentence.
_WORD_CHARS = 64
# How many of each are quoted, so that a provider cannot make the line a page.
_SAID_ITEMS = 6


def error_text(exc: Exception) -> str:
    """An error as text, with what the provider said beside its message.

    A router answers a refused request with more than a sentence. OpenRouter
    names the limit that refused it in ``error.metadata`` (``limit_source``,
    ``reason``, and a ``remedy_hint`` for whoever reads the log), and the
    client library keeps that on the exception while putting only the message
    in its text. The message was not enough: "This request requires more
    credits, or fewer max_tokens" did not say whether the balance, a limit on
    the key, or the budget for requests in flight had refused it, and it was
    read as an empty account.

    A value that is one word goes straight after the error's name, where a
    summary that keeps only the start of the line still has it. A sentence
    follows the message. Anything that is neither, a list or a nested object,
    stays on the exception.
    """
    name = type(exc).__name__
    body = getattr(exc, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    metadata = body.get("metadata") if isinstance(body, dict) else None
    words: list[str] = []
    sentences: list[str] = []
    for key, value in metadata.items() if isinstance(metadata, dict) else ():
        if not isinstance(key, str) or len(key) > _WORD_CHARS:
            continue
        if not isinstance(value, (str, int, float)):
            continue
        said = " ".join(str(value).split())
        if not said:
            continue
        if " " in said or len(said) > _WORD_CHARS:
            if len(said) > _SAID_CHARS:
                said = said[: _SAID_CHARS - 1].rstrip() + "…"
            sentences.append(f" [{key}: {said}]")
        else:
            words.append(f"{key}={said}")
    head = f"{name} ({', '.join(words[:_SAID_ITEMS])})" if words else name
    return f"{head}: {exc}{''.join(sentences[:_SAID_ITEMS])}"


class AllProvidersFailed(RuntimeError):
    """Every provider in the fallback chain failed. Carries what each one did, so
    the failure names five ways it could be wrong instead of one — a dead key on
    the first provider *and* an unreachable server on the second."""

    def __init__(self, errors: list[tuple[str, Exception]]):
        self.errors = errors
        detail = "; ".join(f"{prov} → {error_text(e)}" for prov, e in errors)
        super().__init__(f"all {len(errors)} LLM provider(s) failed — {detail}")


def _unfenced(text: str) -> str:
    """``text`` with a Markdown code fence stripped, if it is wearing one.

    A fenced object is the single most common near-miss — the content is right
    and only the wrapper is wrong — and re-asking for it wastes a call and the
    thinking that went with it.
    """
    t = text.strip()
    if not t.startswith("```"):
        return t
    body = t.split("\n", 1)[1] if "\n" in t else ""
    end = body.rfind("```")
    return (body[:end] if end != -1 else body).strip()


def _no_content_reason(resp: object, choice: object) -> str:
    """Why a response carried no usable content, in words.

    "no content" is the symptom of several different problems and the bare
    message named none of them. The usual one is a reasoning model that spent
    the whole budget thinking: the request succeeded, the usage is billed, and
    the answer was never started.
    """
    usage = getattr(resp, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    reasoning = int(getattr(details, "reasoning_tokens", 0) or 0)
    finish = getattr(choice, "finish_reason", None)
    why = f"no content (finish_reason={finish!r}"
    if reasoning:
        why += f", {reasoning} of {getattr(usage, 'completion_tokens', 0)} completion tokens went to reasoning"
    elif thought := int(getattr(resp, "reasoning_chars", 0) or 0):
        # A server that streams its model's thinking without counting it in
        # the usage. The local one that prompted this reported 16,384
        # completion tokens and no detail; every one of them was thinking.
        why += f", {thought} characters of reasoning arrived and no answer"
    why += ")"
    if finish == "length":
        why += (
            " — the budget ran out before the answer began; raise the endpoint's output"
            " limit (max_output_tokens), ask for fewer items per request, or use a model"
            " that does not reason before answering, since structured extraction gains"
            " little from it"
        )
    return why


def entry_headers(entry: dict) -> dict[str, str] | None:
    """The headers a chain entry's requests carry beside its key, or None.

    A model server with no login of its own gets put behind a proxy that has
    one, and the proxy answers only a request carrying *its* credential, in
    headers of its own naming. A key cannot say that: it goes out as
    ``Authorization: Bearer``, which such a proxy does not read.

    Like the key, the values ride in a variable of the entry's own —
    ``headers_env`` names it, and it holds a JSON object of header name to
    value — so the chain, which is logged and stored, only ever names them.

    Named and not there is not an error: a chain read outside the run it was
    made for has nothing to send, the same as a key that is not there. There
    and unreadable is one, because the request would go out without them and
    be refused by the proxy, a long way from the cause. The refusal names the
    variable and never repeats what it held, which is a credential.
    """
    name = entry.get("headers_env") if isinstance(entry, dict) else None
    if not name:
        return None
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        held = json.loads(raw)
    except json.JSONDecodeError:
        held = None
    if not isinstance(held, dict) or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) for k, v in held.items()
    ):
        raise ValueError(f"{name} does not hold a JSON object of header names to text values")
    return held or None


def entry_output_limit(entry: dict) -> int | None:
    """The most tokens of reply a chain entry's endpoint was said to give, or None.

    ``max_output_tokens`` on the entry, put there by whoever set the endpoint
    up. A whole number above zero, or it says nothing: a chain is JSON, and
    one written by hand can hold anything.
    """
    said = entry.get("max_output_tokens") if isinstance(entry, dict) else None
    if isinstance(said, bool) or not isinstance(said, int) or said <= 0:
        return None
    return said


def _build_one(
    provider: str,
    model: str | None,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    headers: Mapping[str, str] | None = None,
    max_output_tokens: int | None = None,
) -> LLMAdapter:
    """One adapter for one chain entry.

    ``api_key``/``base_url`` come from the app's endpoint registry. Both are
    optional and default to the SDK's own environment lookup, which is what
    keeps the plain CLI path (and every legacy chain) working byte-for-byte.
    ``headers`` are sent on every request beside the key — see entry_headers.
    ``max_output_tokens`` is how much reply the endpoint was said to give —
    see entry_output_limit. Ollama is sent no limit, so it has no use for one.
    """
    provider = provider.lower()
    if provider == "anthropic":
        return _AnthropicAdapter(
            model=model or _DEFAULT_MODELS["anthropic"], api_key=api_key, base_url=base_url,
            headers=headers, max_output_tokens=max_output_tokens,
        )
    if provider in ("openai", "openai-compatible"):
        return _OpenAIAdapter(
            model=model or _DEFAULT_MODELS["openai"], api_key=api_key, base_url=base_url,
            headers=headers, max_output_tokens=max_output_tokens,
        )
    if provider == "ollama":
        return _OllamaAdapter(
            model=model or _DEFAULT_MODELS["ollama"], base_url=base_url, headers=headers
        )
    raise ValueError(f"unknown LLM provider: {provider!r}")


def build_adapter(
    kind: str,
    model: str | None = None,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    headers: Mapping[str, str] | None = None,
    max_output_tokens: int | None = None,
) -> LLMAdapter:
    """One adapter for one endpoint, with no fallback behaviour.

    ``get_adapter`` builds a chain that falls through on failure, which is right
    when the chain means "try these in order". A review panel means "all of
    these", and each member has to be addressable on its own — a fallback there
    would silently review the board twice with one model.
    """
    return _build_one(
        kind, model, api_key=api_key, base_url=base_url, headers=headers,
        max_output_tokens=max_output_tokens,
    )


def _adapter_for_chain(chain) -> "LLMAdapter | None":
    """A fallback adapter for one chain, or None if it names nothing usable."""
    if not isinstance(chain, list):
        return None
    members = [
        _build_one(
            c.get("provider") or c.get("kind"),
            c.get("model"),
            # The key rides in its own env var, named by the chain entry.
            # Absent (a legacy chain) means "let the SDK read its own".
            api_key=os.environ.get(c["key_env"]) if c.get("key_env") else None,
            base_url=c.get("base_url") or None,
            headers=entry_headers(c),
            max_output_tokens=entry_output_limit(c),
        )
        for c in chain
        if isinstance(c, dict) and (c.get("provider") or c.get("kind"))
    ]
    return _FallbackAdapter(members) if members else None


def get_adapter(provider: str | None = None, model: str | None = None,
                task: str | None = None) -> LLMAdapter:
    """Return an LLMAdapter, honouring a configured fallback chain.

    Resolution order:
      1. explicit ``provider`` arg — always a single adapter, no fallback
      2. ``HDM_LLM_CHAINS`` env var — a JSON object ``{task: chain}``, used when
         the caller names its ``task`` and that task has an entry
      3. ``HDM_LLM_CHAIN`` env var — a JSON list ``[{"provider","model"}, …]`` in
         fallback order, injected by the app from your priority list + stored
         keys. Returns a fallback adapter that tries each in turn.
      4. ``HDM_LLM_PROVIDER`` / ``HDM_LLM_MODEL`` — a single adapter (CLI path)
      5. "anthropic" default

    Keys are never in the chain JSON — each provider's SDK reads its own env var
    (ANTHROPIC_API_KEY, OPENAI_API_KEY). The chain only says which to try and in
    what order.

    ``task`` exists because one process can run several stages. ``blpl run``
    executes stage0 and stage1 in a single child, and a project may route them
    to different models on purpose — the cheap one for the mechanical re-read,
    the expensive one for footprint resolution. A single ``HDM_LLM_CHAIN``
    cannot express that, so the whole range used to take one chain and a
    per-stage route was silently ignored: configured, displayed, and never
    consulted.
    """
    if provider is None and task:
        chains_json = os.environ.get("HDM_LLM_CHAINS")
        if chains_json:
            try:
                by_task = json.loads(chains_json)
            except json.JSONDecodeError as exc:
                raise ValueError(f"HDM_LLM_CHAINS is not valid JSON: {exc}") from exc
            adapter = _adapter_for_chain(by_task.get(task))
            if adapter is not None:
                return adapter
    if provider is None:
        chain_json = os.environ.get("HDM_LLM_CHAIN")
        if chain_json:
            try:
                chain = json.loads(chain_json)
            except json.JSONDecodeError as exc:
                raise ValueError(f"HDM_LLM_CHAIN is not valid JSON: {exc}") from exc
            adapter = _adapter_for_chain(chain)
            if adapter is not None:
                return adapter

    provider = (provider or os.environ.get("HDM_LLM_PROVIDER") or "anthropic").lower()
    model = model or os.environ.get("HDM_LLM_MODEL") or _DEFAULT_MODELS.get(provider)
    return _build_one(provider, model)


class _FallbackAdapter:
    """Tries each provider in order, moving to the next on any failure.

    This is the runtime half of the app's LLM prioritisation: the resolver picks
    the order, this walks it. A single-member chain delegates straight through and
    raises the original exception unchanged — so the common CLI path keeps its
    exact behaviour, including how Stage 1 sees a TruncatedResponse. Only when
    there is genuinely more than one provider to fall back to does a failure get
    caught and the next one tried; if they all fail, AllProvidersFailed reports
    every one.
    """

    provider = "fallback"

    def __init__(self, members: list[LLMAdapter]):
        if not members:
            raise ValueError("fallback chain is empty")
        self._members = members
        self.model = members[0].model  # for anything that inspects .model

    def complete_json(
        self, system: str, user: str, output_schema: dict, model: str | None = None
    ) -> dict:
        # One member: delegate transparently. No wrapping, no behaviour change.
        if len(self._members) == 1:
            return self._members[0].complete_json(system, user, output_schema, model)

        errors: list[tuple[str, Exception]] = []
        for member in self._members:
            try:
                return member.complete_json(system, user, output_schema, model)
            except Exception as exc:  # noqa: BLE001 — any failure means "try the next provider"
                errors.append((getattr(member, "provider", "?"), exc))
        raise AllProvidersFailed(errors)


# ---------------------------------------------------------------------------
# Anthropic backend
# ---------------------------------------------------------------------------


class _AnthropicAdapter:
    provider = "anthropic"

    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None,
                 headers: Mapping[str, str] | None = None,
                 max_output_tokens: int | None = None):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self._headers = dict(headers or {})
        # Less than the usual amount where the endpoint gives less: a model
        # whose limit is 4,096 refuses a request for 16,384, every time. Not
        # more, however much it gives. The reply is asked for whole, and the
        # SDK will not wait for a whole reply of more than about 21,000 tokens
        # ("Streaming is required for operations that may take longer than 10
        # minutes"), so a larger limit is one this request cannot use until
        # the reply is streamed.
        self._most = min(max_output_tokens or _DEFAULT_MAX_TOKENS, _DEFAULT_MAX_TOKENS)

    def complete_json(
        self,
        system: str,
        user: str,
        output_schema: dict,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> dict:
        import anthropic  # lazy import; optional dep

        max_tokens = max_tokens or self._most
        kwargs = {}
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.base_url:
            kwargs["base_url"] = self.base_url
        if self._headers:
            kwargs["default_headers"] = dict(self._headers)
        client = anthropic.Anthropic(**kwargs)  # falls back to ANTHROPIC_API_KEY
        tool_name = "emit_structured_output"
        tool = {
            "name": tool_name,
            "description": "Emit the structured output. Call exactly once.",
            "input_schema": output_schema,
        }
        resp = client.messages.create(
            model=model or self.model,
            max_tokens=max_tokens,
            system=system,
            tools=[tool],
            tool_choice={"type": "tool", "name": tool_name},
            messages=[{"role": "user", "content": user}],
        )

        # A tool call cut off at the token limit still arrives as a tool_use
        # block — just with truncated JSON, which the SDK hands back as a
        # partial (often empty) dict. Taking that at face value is how Stage 1
        # silently produced an empty BOM from a 46-component design. Truncation
        # is a failure, so treat it as one.
        if resp.stop_reason == "max_tokens":
            raise TruncatedResponse(
                f"{model or self.model} hit the {max_tokens}-token output limit "
                f"({resp.usage.output_tokens} emitted) and its response was cut off "
                "mid-structured-output. The result is incomplete and must not be used. "
                "Raise max_tokens, or split the request into smaller batches."
            )

        for block in resp.content:
            if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == tool_name:
                return block.input  # type: ignore[return-value]
        raise RuntimeError(f"anthropic response had no tool_use block for {tool_name}")


# ---------------------------------------------------------------------------
# OpenAI backend
# ---------------------------------------------------------------------------


# How long an OpenAI-style endpoint may say nothing, in seconds. Ten minutes is
# enough for a large local model to load and to read a long prompt.
_SILENCE_S = 600

# How long one reply may take in all, however steadily it arrives. A backstop
# for a stream that never ends, set past the slowest whole reply there has been
# a reason to wait for: a local model writing the full output limit at 5.3
# tokens a second takes 52 minutes, and three more to read a long prompt first.
_REPLY_DEADLINE_S = 5400


@dataclass
class _Reply:
    """What a streamed reply came to: the text, why it stopped, what it cost."""

    content: str
    finish_reason: str | None
    usage: object | None
    # Characters of thinking that arrived beside the content. Counted here
    # because not every server reports reasoning in its usage.
    reasoning_chars: int = 0


# The two names an OpenAI-style server may take its output limit under.
_LIMIT_NAMES = ("max_tokens", "max_completion_tokens")

# How a server says it will not take a parameter, as opposed to its value.
# OpenAI: "Unsupported parameter: 'max_tokens' is not supported with this
# model." A server built on pydantic: "Extra inputs are not permitted".
_REFUSES_PARAMETER = re.compile(
    r"unsupported|not supported|unrecognized|unknown|unexpected|not permitted|extra_forbidden",
    re.IGNORECASE,
)


def _is_bad_request(exc: Exception) -> bool:
    """A 400 from the provider: the request was understood and refused.

    Read off the status the SDK puts on its errors rather than by its class, so
    this holds across SDK versions and for a server that is not OpenAI's.
    """
    return getattr(exc, "status_code", None) == 400


def _other_limit_name(exc: Exception, sent: str) -> str | None:
    """The name to send the output limit under instead, if that is the refusal.

    Only when the provider refused the *parameter* that was sent. A complaint
    about its value, a limit too large for the model, names the same parameter
    and would be refused again under the other name.
    """
    if not _is_bad_request(exc):
        return None
    said = str(exc)
    if sent not in said or not _REFUSES_PARAMETER.search(said):
        return None
    return next(n for n in _LIMIT_NAMES if n != sent)


def _lower_limit(exc: Exception, asked: int) -> int | None:
    """The limit a refusal names, when it is lower than the one asked for.

    A provider that refuses a limit as too large says how much the model
    gives, and is the only party that knows. One that names nothing lower was
    refusing something else, or would refuse the same request again.
    """
    if not _is_bad_request(exc):
        return None
    named = limits.limit_in(str(exc))
    return named if named and named < asked else None


def _refuses_strict_schema(exc: Exception) -> bool:
    """Whether the provider refused the schema itself, before generating.

    OpenAI's strict mode takes a subset of JSON Schema: every property listed
    in ``required``, no open unions. A schema outside it is refused with
    "Invalid schema for response_format ...", which is about the request and
    will be said again however often it is asked.
    """
    if not _is_bad_request(exc):
        return False
    said = str(exc).lower()
    return "invalid schema" in said or "response_format" in said or "json_schema" in said


def _refuses_stream_options(exc: Exception) -> bool:
    """Whether the provider refused ``stream_options``, which is newer than
    streaming itself and which an older server may not know."""
    return _is_bad_request(exc) and "stream_options" in str(exc)


# A provider saying it will not stream: the word itself, and not "upstream" or
# the name of the ``stream_options`` field.
_SAYS_STREAM = re.compile(r"\bstream(?:ing)?\b", re.IGNORECASE)


def _refuses_stream(exc: Exception) -> bool:
    """Whether the provider refused to stream the reply at all.

    OpenAI will not stream some of its reasoning models to an organisation it
    has not verified: "Your organization must be verified to stream this
    model", a 400 whose ``param`` is ``stream``. It answers the same request
    whole, which is how every request here was made until replies were
    streamed.
    """
    return _is_bad_request(exc) and bool(_SAYS_STREAM.search(str(exc)))


def _close(stream: object) -> None:
    """Close a stream, if it is one that can be."""
    close = getattr(stream, "close", None)
    if callable(close):
        close()


def _shape_in_words(output_schema: dict) -> str:
    """The shape of the reply, said in the prompt as well as in the request.

    ``response_format`` carries the schema, and a server that enforces it needs
    no more. A server that only speaks the API may take the field and do
    nothing with it, and then the model has never seen the schema. The local
    one that prompted this answered a review panel in Markdown; asked again for
    JSON it wrote JSON, with keys of its own invention (``finding``, ``kind``,
    ``refdes``), and every finding in it was unreadable to the panel.
    """
    return (
        "Reply with one JSON object and nothing else: no Markdown, no code fences, "
        "no commentary before or after it. The object must be valid against this "
        "JSON Schema:\n" + json.dumps(output_schema)
    )


def _ends_of(content: str) -> str:
    """How a reply that could not be read starts and ends, and how long it is.

    Both ends, because they fail differently: a report written in Markdown is
    wrong from its first character, and JSON followed by a sentence is wrong
    only at its last. The length says how much was thrown away.
    """
    text = content.strip()
    if len(text) <= 110:
        return f"it begins {text!r}"
    return f"it begins {text[:70]!r}, ends {text[-40:]!r} and is {len(text)} characters"


def _whole(resp: object) -> _Reply:
    """A reply that came whole, as the same thing a streamed one comes to."""
    choice = resp.choices[0]
    return _Reply(
        content=choice.message.content or "",
        finish_reason=choice.finish_reason,
        usage=getattr(resp, "usage", None),
    )


def _reasoning_piece(delta: object) -> str:
    """A streamed piece of a model's thinking, under either name servers give
    it. The SDK does not model the field, and passes it through as it came."""
    for name in ("reasoning_content", "reasoning"):
        piece = getattr(delta, name, None)
        if isinstance(piece, str):
            return piece
    return ""


class _OpenAIAdapter:
    provider = "openai"

    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None,
                 headers: Mapping[str, str] | None = None,
                 max_output_tokens: int | None = None):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self._headers = dict(headers or {})
        # What this endpoint has been found to take, kept for the adapter's
        # life so that a stage sending twelve batches learns it once.
        self._limit_name = self._first_limit_name()
        self._strict = True
        self._usage = True
        self._stream = True
        # How much reply it is asked for: found by ``_size`` on the first
        # request, and kept like the rest. ``_stated`` is whether someone who
        # knows said so, which is a limit that is not raised.
        self._declared = max_output_tokens
        self._most = 0
        self._stated = False
        self._window: int | None = None

    def _first_limit_name(self) -> str:
        """The name to try first for the output limit.

        OpenAI renamed it: ``max_tokens`` is deprecated there, and its
        reasoning models refuse it outright ("Unsupported parameter:
        'max_tokens' is not supported with this model. Use
        'max_completion_tokens' instead."), which failed a review panel's
        OpenAI member before it had read a word. Servers that only speak the
        API mostly still know the old name and some know no other, so each is
        sent the one it is likelier to take, and ``_create`` swaps on a
        refusal.
        """
        return "max_completion_tokens" if self._is_openai_itself() else "max_tokens"

    def _is_openai_itself(self) -> bool:
        """Whether this is OpenAI, and not a server that only speaks its API."""
        host = urllib.parse.urlparse(self.base_url or "").hostname
        return host in (None, "api.openai.com")

    def _size(self, model: str) -> None:
        """Find out how much reply this endpoint is asked for, once.

        Every endpoint was asked for ``_DEFAULT_MAX_TOKENS``. A reviewer that
        thinks before it writes spent all 16,384 on thinking, was asked again
        for the same, and never began a review it wrote in full when asked
        for 40,000. So, in order:

        1. What its owner said it gives. Nothing here raises that.
        2. What its server states for the model, where the server has an
           address of its own to be asked at. A router's listing quotes the
           provider behind it. A figure no smaller than the window is the
           window said twice (a local server listed 81,920 for both) and says
           nothing about the reply.
        3. ``_DEFAULT_MAX_TOKENS``, as a place to start: ``_raise`` doubles it
           when a reply is cut, and a refusal that names the real limit
           replaces it.

        The window is kept whichever it was. It is the question and the answer
        together, so it bounds how far past the usual amount a request goes.
        """
        if self._most:
            return
        window = stated = None
        if not self._is_openai_itself():
            try:
                window, stated = limits.describe(
                    self.base_url, self.api_key, model, self._headers
                )
            except Exception:  # noqa: BLE001 — found out, and reported, by the request itself
                window = stated = None
        self._window = window or None
        if self._declared:
            self._most, self._stated = self._declared, True
        elif stated and not (window and stated >= window):
            self._most, self._stated = stated, True
        else:
            self._most = _DEFAULT_MAX_TOKENS

    def _ask_for(self, messages: list[dict]) -> int:
        """How many tokens of reply to ask for beside these messages.

        As much as the endpoint gives, unless its window is known and has
        less room than that beside the question: a model with 128,000 tokens
        of window and 64,000 of reply, asked a long question and for the whole
        64,000, is asked for more than it holds, and its server refuses a
        request it answers when asked for less.

        The room is an estimate, made with the figure a review pack is sized
        by, which errs towards counting too many tokens. So it decides how far
        past ``_DEFAULT_MAX_TOKENS`` to go, and never that a request which was
        answered at that amount should now ask for less.
        """
        if not self._window or self._most <= _DEFAULT_MAX_TOKENS:
            return self._most
        written = sum(len(m.get("content") or "") for m in messages)
        room = self._window - math.ceil(written / limits.CHARS_PER_TOKEN)
        return max(_DEFAULT_MAX_TOKENS, min(self._most, room))

    def _raise(self, messages: list[dict]) -> bool:
        """Double the limit after a reply that was cut, if that asks for more.

        Asked again for the same amount, a model that thought its budget away
        thinks it away again. Not when the limit was stated by someone who
        knows, not past ``_MOST_ON_ITS_OWN``, and not when the window has no
        more room beside the question: then twice the limit is the same
        request, and saying it was raised would be untrue.
        """
        if self._stated:
            return False
        before, kept = self._ask_for(messages), self._most
        self._most = min(self._most * 2, _MOST_ON_ITS_OWN)
        if self._ask_for(messages) > before:
            return True
        self._most = kept
        return False

    def _create(
        self, client, *, model: str, messages: list[dict], output_schema: dict
    ) -> _Reply:
        """One request, re-asked when the refusal is about how it was phrased.

        Five refusals are about the request rather than the model's answer,
        and each has one other way to ask: the output limit under its other
        name, the schema without strict mode, the reply without a usage
        count, the reply whole instead of streamed, and a limit the provider
        says is too large at the limit it names instead. Each is tried once,
        and what worked is remembered. Any other error is the caller's.
        """
        lowered = False
        for _ in range(6):
            asked = self._ask_for(messages)
            request = {
                "model": model,
                "messages": messages,
                # Stated rather than left to the provider. A reasoning model
                # spends this budget on thinking *before* it writes anything, so
                # a default that is comfortable for a plain completion can be
                # consumed entirely, and what comes back is a well-formed
                # response whose content is null. Stage 1 asks for ~250 tokens
                # per component and batches twelve, so the answer alone is ~3k.
                self._limit_name: asked,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "structured_output",
                        "schema": output_schema,
                        "strict": self._strict,
                    },
                },
            }
            if self._stream:
                # Read as it is written, so that the wait is for silence and
                # not for the whole answer. See ``_read``.
                request["stream"] = True
                if self._usage:
                    # Without this a streamed reply carries no usage, and "the
                    # budget went to reasoning" could no longer be told from
                    # "nothing came back".
                    request["stream_options"] = {"include_usage": True}
            try:
                made = client.chat.completions.create(**request)
                return self._read(made, model) if self._stream else _whole(made)
            except Exception as exc:  # noqa: BLE001 — re-raised unless it is one of the five
                other = _other_limit_name(exc, self._limit_name)
                if other and self._limit_name == self._first_limit_name():
                    self._limit_name = other
                    continue
                if self._usage and _refuses_stream_options(exc):
                    self._usage = False
                    continue
                if self._stream and _refuses_stream(exc):
                    # Asked whole, the ten minutes bound the whole reply again.
                    self._stream = False
                    continue
                if self._strict and _refuses_strict_schema(exc):
                    self._strict = False
                    continue
                # Last, so that a number in one of the refusals above is never
                # taken for a limit.
                lower = None if lowered else _lower_limit(exc, asked)
                if lower:
                    self._most, self._stated, lowered = lower, True, True
                    continue
                raise
        raise RuntimeError("unreachable: each way of asking is tried once")

    @staticmethod
    def _read(stream, model: str) -> _Reply:
        """Gather a streamed reply into the text it came to.

        The reply used to be asked for whole, and a whole reply sends nothing
        until it is finished, so the ten-minute wait covered reading the prompt
        and writing the answer together. A review panel's local member read
        its 50,382-token evidence in three minutes at 292 tokens a second and
        was still thinking, at five, when the ten minutes ran out. The SDK
        retries a timeout twice, so that happened three times: half an hour,
        and nothing kept.

        Streamed, the same ten minutes bounds a silence instead. A model that
        is writing is waited for; one that has stopped is still an error a run
        can report. ``_REPLY_DEADLINE_S`` bounds the whole, for a stream that
        never ends.

        That bound is kept by a timer, and not by a look at the clock between
        chunks. A server can hold a stream open with keep-alive comments and
        send no chunk at all: bytes arrive, so the silence limit never trips,
        and nothing comes out of the SDK, so a check between chunks never
        runs. The timer hangs up from outside, and the read that was waiting
        fails. A stream with no bytes at all is not woken by that; the silence
        limit ends it, at most ten minutes later.

        Only ``content`` is kept. A reasoning model's thinking arrives as
        deltas of its own, which keep the stream alive and are not the answer;
        how much of it there was is counted, for the error that has to say
        where a budget went.
        """
        parts: list[str] = []
        thought = 0
        finish: str | None = None
        usage: object | None = None
        overdue = threading.Event()

        def hang_up() -> None:
            overdue.set()
            _close(stream)

        def too_long() -> TimeoutError:
            return TimeoutError(
                f"{model} had not finished its reply after {_REPLY_DEADLINE_S / 60:g} "
                f"minutes, with {len(''.join(parts))} characters of it written; the "
                "request was stopped"
            )

        timer = threading.Timer(_REPLY_DEADLINE_S, hang_up)
        timer.daemon = True
        timer.start()
        try:
            for chunk in stream:
                if getattr(chunk, "usage", None) is not None:
                    usage = chunk.usage
                for choice in getattr(chunk, "choices", None) or []:
                    delta = getattr(choice, "delta", None)
                    piece = getattr(delta, "content", None)
                    if piece:
                        parts.append(piece)
                    thought += len(_reasoning_piece(delta))
                    if getattr(choice, "finish_reason", None):
                        finish = choice.finish_reason
        except Exception:
            if not overdue.is_set():
                raise
            # Otherwise the error is the hanging up, not a fault of its own.
        finally:
            timer.cancel()
            # Hang up, so that a server still generating for a reader who has
            # gone stops doing so.
            _close(stream)
        if overdue.is_set() and finish is None:
            raise too_long()
        # With a finish reason the reply was whole, whatever came after it.
        return _Reply(
            content="".join(parts), finish_reason=finish, usage=usage, reasoning_chars=thought
        )

    def complete_json(
        self, system: str, user: str, output_schema: dict, model: str | None = None
    ) -> dict:
        from openai import OpenAI  # lazy import; optional dep

        kwargs = {}
        if self.api_key:
            kwargs["api_key"] = self.api_key
        elif self.base_url:
            # Local servers usually ignore auth, but the SDK refuses to build a
            # client with no key at all.
            kwargs["api_key"] = "not-required"
        if self.base_url:
            kwargs["base_url"] = self.base_url
        if self._headers:
            # Beside the key, not instead of it: a server behind a proxy can
            # want both, and one that wants neither is sent the placeholder.
            kwargs["default_headers"] = dict(self._headers)
        # A bounded wait, everywhere. The run that forced this sat inside an
        # unbounded request to a wedged local model while the worker's stop
        # signal had no process to land on — ten minutes is enough for a large
        # local model to load and to read its prompt, and "the endpoint is not
        # answering" must become an error a run can report, not a hang a
        # person has to diagnose from a frozen heartbeat. The reply is
        # streamed, so this is how long the endpoint may say nothing, not how
        # long the answer may take.
        kwargs.setdefault("timeout", _SILENCE_S)
        client = OpenAI(**kwargs)  # falls back to OPENAI_API_KEY
        # OpenAI strict mode requires all properties be in `required` and no open
        # unions. The schema is passed as it is; one outside that subset is
        # refused, and `_create` then asks again without strict mode.
        #
        # Asked more than once, because a single unusable reply otherwise ends
        # the whole stage. Stage 1 sends a board in batches of twelve, and a
        # provider that answers the first five perfectly and returns prose on
        # the sixth takes the run down with it after minutes of work — the
        # failure observed here, where batch one came back as 6.6 kB of clean
        # JSON and a later one did not. These are not the errors the SDK
        # retries: the HTTP call succeeded, and what is wrong is the body.
        if not self._is_openai_itself():
            # In the system message, where it is the same for every attempt and
            # a server that keeps what it has read does not read it again.
            system = f"{system}\n\n{_shape_in_words(output_schema)}"
        self._size(model or self.model)
        last: str = ""
        more = False
        for attempt in range(1, _JSON_ATTEMPTS + 1):
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ]
            if attempt > 1:
                # Say it plainly on the retry. `response_format` is advisory on
                # several providers — they accept the schema and answer in
                # whatever shape they think best, and the one that prompted this
                # replied with a Markdown report ("## Resolved BOM", then tables)
                # three times running. Asking again identically cannot help; the
                # model was not having a bad moment, it had decided. An explicit
                # instruction costs one sentence and addresses the actual error.
                messages.append({
                    "role": "system",
                    "content": (
                        "Your previous reply could not be parsed as JSON. Reply with "
                        "one JSON object and nothing else: no Markdown, no tables, no "
                        "code fences, no commentary before or after it."
                    ),
                })
                # Said where the run's log is, as it happens. What was wrong
                # with a reply was kept only for the error raised if every
                # attempt failed, so a reply that took a slow model half an
                # hour was thrown away and asked for again without a word, and
                # nothing but the model's own server showed a second request.
                room = f" for up to {self._ask_for(messages):,} tokens" if more else ""
                print(
                    f"{model or self.model}: {last}; asking again{room} "
                    f"({attempt} of {_JSON_ATTEMPTS})",
                    file=sys.stderr,
                    flush=True,
                )
            reply = self._create(
                client,
                model=model or self.model,
                messages=messages,
                output_schema=output_schema,
            )
            content = reply.content
            # Empty counts as missing. A reasoning model that runs out of budget
            # mid-thought returns "" rather than None, which sailed past an
            # `is None` check and died in json.loads with "Expecting value: line
            # 1 column 1" — an error about JSON that had nothing to do with JSON.
            if content and content.strip():
                try:
                    return json.loads(_unfenced(content))
                except json.JSONDecodeError as exc:
                    # Usually a fenced block or a sentence before the object.
                    last = f"attempt {attempt}: reply was not JSON ({exc}); {_ends_of(content)}"
            else:
                last = f"attempt {attempt}: {_no_content_reason(reply, reply)}"
            # A reply that ran out of room is asked for again with more of it,
            # where there is more to ask for. After the last attempt too: what
            # it took is where this endpoint's next request starts.
            more = reply.finish_reason == "length" and self._raise(messages)

        raise RuntimeError(
            f"{model or self.model} gave no usable JSON in {_JSON_ATTEMPTS} attempts. {last}"
        )


# ---------------------------------------------------------------------------
# Ollama backend
# ---------------------------------------------------------------------------


class _OllamaAdapter:
    provider = "ollama"

    def __init__(self, model: str, base_url: str | None = None,
                 headers: Mapping[str, str] | None = None):
        self.model = model
        self.base_url = base_url
        self._headers = dict(headers or {})

    def complete_json(
        self, system: str, user: str, output_schema: dict, model: str | None = None
    ) -> dict:
        import ollama  # lazy import; optional dep

        host = self.base_url or os.environ.get("OLLAMA_HOST")
        # ollama.Client's default is NO timeout — an accepted connection that
        # never answers (a wedged serve, a model stuck loading) blocks forever.
        # Same bound and same reasoning as the OpenAI path above.
        kwargs: dict = {"timeout": 600}
        if self._headers:
            kwargs["headers"] = dict(self._headers)
        client = ollama.Client(host=host, **kwargs) if host else ollama.Client(**kwargs)
        resp = client.chat(
            model=model or self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            format=output_schema,  # Ollama accepts JSON schema as format
            options={"temperature": 0},
        )
        content = resp["message"]["content"]
        return json.loads(content)
