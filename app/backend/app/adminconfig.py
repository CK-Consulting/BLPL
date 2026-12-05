"""The installation's settings, for the admin side to show.

A list written out by hand, not a dump of the environment. The environment
holds the database password, the server key and every provider's API key
beside the settings worth showing, and a screen built by iterating it would
be one renamed variable away from printing a secret. So a setting appears
here only because someone added it by name, and ``SETTINGS`` refuses a name
that looks like it holds one.

Most of what is listed is read from the environment when the server starts.
For those the answer to "where do I change this" is the deployment's
environment and a restart, and the screen says so rather than offering a
field that would not take effect.

A few are **live**: the code that uses them asks this module each time, so a
value an administrator sets takes effect at once. Those carry bounds
(``Setting.live``). A value set from the admin side is kept in
``settings.json`` in the admin repository (see adminrepo), over the
environment, and the commit that changed it is the record of who and when.
A live setting is only one whose every reader goes through ``number()``; a
setting that some code still reads from the environment at import must not
be marked live, or the screen would accept a value that half the server
ignores.

Each belongs to a category, the same ones an admin can be granted
(instanceroles.CATEGORIES), plus two that are nobody's to change from inside
the app: ``access`` (who gets in) and ``deployment`` (where things are).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Mapping

from . import adminrepo, instanceroles

ACCESS = "access"
DEPLOYMENT = "deployment"
CATEGORIES = (*instanceroles.CATEGORIES, ACCESS, DEPLOYMENT)

_SECRET_WORDS = ("KEY", "SECRET", "TOKEN", "PASS", "CREDENTIAL")


logger = logging.getLogger(__name__)


class NotLive(ValueError):
    """The setting is read at start and cannot be changed from here."""


class OutOfRange(ValueError):
    pass


@dataclass(frozen=True)
class Setting:
    name: str
    category: str
    #: What the server uses when the variable is unset, as it would be shown.
    #: Empty only where unset really means "none": a limit the code falls
    #: back to must be written here, or the page reports "not set" for a
    #: limit that is being enforced (Codex, PR #149).
    default: str
    about: str
    #: (lowest, highest) whole number an administrator may set, for a setting
    #: that takes effect while the server runs. None: read at start.
    live: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"{self.name}: not a category: {self.category}")
        if any(word in self.name for word in _SECRET_WORDS):
            raise ValueError(f"{self.name} looks like a secret and must not be listed")


SETTINGS: tuple[Setting, ...] = (
    Setting("BLPL_UPLOAD_MAX_MB", instanceroles.STORAGE, "100",
            "The largest single file an upload may carry, in megabytes. The web "
            "server in front refuses any request over 512 MB before this is asked.",
            live=(1, 500)),
    Setting("BLPL_ATTACHMENT_BUDGET_BYTES", instanceroles.STORAGE, "16777216",
            "How much a conversation's attachments may total, in bytes, before "
            "more are refused.", live=(1024 * 1024, 256 * 1024 * 1024)),
    Setting("BLPL_FETCH_MAX_MB", instanceroles.STORAGE, "50",
            "The largest file a run may fetch from outside, in megabytes."),
    Setting("BLPL_FETCH_HELD_MAX_MB", instanceroles.STORAGE, "500",
            "How much fetched material may be held awaiting inspection."),

    Setting("BLPL_SANDBOX_HTTP_PROXY", instanceroles.NETWORK, "",
            "The egress proxy runs reach the internet through. Unset, runs are "
            "not confined to the allowed hosts."),
    Setting("BLPL_GIT_ALLOWED_PROTOCOLS", instanceroles.NETWORK, "https:ssh",
            "The protocols a project's git remote may use."),
    Setting("BLPL_FETCH_MAX_PER_RUN", instanceroles.NETWORK, "2",
            "How many fetches one run may have in flight."),
    Setting("BLPL_FETCH_MAX_CONCURRENT", instanceroles.NETWORK, "8",
            "How many fetches the server runs at once, across all runs."),
    Setting("BLPL_FETCH_DEADLINE_S", instanceroles.NETWORK, "120",
            "How long one fetch may take, in seconds."),

    Setting("BLPL_RUNS_IN_WORKSPACE", instanceroles.SANDBOX, "",
            "Whether runs execute in a per-project workspace container."),
    Setting("BLPL_FILES_VIA_WORKSPACE", instanceroles.SANDBOX, "",
            "Whether project files are read and written through the workspace."),
    Setting("BLPL_PROJECT_MOUNT", instanceroles.SANDBOX, "",
            "Whether this server has the projects directory mounted (absent "
            "means it reaches files only through workspaces)."),
    Setting("BLPL_WORKSPACE_IMAGE", instanceroles.SANDBOX, "blpl-workspace:dev",
            "The image workspaces are started from."),
    Setting("BLPL_SANDBOX_RUNTIME", instanceroles.SANDBOX, "",
            "The container runtime workspaces use."),
    Setting("BLPL_SANDBOX_IDLE_S", instanceroles.SANDBOX, "3600",
            "How long a project may sit idle before it is sealed again, in "
            "seconds, where the project has not set its own limit."),

    Setting("BLPL_QUARANTINE_REQUIRE_SCAN", instanceroles.QUARANTINE, "",
            "Whether a file that could not be scanned is held, not released."),
    Setting("BLPL_CLAMD_HOST", instanceroles.QUARANTINE, "",
            "The virus scanner's host. Unset, files are recorded as unscanned."),
    Setting("BLPL_CLAMD_PORT", instanceroles.QUARANTINE, "3310",
            "The virus scanner's port."),

    Setting("BLPL_SUPER_ADMIN", ACCESS, "",
            "The super admin's verified email. Only this account can make admins."),
    Setting("BLPL_ADMIN_EMAILS", ACCESS, "",
            "The older setting: each address is an admin who may change network "
            "access and blob storage."),
    Setting("BLPL_ADMIN_IDLE_MINUTES", ACCESS, "15",
            "How long the admin interface stays open without a request, in minutes.",
            live=(5, 120)),
    Setting("BLPL_CLERK_ISSUER", ACCESS, "",
            "The Clerk instance sign-in is checked against."),
    Setting("BLPL_WEBAUTHN_RP_ID", ACCESS, "",
            "The domain passkeys are bound to. Changing it breaks every enrolled passkey."),
    Setting("BLPL_WEBAUTHN_ORIGIN", ACCESS, "",
            "The origin passkey ceremonies are accepted from."),

    Setting("BLPL_PUBLIC_URL", DEPLOYMENT, "",
            "The address people reach this server at. Invitation emails build "
            "their links from it."),
    Setting("BLPL_LOG_LEVEL", DEPLOYMENT, "PERF", "How much the server logs."),
    Setting("BLPL_LOG_RETAIN_DAYS", DEPLOYMENT, "30", "How long logs are kept."),
    Setting("BLPL_DATA_ROOT", DEPLOYMENT, "/app/data", "Where the server keeps its data."),
    Setting("BLPL_PROJECTS_ROOT", DEPLOYMENT, "projects, under the data root",
            "Where project checkouts live."),
    Setting("BLPL_MODULES_ROOT", DEPLOYMENT, "", "The shared component library's checkout."),
)


BY_NAME = {s.name: s for s in SETTINGS}

# (mtime_ns, size) of settings.json when it was last parsed, and what it held.
# Every reader of a live setting comes through here, some of them per request,
# and the worker is a second process: the file is the shared state, and a stat
# is what keeps reading it cheap.
_seen: tuple[tuple[int, int] | None, dict[str, int]] = (None, {})


def _in_range(setting: Setting, value) -> bool:
    return (setting.live is not None and isinstance(value, int)
            and not isinstance(value, bool)
            and setting.live[0] <= value <= setting.live[1])


def overrides() -> dict[str, int]:
    """What administrators have set, keeping only what is valid now.

    The file can be edited by hand or arrive from the repository's remote,
    so it is checked on every load exactly as a value typed into the screen
    is: an unknown name, a setting that is not live, or a number out of range
    is ignored (and logged), not obeyed.
    """
    global _seen
    path = adminrepo.root() / adminrepo.SETTINGS
    try:
        st = path.stat()
    except OSError:
        _seen = (None, {})
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    if _seen[0] == stamp:
        return _seen[1]
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("admin settings: %s is unreadable (%s); using none of it", path, exc)
        text = None
    kept = _valid(text)
    _seen = (stamp, kept)
    return kept


def _valid(text: str | None) -> dict[str, int]:
    """The settings in a settings.json's text that may be obeyed."""
    kept: dict[str, int] = {}
    try:
        data = json.loads(text) if text is not None else {}
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except ValueError as exc:
        logger.error("admin settings: settings.json is unreadable (%s); using none of it", exc)
        data = {}
    for name, value in data.items():
        setting = BY_NAME.get(name)
        if setting is None or not _in_range(setting, value):
            logger.error("admin settings: ignoring %s=%r", name, value)
            continue
        kept[name] = value
    return kept


def number(name: str, fallback: int) -> int:
    """A live setting's value: what an administrator set, else ``fallback``,
    which is whatever the caller already worked out from the environment."""
    return overrides().get(name, fallback)


def change(name: str, value: int | None, *, by: str) -> str | None:
    """Set a live setting, or with None go back to the deployment's value.

    Returns the commit that recorded it, or None when nothing changed.
    """
    setting = BY_NAME.get(name)
    if setting is None:
        raise LookupError(f"no such setting: {name}")
    if setting.live is None:
        raise NotLive(f"{name} is read when the server starts: change it in the "
                      "deployment's environment and restart")
    if value is not None and not _in_range(setting, value):
        raise OutOfRange(f"{name} must be a whole number from {setting.live[0]} "
                         f"to {setting.live[1]}")

    def mutate(text: str | None):
        # From the file as it is now, under the writer's lock: not from the
        # cached view, which another save may already have overtaken.
        current = _valid(text)
        before = current.get(name)
        if value is None:
            current.pop(name, None)
            return current, f"{name}: back to the deployment's value (was {before})"
        current[name] = value
        return current, (f"{name}: {before} to {value}" if before is not None
                         else f"{name}: set to {value}")

    return adminrepo.update(adminrepo.SETTINGS, mutate, by=by)


def effective(env: Mapping[str, str] | None = None) -> list[dict]:
    """Every listed setting with the value in force and where it came from."""
    env = os.environ if env is None else env
    set_here = overrides()
    out = []
    for s in SETTINGS:
        raw = env.get(s.name)
        is_set = raw is not None and raw.strip() != ""
        deployment = raw.strip() if is_set else s.default
        row = {
            "name": s.name, "category": s.category, "about": s.about,
            "value": deployment,
            "source": "environment" if is_set else "default",
            "applies": "restart" if s.live is None else "now",
        }
        if s.live is not None:
            row["min"], row["max"] = s.live
            # What it goes back to if the admin's value is removed.
            row["deployment_value"] = deployment
            if s.name in set_here:
                row["value"], row["source"] = str(set_here[s.name]), "admin"
        out.append(row)
    return out
