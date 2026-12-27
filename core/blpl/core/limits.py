"""How many tokens a model will actually produce, per endpoint.

A single global ceiling is wrong in both directions. 16,384 — the shared
default — cut every real pinout in half: a correct nRF9151 extraction is 113
pins with type, power domain, alternate functions and evidence, and measures
21,292 output tokens. Raising it to one big number is no better, because a
provider that caps lower simply refuses the request, and the refusal looks
like any other failed call.

So the limit is established per endpoint, in this order:

1. **Declared.** Someone wrote it down. Nothing overrides that.
2. **Discovered.** An OpenAI-compatible server advertises ``max_model_len`` on
   ``/v1/models``, which is worth asking for because it is a *deployment*
   choice rather than a property of the weights — the Nemotron on this network
   reports 262,144 while the same model served differently would report
   something else entirely, and guessing from the model id gave 1,000,000.
3. **Learned from a refusal.** Providers name the number when they say no:

       vLLM:      max_tokens=300000 cannot be greater than
                  max_model_len=max_total_tokens=262144
       Anthropic: max_tokens: 100000 > 64000, which is the maximum allowed…

   That is the authoritative figure, from the only party that knows it. It is
   remembered for the process, and the call is retried once at that number
   rather than being reported as a failure.
4. **A conservative table**, last, for the first call to a model nobody has
   asked about yet. Conservative because guessing high costs a round trip and
   guessing low costs a truncated answer, and only one of those is silent.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from blpl import __version__

# What the pipeline calls itself when it asks a server about itself. Left to
# urllib the request went out as "Python-urllib/3.x", and a proxy that judges
# a client by its name refuses that one: Cloudflare's Browser Integrity Check,
# on unless a zone turns it off, answers it 403 (error 1010) before any
# credential is read. The calls that follow are unaffected, because the client
# they go through names itself, so the endpoint worked and was sized by a
# guess, with nothing to say why. A User-Agent among the endpoint's own
# headers replaces this one.
_USER_AGENT = f"BLPL/{__version__}"

# Substring → output ceiling, first match wins. Deliberately modest: this is
# only ever the opening bid, and anything real gets learned or discovered.
_BY_NAME: tuple[tuple[str, int], ...] = (
    ("claude-3-5", 8_192),
    ("claude-3-opus", 4_096),
    ("claude-3-haiku", 4_096),
    ("claude", 32_000),
    ("gpt-5", 100_000),
    ("gpt-4", 16_384),
    ("o1", 100_000),
    ("nemotron", 32_000),
    ("qwen", 16_384),
    ("llama", 16_384),
)

_FALLBACK = 16_384

# Characters to a token, for sizing a request to a window. Measured on one real
# board's seven artifacts, written compactly: 3.09 by two hosted tokenizers.
# A local model counted four tokens in a hundred more than they did on that
# board's earlier pack, which puts it near 2.98. Lower than either, because the
# two ways of being wrong are not alike: a request smaller than it could have
# been loses a little, and one that does not fit is refused, or cut off
# part-way through its answer and asked again.
CHARS_PER_TOKEN = 2.8

# What a provider says when the ceiling is too high. Each pattern's first group
# is the real limit.
_REFUSALS: tuple[re.Pattern[str], ...] = (
    # vLLM, which names it twice in one breath.
    re.compile(r"max_model_len=max_total_tokens=(\d+)"),
    re.compile(r"max_model_len[=: ]+(\d+)"),
    # Anthropic: "max_tokens: 100000 > 64000, which is the maximum allowed"
    re.compile(r"max_tokens:?\s*\d+\s*>\s*(\d+)"),
    # OpenAI: "max_tokens is too large: 40000. This model supports at most
    # 32000 completion tokens, whereas you provided 40000." Before the
    # phrasings below, which take the first number after "max_tokens": here
    # that is the one that was asked for.
    re.compile(r"at most\s+(\d+)"),
    # OpenAI-ish phrasings.
    re.compile(r"maximum(?:\s+\w+){0,4}\s+(\d+)\s*(?:output\s*)?tokens"),
    re.compile(r"max(?:imum)?[_ ](?:completion[_ ])?tokens[^0-9]{0,24}(\d+)"),
)

# endpoint → limit, for the life of the process. Endpoints are stable within a
# run and a wrong entry costs one extra round trip on the next call, not a
# failure. Keyed by ``ident_of``, not by name: in the app this process serves
# everyone, and two people who each call an endpoint "local" were sharing one
# entry, so one's model was asked for the other's ceiling.
_LEARNED: dict[str, int] = {}


def ident_of(endpoint) -> str:
    """What to remember an endpoint under: its id when it has one, else its
    name. Takes anything shaped like llm_chat.Endpoint."""
    return getattr(endpoint, "id", "") or getattr(endpoint, "name", "") or ""


def learn(endpoint_ident: str, limit: int) -> None:
    """Remember a limit a provider told us about, under ``ident_of`` the
    endpoint."""
    if limit > 0:
        _LEARNED[endpoint_ident] = limit


def limit_in(message: str) -> int | None:
    """The ceiling a provider's refusal names, if it names one."""
    for pattern in _REFUSALS:
        m = pattern.search(message or "")
        if m:
            try:
                value = int(m.group(1))
            except ValueError:
                continue
            # Sanity: a "limit" of 12 is a match on something else in the text.
            if 256 <= value <= 10_000_000:
                return value
    return None


def learn_from_error(endpoint_ident: str, exc: BaseException) -> int | None:
    """Read a limit out of a failed call and remember it. None if it said none."""
    found = limit_in(str(exc))
    if found is not None:
        learn(endpoint_ident, found)
    return found


def _headers_of(headers) -> dict[str, str]:
    """An endpoint's extra headers as a mapping, however they were held: an
    endpoint keeps pairs (so it stays hashable), a caller may hold a mapping."""
    if not headers:
        return {}
    return dict(headers.items() if hasattr(headers, "items") else headers)


def _get_json(url: str, api_key: str | None, timeout: int = 8, headers=None) -> dict | None:
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT}
    )
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    # A server behind a proxy is asked through the proxy, like every other
    # request to it. Without these the answer is the proxy's refusal, which
    # reads here as a server that says nothing about itself.
    for name, value in _headers_of(headers).items():
        req.add_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.load(resp)
        return body if isinstance(body, dict) else None
    except Exception:  # noqa: BLE001 — an unreachable server is not an error here
        return None


def _read_limits(entry: dict) -> tuple[int | None, int | None]:
    """(context window, max completion) out of one model description.

    Servers disagree about the names. vLLM says ``max_model_len``; OpenRouter
    says ``context_length`` and puts the output cap under ``top_provider``,
    which is the one worth reaching for — it is the only place a router states
    what the model behind it will actually produce.
    """
    context = None
    for key in ("max_model_len", "max_total_tokens", "context_length", "context_window"):
        value = entry.get(key)
        if isinstance(value, int) and value > 0:
            context = value
            break
    output = None
    for holder in (entry.get("top_provider") or {}, entry):
        if not isinstance(holder, dict):
            continue
        for key in ("max_completion_tokens", "max_output_tokens", "max_tokens"):
            value = holder.get(key)
            if isinstance(value, int) and value > 0:
                output = value
                break
        if output:
            break
    return context, output


def describe(
    base_url: str, api_key: str | None, model: str, headers=None
) -> tuple[int | None, int | None]:
    """Ask a server about **one** model: its window and its output cap.

    The active model, never the catalogue. A self-hosted server lists one thing
    and a router lists thousands, and pulling several megabytes of JSON to find
    one row — on every cold start, per endpoint — is not a reasonable way to
    learn a number that does not change.

    So the single-model routes are tried first, in the order most likely to
    exist, and the full listing is the last resort:

      GET {base}/models/{id}            the OpenAI shape; vLLM serves it
      GET {base}/models/{id}/endpoints  OpenRouter's, which also names the
                                        output cap under top_provider
      GET {base}/models                 everything, filtered here

    A model the listing does not name is still described when the listing
    holds exactly one. Some servers answer to names they do not list (an alias
    for the same model with thinking off, say), and a server that lists one
    model has one window however it is asked for. Without this the window fell
    to a guess, which for a server started with a smaller one is a request it
    refuses.
    """
    if not base_url:
        return None, None
    root = base_url.rstrip("/")
    quoted = urllib.parse.quote(model or "", safe="/")

    if model:
        for path in (f"/models/{quoted}", f"/models/{quoted}/endpoints"):
            body = _get_json(root + path, api_key, headers=headers)
            if not body:
                continue
            entry = body.get("data") if isinstance(body.get("data"), dict) else body
            if isinstance(entry, dict):
                context, output = _read_limits(entry)
                if context or output:
                    return context, output

    body = _get_json(root + "/models", api_key, timeout=15, headers=headers)
    if not body:
        return None, None
    listed = [entry for entry in body.get("data") or [] if isinstance(entry, dict)]
    for entry in listed:
        if model and entry.get("id") != model:
            continue
        return _read_limits(entry)
    if len(listed) == 1:
        # One model served, under a name it does not list. Several, and there
        # is no telling which one the name means: a router's first row is not
        # an answer.
        return _read_limits(listed[0])
    return None, None


def _discover_openai_compatible(base_url: str, api_key: str | None, model: str) -> int | None:
    """The context window only, for callers that just want the one number."""
    return describe(base_url, api_key, model)[0]


def output_limit(endpoint, ceiling: int = 0) -> int:
    """The most tokens this endpoint should be asked for.

    ``ceiling`` is what the caller would like; the answer never exceeds it, so a
    task that only ever needs 4k does not ask for 200k and make a provider
    reserve it.
    """
    name = ident_of(endpoint)
    declared = getattr(endpoint, "max_output_tokens", None)
    model = (getattr(endpoint, "model", "") or "").lower()

    if declared:
        limit = int(declared)
    elif name in _LEARNED:
        limit = _LEARNED[name]
    else:
        limit = 0
        if getattr(endpoint, "kind", "") in ("openai-compatible", "vllm"):
            context, stated = describe(
                getattr(endpoint, "base_url", "") or "",
                getattr(endpoint, "api_key", None),
                getattr(endpoint, "model", "") or "",
                getattr(endpoint, "headers", None),
            )
            if stated:
                # A router that states the output cap is quoting the provider
                # behind it, which beats anything derivable from the window.
                limit = stated
            elif context:
                # A server's total window is prompt *plus* completion, so asking
                # for all of it leaves no room for the question. Two thirds is
                # generous for an extraction and still leaves a long document
                # somewhere to sit.
                limit = int(context * 2 / 3)
            if limit:
                learn(name, limit)
        if not limit:
            limit = next((v for k, v in _BY_NAME if k in model), _FALLBACK)
    return min(limit, ceiling) if ceiling else limit
