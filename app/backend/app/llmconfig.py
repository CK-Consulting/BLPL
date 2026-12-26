"""One user's LLM registry, as the AppConfig the rest of the app already speaks.

The storage moved from blpl.toml into Postgres; the *model* did not. Everything
downstream — llm_resolver, the vision checks, the fallback chains — keeps
working on an ``AppConfig``, so this loads rows into exactly that shape rather
than teaching the resolver about a database. That also means AppConfig.validate()
still owns the rules, in one place, whichever direction the config came from.

What stayed in the file: the projects registry and the MCP servers. Projects are
not owned by anyone yet, so moving them per-user here would invent an ownership
model in the wrong place and half a phase early.

An endpoint is identified by ``LlmEndpoint.uid``. The AppConfig built here is
keyed by it, the chains in it are lists of it, and its name is carried along
for people to read. Saving is by id too, so a name can change and everything
that referred to the endpoint still does.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from .appconfig import KNOWN_TASKS, AppConfig, Endpoint
from .models import EndpointHeader, LlmEndpoint, LlmTaskRoute, ProviderKey, User, new_uid


def is_endpoint_id(value: object) -> bool:
    """Whether ``value`` is spelled the way an endpoint id is: a UUID, in the
    lower-case hyphenated form ``new_uid`` writes. One spelling, because the id
    is compared as text everywhere it is stored."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def load(session: Session, user: User, project_id: int | None = None) -> AppConfig:
    """This user's endpoints and task routes.

    ``projects`` is left empty: callers that need the project registry read the
    file config, and handing them a half-populated one here would make "which
    config is this" a question with two answers.
    """
    endpoints = {
        row.uid: Endpoint(
            name=row.name,
            kind=row.kind,
            model=row.model,
            base_url=row.base_url,
            auth=row.auth,
            vision=row.vision,
            context_tokens=row.context_tokens,
            max_output_tokens=row.max_output_tokens,
            id=row.uid,
        )
        for row in session.scalars(
            select(LlmEndpoint).where(LlmEndpoint.user_id == user.id).order_by(LlmEndpoint.id)
        )
    }
    # Defaults first, then this project's overrides on top. Per task, an
    # override *replaces* the chain rather than extending it: merging two
    # ordered fallback lists has no answer anyone could predict, and the actual
    # request — "this project uses the cheap model for stage1" — is a
    # replacement.
    tasks: dict[str, list[str]] = {}
    for row in session.scalars(
        select(LlmTaskRoute)
        .where(LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id.is_(None))
    ):
        if row.endpoints:
            tasks[row.task] = list(row.endpoints)
    if project_id is not None:
        for row in session.scalars(
            select(LlmTaskRoute)
            .where(LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id == project_id)
        ):
            if row.endpoints:
                tasks[row.task] = list(row.endpoints)
    return AppConfig(endpoints=endpoints, tasks=tasks)


def project_overrides(session: Session, user: User, project_id: int) -> dict[str, list[str]]:
    """Only this project's overrides, with no defaults folded in.

    Separate from ``load`` because the settings screen has to show which tasks
    are actually overridden. A merged view cannot answer that — a chain that
    matches the default is indistinguishable from one that was never set, and
    the difference is exactly what the "clear this override" control acts on.
    """
    return {
        row.task: list(row.endpoints)
        for row in session.scalars(
            select(LlmTaskRoute)
            .where(LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id == project_id)
        )
        if row.endpoints
    }


def save_project_overrides(
    session: Session, user: User, project_id: int, tasks: dict[str, list[str]]
) -> None:
    """Replace this project's overrides with ``tasks``.

    A task absent from ``tasks`` has its override deleted, which is how the UI
    expresses "go back to the account default". An empty chain would have been
    ambiguous — "cleared" and "never set" would look the same to ``load``,
    which skips empty rows.

    Endpoint ids are checked against the user's registry, because an id that
    is not theirs in a chain does not fail: it shortens the fallback list, and
    nobody notices until a stage quietly uses a model they did not choose.
    """
    known = set(
        session.scalars(select(LlmEndpoint.uid).where(LlmEndpoint.user_id == user.id))
    )
    for task, chain in tasks.items():
        if task not in KNOWN_TASKS:
            raise ValueError(f"unknown task {task!r}")
        for endpoint_id in chain:
            if endpoint_id not in known:
                raise ValueError(
                    f"task {task!r} routes to {endpoint_id!r}, which is not one of your endpoints"
                )

    existing = {
        row.task: row
        for row in session.scalars(
            select(LlmTaskRoute)
            .where(LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id == project_id)
        )
    }
    for task, chain in tasks.items():
        row = existing.pop(task, None)
        if not chain:
            continue  # nothing to override; falls through to the account default
        if row is None:
            session.add(
                LlmTaskRoute(
                    user_id=user.id, project_id=project_id, task=task, endpoints=list(chain)
                )
            )
        else:
            row.endpoints = list(chain)
    for row in existing.values():
        session.delete(row)
    session.flush()


def save(session: Session, user: User, cfg: AppConfig) -> None:
    """Replace this user's registry with ``cfg``, which is keyed by endpoint id.

    Validated first, so a config that could not run is never stored — the same
    guarantee appconfig.save gave the file. An id in a chain that is not one of
    the endpoints would otherwise just shorten the fallback list, and nobody
    would notice until a stage quietly used a model they never chose.

    Replace rather than merge: the settings screen sends the whole registry, and
    a merge would make deleting an endpoint impossible to express.

    An id already stored is that endpoint, edited: every column may change,
    its name included, and the row, its key and every route to it stay. An id
    not stored yet is a new endpoint, created under that id. A stored endpoint
    whose id is absent is deleted, and what referred to it goes with it: its
    key, and its place in every project's routes, where it would otherwise sit
    as an id that resolves to nothing.
    """
    cfg.validate()

    existing = {
        row.uid: row
        for row in session.scalars(select(LlmEndpoint).where(LlmEndpoint.user_id == user.id))
    }
    new_ids = [i for i in cfg.endpoints if i not in existing]
    for endpoint_id in new_ids:
        # An id arriving for the first time is one a client made up. It is
        # held to the one spelling ids are compared in, so that an endpoint's
        # name, or anything else, cannot be passed off as one.
        if not is_endpoint_id(endpoint_id):
            raise ValueError(f"{endpoint_id!r} is not an endpoint id")
    if new_ids and session.scalar(
        select(LlmEndpoint.id).where(LlmEndpoint.uid.in_(new_ids)).limit(1)
    ) is not None:
        # An id is unique across everyone's endpoints. One that exists and is
        # not this user's is refused rather than answered with whose it is.
        raise ValueError("an endpoint id in this request is already in use")

    removed = [row for uid, row in existing.items() if uid not in cfg.endpoints]
    if removed:
        gone = {row.uid for row in removed}
        for key in session.scalars(
            select(ProviderKey).where(
                ProviderKey.user_id == user.id, ProviderKey.endpoint.in_(gone)
            )
        ):
            session.delete(key)
        # And the headers its requests carried, which are credentials too and
        # are filed under the same id.
        for header in session.scalars(
            select(EndpointHeader).where(
                EndpointHeader.user_id == user.id, EndpointHeader.endpoint.in_(gone)
            )
        ):
            session.delete(header)
        # Project routes are not part of ``cfg``, which carries the account's
        # own. The deleted endpoint is taken out of them here, and a route
        # left with nothing is removed, so the task falls back to the default.
        for route in session.scalars(
            select(LlmTaskRoute).where(
                LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id.is_not(None)
            )
        ):
            kept = [i for i in route.endpoints if i not in gone]
            if len(kept) == len(route.endpoints):
                continue
            if kept:
                route.endpoints = kept
            else:
                session.delete(route)
        for row in removed:
            session.delete(row)

    # Names are unique per user in the database, and one save can hand a name
    # from one endpoint to another: delete "local" and add a new "local", or
    # swap two names. Rows are written in whatever order the session chooses,
    # so each step that frees a name is flushed before the step that takes it.
    session.flush()
    renamed = [
        row for uid, row in existing.items()
        if uid in cfg.endpoints and row.name != cfg.endpoints[uid].name
    ]
    for row in renamed:
        # A name no endpoint can be given (validate refuses one that starts
        # with a space), held for the length of this function.
        row.name = f" {row.uid}"
    if renamed:
        session.flush()

    for endpoint_id, ep in cfg.endpoints.items():
        row = existing.get(endpoint_id)
        if row is None:
            session.add(
                LlmEndpoint(
                    uid=endpoint_id,
                    user_id=user.id,
                    name=ep.name,
                    kind=ep.kind,
                    model=ep.model,
                    base_url=ep.base_url,
                    auth=ep.auth,
                    vision=ep.vision,
                    context_tokens=ep.context_tokens,
                    max_output_tokens=ep.max_output_tokens,
                )
            )
        else:
            # Updated in place: the row is the endpoint, and its key and every
            # route name it by its id.
            row.name = ep.name
            row.kind, row.model, row.base_url = ep.kind, ep.model, ep.base_url
            row.auth, row.vision = ep.auth, ep.vision
            row.context_tokens = ep.context_tokens
            row.max_output_tokens = ep.max_output_tokens

    # Account-wide rows only. Without the project_id filter this would delete
    # every project override the moment anyone saved the settings screen.
    routes = {
        row.task: row
        for row in session.scalars(
            select(LlmTaskRoute)
            .where(LlmTaskRoute.user_id == user.id, LlmTaskRoute.project_id.is_(None))
        )
    }
    for task, chain in cfg.tasks.items():
        row = routes.pop(task, None)
        if row is None:
            session.add(
                LlmTaskRoute(user_id=user.id, project_id=None, task=task, endpoints=list(chain))
            )
        else:
            row.endpoints = list(chain)
    for row in routes.values():
        session.delete(row)

    session.flush()


def new_id() -> str:
    """An id for an endpoint that is about to be created."""
    return new_uid()


def id_named(cfg: AppConfig, name: str) -> str | None:
    """The id of the endpoint a person calls ``name``, if they have one."""
    return next((i for i, ep in cfg.endpoints.items() if ep.name == name), None)


def is_configured(session: Session, user: User) -> bool:
    """Whether this user has any endpoint at all — what onboarding completion
    actually rests on, and cheaper than building the whole config to ask."""
    return session.scalar(
        select(LlmEndpoint.id).where(LlmEndpoint.user_id == user.id).limit(1)
    ) is not None
