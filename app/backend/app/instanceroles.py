"""Who administers this installation, and what each of them may change.

Two roles, and they are not the same kind of thing.

The **super admin** is named by the deployment, in ``BLPL_SUPER_ADMIN``: one
verified email, set by whoever can edit the server's environment. It is not a
row anyone can grant, because the question "who may make administrators" has
to bottom out somewhere that an administrator cannot reach from inside the
app. There is exactly one, it holds every privilege, and it is the only
account that may grant or take away the other role.

An **admin** is an account the super admin granted the role to. The role by
itself is the right to *see* the admin side: configuration, diagnostics, who
has which role. Changing anything needs a privilege on top, one per category
of configuration (``CATEGORIES``), in the same shape as a project's
collaborators: reading is the baseline, and everything else was a decision.

``BLPL_ADMIN_EMAILS`` is the older, coarser setting and still works: an address
in it is an admin holding the two categories that list used to cover (network
access and blob storage). It is read from the environment on every check and
cannot be edited here, so the listing marks such an admin as coming from the
deployment.

Every grant, change and removal is written to ``instance_admin_event`` with
who did it. The emails are copied into the event rather than joined, so the
record still says who after an account is gone.
"""

from __future__ import annotations

import os
from typing import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import egress
from .models import InstanceAdmin, InstanceAdminEvent, User

SUPER_ADMIN = "super_admin"
ADMIN = "admin"

NETWORK = "network"
STORAGE = "storage"
LLM = "llm"
SANDBOX = "sandbox"
QUARANTINE = "quarantine"
#: The categories of configuration an admin can be allowed to change. Roles
#: themselves are not one: only the super admin changes who administers.
CATEGORIES = (NETWORK, STORAGE, LLM, SANDBOX, QUARANTINE)

#: What an address in BLPL_ADMIN_EMAILS could always do.
_LEGACY = (NETWORK, STORAGE)


class NotTheSuperAdmin(PermissionError):
    """Someone other than the super admin tried to change who administers."""


class UnknownCategory(ValueError):
    """A name that is not a configuration category. Refused rather than
    dropped: a typo must not read as a grant that was quietly not made."""


def _real(user: User | None) -> bool:
    """A signed-in account with an address. A placeholder for an address that
    was only ever invited is nobody's administrator, whatever it says."""
    return user is not None and user.clerk_user_id is not None and bool(user.email)


def super_admin_email(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return (env.get("BLPL_SUPER_ADMIN") or "").strip().lower()


def is_super_admin(user: User | None, env: Mapping[str, str] | None = None) -> bool:
    """The account whose verified email BLPL_SUPER_ADMIN names. Nobody when
    it is unset: an installation with no super admin has no way to make
    admins, which is the safe reading of a setting nobody made."""
    named = super_admin_email(env)
    return bool(named) and _real(user) and user.email.strip().lower() == named


def _row(session: Session, user: User) -> InstanceAdmin | None:
    return session.scalar(select(InstanceAdmin).where(InstanceAdmin.user_id == user.id))


def _clean(privileges) -> list[str]:
    wanted = set(privileges or ())
    unknown = wanted - set(CATEGORIES)
    if unknown:
        raise UnknownCategory(f"not a configuration category: {', '.join(sorted(unknown))}")
    return [c for c in CATEGORIES if c in wanted]


def role_of(session: Session, user: User | None,
            env: Mapping[str, str] | None = None) -> str | None:
    if not _real(user):
        return None
    if is_super_admin(user, env):
        return SUPER_ADMIN
    if _row(session, user) is not None or egress.is_admin(user, env):
        return ADMIN
    return None


def privileges_of(session: Session, user: User | None,
                  env: Mapping[str, str] | None = None) -> list[str]:
    """The categories this account may change. A granted set and the legacy
    environment set add up; neither takes anything from the other."""
    if not _real(user):
        return []
    if is_super_admin(user, env):
        return list(CATEGORIES)
    held: set[str] = set()
    row = _row(session, user)
    if row is not None:
        held |= set(row.privileges or ())
    if egress.is_admin(user, env):
        held |= set(_LEGACY)
    return [c for c in CATEGORIES if c in held]


def is_admin(session: Session, user: User | None,
             env: Mapping[str, str] | None = None) -> bool:
    """May see the admin side at all."""
    return role_of(session, user, env) is not None


def can(session: Session, user: User | None, category: str,
        env: Mapping[str, str] | None = None) -> bool:
    if category not in CATEGORIES:
        raise UnknownCategory(f"not a configuration category: {category}")
    return category in privileges_of(session, user, env)


def _event(session: Session, actor: User, target: User, action: str, detail: str) -> None:
    session.add(InstanceAdminEvent(
        actor_email=actor.email or "", target_email=target.email or "",
        action=action, detail=detail))


def grant(session: Session, actor: User, target: User, privileges,
          env: Mapping[str, str] | None = None) -> list[str]:
    """Make ``target`` an admin holding exactly ``privileges``, or replace
    what an admin holds. The whole set, so taking one away and adding another
    are one call and one event."""
    if not is_super_admin(actor, env):
        raise NotTheSuperAdmin(actor.email or str(actor.id))
    if not _real(target):
        raise LookupError("only an account that has signed in can administer")
    if is_super_admin(target, env):
        raise ValueError("the super admin already holds every privilege")
    held = _clean(privileges)
    row = _row(session, target)
    if row is None:
        session.add(InstanceAdmin(user_id=target.id, privileges=held, granted_by=actor.id))
        _event(session, actor, target, "granted", ", ".join(["read", *held]))
    elif list(row.privileges or ()) != held:
        before = ", ".join(["read", *(row.privileges or ())])
        row.privileges = held
        row.granted_by = actor.id
        _event(session, actor, target, "changed", f"{before} to {', '.join(['read', *held])}")
    session.flush()
    return held


def revoke(session: Session, actor: User, target: User,
           env: Mapping[str, str] | None = None) -> bool:
    if not is_super_admin(actor, env):
        raise NotTheSuperAdmin(actor.email or str(actor.id))
    row = _row(session, target)
    if row is None:
        return False
    session.delete(row)
    _event(session, actor, target, "revoked", "")
    session.flush()
    return True


def listing(session: Session, env: Mapping[str, str] | None = None) -> dict:
    """Everyone who administers, for the admin side to show. The super admin
    is reported by address even before that account has signed in: an
    installation should be able to see who it is waiting for."""
    out = []
    for user in session.scalars(select(User).where(User.clerk_user_id.is_not(None))
                                .order_by(User.email)):
        role = role_of(session, user, env)
        if role != ADMIN:
            continue
        out.append({
            "id": user.id, "email": user.email, "role": role,
            "privileges": privileges_of(session, user, env),
            # Granted here, and so changeable here, or named by the deployment.
            "granted": _row(session, user) is not None,
            "from_environment": egress.is_admin(user, env),
        })
    events = session.scalars(select(InstanceAdminEvent).order_by(
        InstanceAdminEvent.at.desc(), InstanceAdminEvent.id.desc()).limit(100))
    return {
        "super_admin": super_admin_email(env) or None,
        "categories": list(CATEGORIES),
        "admins": out,
        "events": [{"by": e.actor_email, "who": e.target_email, "action": e.action,
                    "detail": e.detail, "at": e.at} for e in events],
    }
