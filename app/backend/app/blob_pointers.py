"""Issuing and resolving pointers to files kept in blob storage.

See models.BlobPointer for why a manifest names a file by pointer. This is
the only place a pointer is made and the only place one is turned back into a
hash, so that "which files can this project fetch" has one answer.
"""

from __future__ import annotations

import secrets
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import BlobPointer, Project

PROJECT, LIBRARY = "project", "library"


def issue(session: Session, *, project_id: int | None, sha256: str, size: int,
          path: str, source: str, user_id: int | None) -> str:
    """The pointer for these bytes in this project (``None``: the shared
    library), issued now unless the project already has one for them.

    One pointer per file per project: registering the same bytes twice gives
    the pointer back, so the record has one row to read, with who registered
    it first. The caller must have seen the bytes itself, or seen them in the
    bucket; a hash someone typed is not grounds for a pointer.
    """
    q = select(BlobPointer).where(BlobPointer.sha256 == sha256)
    q = q.where(BlobPointer.project_id.is_(None) if project_id is None
                else BlobPointer.project_id == project_id)
    row = session.execute(q.order_by(BlobPointer.created_at)).scalars().first()
    if row is not None:
        return row.pointer
    row = BlobPointer(pointer="bp_" + secrets.token_urlsafe(16), project_id=project_id,
                      sha256=sha256, size=int(size or 0), path=path[:512], source=source,
                      created_by=user_id)
    session.add(row)
    session.flush()
    return row.pointer


def resolve(session: Session, project_name: str, scope: str, pointer: str) -> str | None:
    """The hash ``pointer`` stands for, if it was issued for ``project_name``
    (scope ``project``) or for the shared library (scope ``library``)."""
    q = select(BlobPointer.sha256).where(BlobPointer.pointer == pointer)
    if scope == LIBRARY:
        q = q.where(BlobPointer.project_id.is_(None))
    elif scope == PROJECT:
        q = q.join(Project, Project.id == BlobPointer.project_id).where(Project.name == project_name)
    else:
        return None
    return session.execute(q).scalar_one_or_none()


def resolver(project_name: str) -> Callable[[str, str], str | None]:
    """What the worker hands the fetch: (scope, pointer) -> hash or None, for
    one project. Each question is its own short session; a fetch runs in a
    thread for as long as a library of models takes."""
    def ask(scope: str, pointer: str) -> str | None:
        # Late: a fetch with no pointer in it never touches the database.
        from .db import SessionFactory

        with SessionFactory() as session:
            return resolve(session, project_name, scope, pointer)

    return ask


def listing(session: Session, project_id: int) -> list[dict]:
    """A project's pointers, newest first, for its members to read. Without
    the hash: that is the one thing this table exists to keep off the page."""
    rows = session.execute(
        select(BlobPointer).where(BlobPointer.project_id == project_id)
        .order_by(BlobPointer.created_at.desc())).scalars().all()
    return [{"pointer": r.pointer, "size": r.size, "path": r.path, "source": r.source,
             "created_by": r.created_by, "created_at": r.created_at.isoformat()} for r in rows]
