"""Which privilege each project route needs.

A member's row is the right to read. Anything that changes a project needs a
grant on top of it (projectacl.PRIVILEGES), and this table is where each route
says which one. It is a table rather than a check written into each handler
because the handlers are where it gets forgotten: forty routes change a
project, and the one added next month would be the one with no check, reading
exactly like the rest.

So the rule is enforced from here in two ways. Reading needs no entry: GET and
HEAD are a member's by right. Every other method on a route under a project
must have one, and ``required`` raises for a route that has none, which stops
the app from starting. A new route cannot be added without deciding.

``READ`` on a method that is not GET is a statement, not a default: the route
changes only the caller's own state (their identity, credential or routing for
this project), or is something reading itself needs (decrypting the project,
bringing a checkout up to date).

``OWNER`` routes are the owner's alone and are not grantable. Their handlers
check as well, as the settings ones do: the table is what cannot be forgotten,
not the only place the rule is written.
"""

from __future__ import annotations

from .projectacl import ARCHIVE, DELETE, PRIVILEGES, SETTINGS, WRITE  # noqa: F401

READ = "read"
OWNER = "owner"

PREFIX = "/api/projects/{project_id}"

_SAFE = {"GET", "HEAD", "OPTIONS"}

#: ``(method, path below PREFIX)`` to what it needs.
ROUTES: dict[tuple[str, str], str] = {
    # Reading itself: a sealed project has to be opened to be read, anyone in
    # it may put it away again, and a checkout is brought up to date by pulling.
    ("POST", "/open"): READ,
    ("POST", "/seal"): READ,
    ("POST", "/git/pull"): READ,
    # How the browser may be handed a file already in the project. The verdict
    # is the server's own, about bytes it read itself.
    ("POST", "/blob/inspect"): READ,
    # What accepting a finding would write. Nothing is changed.
    ("POST", "/acceptance/preview"): READ,
    # The caller's own, for this project: nobody else's are touched.
    ("PUT", "/git/identity"): READ,
    ("PUT", "/git/credential"): READ,
    ("PUT", "/routing"): READ,

    # Who is on the project and what they may do.
    ("POST", "/members"): OWNER,
    ("PUT", "/members/{user_id}"): OWNER,
    ("DELETE", "/members/{user_id}"): OWNER,
    ("DELETE", "/invitations/{invitation_id}"): OWNER,

    # The project's own settings, which apply to everyone on it.
    ("PUT", "/git/remote"): SETTINGS,
    ("PUT", "/git/push-policy"): SETTINGS,
    ("PUT", "/idle-seal"): SETTINGS,
    ("PUT", "/policy"): SETTINGS,

    # Content: files, history, the conversations kept in the project, and
    # everything that runs and writes its results there.
    ("POST", "/blob-pointers/register"): WRITE,
    ("POST", "/git/commit"): WRITE,
    ("POST", "/git/push"): WRITE,
    ("PUT", "/boards/{board}/config"): WRITE,
    ("POST", "/lifecycle"): WRITE,
    # Accepting a finding writes project.yaml. The assessment is asked for
    # only on the way to accepting one, with the caller's own model.
    ("POST", "/acceptance"): WRITE,
    ("POST", "/acceptance/assess"): WRITE,
    ("PUT", "/files/{name:path}"): WRITE,
    ("DELETE", "/files/{name:path}"): WRITE,
    ("POST", "/files/move"): WRITE,
    ("POST", "/uploads"): WRITE,
    ("POST", "/folders"): WRITE,
    ("POST", "/libraries/symbols/{library}/remove"): WRITE,
    ("PUT", "/llm-ignore"): WRITE,
    ("PUT", "/references"): WRITE,
    ("POST", "/components"): WRITE,
    ("POST", "/components/{mpn}/update"): WRITE,
    ("DELETE", "/components/{mpn}"): WRITE,
    ("POST", "/conversations"): WRITE,
    ("POST", "/conversations/{filename}/archive"): WRITE,
    ("DELETE", "/conversations/{filename}/messages/{index}"): WRITE,
    ("POST", "/conversations/{filename}/messages"): WRITE,
    ("POST", "/conversations/{filename}/attachments"): WRITE,
    ("POST", "/conversations/{filename}/chat"): WRITE,
    ("POST", "/chat/{turn_id}/cancel"): WRITE,
    ("POST", "/chat/{turn_id}/approvals/{call_id}"): WRITE,
    ("POST", "/kicad/open"): WRITE,
    ("POST", "/proposals/{proposal_id}"): WRITE,
    ("POST", "/stages/{stage_name}"): WRITE,
    ("POST", "/release"): WRITE,
    ("POST", "/review-panel"): WRITE,
    ("POST", "/pipeline"): WRITE,
}

_REFUSALS = {
    OWNER: "only the owner of this project can do that",
    WRITE: "your access to this project is read-only; its owner can grant you write access",
    SETTINGS: "changing this project's settings needs the settings privilege, "
              "which its owner can grant you",
    ARCHIVE: "archiving this project needs the archive privilege, which its owner can grant you",
    DELETE: "deleting this project needs the delete privilege, which its owner can grant you",
}


class Unclassified(RuntimeError):
    """A route that changes a project and has not said what it needs."""


def required(method: str, path: str) -> str | None:
    """What ``method`` on the route template ``path`` needs, or None when the
    route is not a project's or only reads one."""
    if path != PREFIX and not path.startswith(PREFIX + "/"):
        return None
    method = method.upper()
    if method in _SAFE:
        return None
    try:
        return ROUTES[(method, path[len(PREFIX):])]
    except KeyError:
        raise Unclassified(
            f"{method} {path} changes a project and has no entry in projectrights.ROUTES; "
            "say which privilege it needs") from None


def refusal(privilege: str) -> str:
    return _REFUSALS[privilege]
