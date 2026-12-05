"""What each member of a project may do beyond reading it.

A membership used to be everything short of sharing. It is now the right to
read, with four separate grants on top: write, archive, delete and settings.
An invitation carries the same four, fixed when it is offered.

Nobody loses anything here. An existing member could change the project's
content, so they keep ``can_write``; they could not change its settings or
remove it, so they gain neither. An owner's row gets all four. Invitations
already out were offers of what membership then meant, so they carry
``can_write`` too.

Revision ID: 0025
Revises: 0024
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_COLUMNS = ("can_write", "can_archive", "can_delete", "can_settings")


def upgrade() -> None:
    for table in ("project_member", "project_invitation"):
        for column in _COLUMNS:
            op.add_column(table, sa.Column(
                column, sa.Boolean(), nullable=False, server_default=sa.false()))
    member = sa.table("project_member", sa.column("role", sa.String),
                      *(sa.column(c, sa.Boolean) for c in _COLUMNS))
    op.execute(member.update().values(can_write=True))
    op.execute(member.update().where(member.c.role == "owner").values(
        can_archive=True, can_delete=True, can_settings=True))
    invitation = sa.table("project_invitation", sa.column("can_write", sa.Boolean))
    op.execute(invitation.update().values(can_write=True))


def downgrade() -> None:
    for table in ("project_member", "project_invitation"):
        for column in _COLUMNS:
            op.drop_column(table, column)
