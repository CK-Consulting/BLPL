"""The installation's settings, for the admin side to show.

A list written out by hand, not a dump of the environment. The environment
holds the database password, the server key and every provider's API key
beside the settings worth showing, and a screen built by iterating it would
be one renamed variable away from printing a secret. So a setting appears
here only because someone added it by name, and ``SETTINGS`` refuses a name
that looks like it holds one.

Everything listed is read from the environment when the server starts, which
is why none of it can be changed from here yet: the answer to "where do I
change this" is the deployment's environment and a restart, and the screen
says so rather than offering a field that would not take effect. Settings
that can change while the server runs will be the ones this module learns to
write.

Each belongs to a category, the same ones an admin can be granted
(instanceroles.CATEGORIES), plus two that are nobody's to change from inside
the app: ``access`` (who gets in) and ``deployment`` (where things are).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from . import instanceroles

ACCESS = "access"
DEPLOYMENT = "deployment"
CATEGORIES = (*instanceroles.CATEGORIES, ACCESS, DEPLOYMENT)

_SECRET_WORDS = ("KEY", "SECRET", "TOKEN", "PASS", "CREDENTIAL")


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

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"{self.name}: not a category: {self.category}")
        if any(word in self.name for word in _SECRET_WORDS):
            raise ValueError(f"{self.name} looks like a secret and must not be listed")


SETTINGS: tuple[Setting, ...] = (
    Setting("BLPL_UPLOAD_MAX_MB", instanceroles.STORAGE, "100",
            "The largest single file an upload may carry, in megabytes. The web "
            "server in front has its own request limit, which must be at least this."),
    Setting("BLPL_ATTACHMENT_BUDGET_BYTES", instanceroles.STORAGE, "16777216",
            "How much a conversation's attachments may total, in bytes, before "
            "more are refused."),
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
            "How long the admin interface stays open without a request."),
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


def effective(env: Mapping[str, str] | None = None) -> list[dict]:
    """Every listed setting with the value in force and where it came from."""
    env = os.environ if env is None else env
    out = []
    for s in SETTINGS:
        raw = env.get(s.name)
        is_set = raw is not None and raw.strip() != ""
        out.append({
            "name": s.name, "category": s.category, "about": s.about,
            "value": raw.strip() if is_set else s.default,
            "source": "environment" if is_set else "default",
            # None of these is re-read while the server runs.
            "applies": "restart",
        })
    return out
