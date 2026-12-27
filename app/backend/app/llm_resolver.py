"""Turn a declared task route + the keys you actually have into a run plan.

The config says which endpoints should serve a task, in order. The vault says
which endpoints have keys. Neither alone tells you what to run. This resolves
the two into an ordered chain: the highest-priority endpoint you can actually
authenticate, then the next, then the next — the fallback sequence, best first.

Kept deliberately dependency-free and side-effect-free: it reads two plain
inputs and returns plain data. It does not touch the vault, spend a token, or
know what a secret's value is — only which endpoints have one. That makes the
selection logic something you can test exhaustively, which matters because "why
did it pick that model" is a question you will ask.
"""

from __future__ import annotations

from dataclasses import dataclass

from .appconfig import VISION_TASKS, AppConfig


def key_env_var(endpoint_id: str) -> str:
    """The env var that carries one endpoint's key.

    Per-endpoint rather than per-provider: two Anthropic endpoints on different
    accounts have different keys, and one shared ANTHROPIC_API_KEY cannot
    express that.

    Named after the endpoint's id, not its name. A name is anything a person
    typed: "my-ep", "my.ep" and "MY_EP" all came out as one variable, so two
    endpoints read each other's key, and a name with a space in it came out as
    something that is not a variable name at all. An id is a UUID, which this
    turns into a valid name that no other endpoint has.

    Defined here, once, because it is read from both directions — the stage
    runner writes this variable for a child process, and the key lookup reads it
    as a source of keys for an endpoint the vault doesn't hold. Two spellings of
    the same rule would drift.
    """
    base = endpoint_id.upper().replace("-", "_").replace(".", "_")
    return f"BLPL_LLM_KEY__{base}"


#: What every headers variable starts with.
HEADERS_ENV_PREFIX = "BLPL_LLM_HEADERS_SECRET__"


def headers_env_var(endpoint_id: str) -> str:
    """The env var that carries one endpoint's extra request headers, as a
    JSON object of header name to value.

    Named after the endpoint's id for the reasons its key variable is, and
    with SECRET in it on purpose. The values are credentials, and a name is
    what ``sandbox.driver.looks_secret`` goes by: this one is refused in a
    workspace's standing environment, and reaches a run only as that run's
    own (``sandbox.jobs.operation_inject``).
    """
    base = endpoint_id.upper().replace("-", "_").replace(".", "_")
    return f"{HEADERS_ENV_PREFIX}{base}"


@dataclass(frozen=True)
class ResolvedProvider:
    """One endpoint, ready to use. ``provider`` is its kind — the thing an
    adapter switches on. ``id`` identifies which configured endpoint it is, and
    therefore which keystore entry holds its key. ``name`` is what its owner
    calls it, for anything a person will read: a log line, a report."""

    provider: str
    model: str
    name: str = ""
    base_url: str = ""
    needs_key: bool = True
    id: str = ""
    #: The most tokens its owner said it writes in one reply, or None. A run
    #: is told, so that the pipeline asks for that much and not for the one
    #: amount it asks of an endpoint it knows nothing about.
    max_output_tokens: int | None = None

    @property
    def key_env(self) -> str:
        """The env var a subprocess should read this endpoint's key from."""
        return key_env_var(self.id or self.name or self.provider)

    @property
    def headers_env(self) -> str:
        """The env var a subprocess should read this endpoint's headers from."""
        return headers_env_var(self.id or self.name or self.provider)


class NoUsableProvider(RuntimeError):
    """No endpoint in the task's route has a key (or is keyless). The pipeline
    cannot make an LLM call, and we say so before running a stage rather than
    letting Stage 1 fail deep inside a subprocess."""


def resolve_chain(
    config: AppConfig, endpoints_with_keys: set[str], task: str = "default"
) -> list[ResolvedProvider]:
    """The ordered list of endpoints to try for a task, best first.

    An endpoint makes the cut if it needs no key (ollama, or ``auth = "none"``)
    or the vault holds one under its name, **and** it can actually do what the
    task requires. Config order is preserved; unusable endpoints are dropped,
    not reordered — so the chain is always a sub-sequence of what you declared.

    The capability filter is what makes an inherited route work. A task with no
    route of its own falls back to ``default``, and a default chain is ordered
    for general work — cheap local models first. For ``vision`` that
    put two text-only models at the head of the chain, and the caller, taking
    only the first, concluded there was no vision endpoint at all. There was:
    it was third. Dropping endpoints that cannot serve the task means the chain
    handed back contains only endpoints that can, so its head is always usable.
    """
    needs_vision = task in VISION_TASKS
    chain: list[ResolvedProvider] = []
    for endpoint_id in config.chain_for(task):
        ep = config.endpoint(endpoint_id)
        if ep is None:
            continue
        if ep.needs_key and endpoint_id not in endpoints_with_keys:
            continue
        if needs_vision and not ep.can_see:
            # Not an error and not a warning: a text-only model in a general
            # chain is perfectly correct, it just cannot serve this one task.
            continue
        chain.append(
            ResolvedProvider(
                provider=ep.kind,
                model=ep.resolved_model(),
                name=ep.name or endpoint_id,
                base_url=ep.base_url,
                needs_key=ep.needs_key,
                id=endpoint_id,
                max_output_tokens=ep.max_output_tokens,
            )
        )
    return chain


def resolve_primary(
    config: AppConfig, endpoints_with_keys: set[str], task: str = "default"
) -> ResolvedProvider:
    """The single endpoint a task should use, or raise NoUsableProvider.

    The message names what you'd have to do to fix it: add a key, or reroute
    the task.
    """
    chain = resolve_chain(config, endpoints_with_keys, task)
    if not chain:
        route = config.labels(config.chain_for(task))
        keyed = sorted(config.label(i) for i in endpoints_with_keys if i in config.endpoints)
        if task in VISION_TASKS:
            # Say which of the two problems it is. "No endpoint has a key" is
            # wrong and misleading when the truth is "none of them can see".
            raise NoUsableProvider(
                f"{task!r} reads images, and none of the endpoints routed to it can. "
                f"It is routed to {route or 'nothing'}. Give it its own route naming a "
                "vision-capable endpoint, or mark one as vision-capable in Settings."
            )
        raise NoUsableProvider(
            f"no endpoint routed to {task!r} has a key. That task is routed to "
            f"{route or 'nothing'}; endpoints with keys: "
            f"{keyed or 'none'}. Add a key in Settings, or route "
            "the task to a local endpoint (ollama, or an openai-compatible server with "
            'auth = "none") to run without one.'
        )
    return chain[0]
