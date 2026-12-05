"""Administrators of the installation, and the record of who made them.

The super admin is named by the deployment (BLPL_SUPER_ADMIN) and has no row.
An admin is a row here, holding the configuration categories it may change;
with none, it reads. Every grant, change and removal is an event.

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instance_admin",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("privileges", sa.JSON(), nullable=False),
        sa.Column("granted_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "instance_admin_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_email", sa.String(320), nullable=False, server_default=""),
        sa.Column("target_email", sa.String(320), nullable=False, server_default=""),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("detail", sa.String(400), nullable=False, server_default=""),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("instance_admin_event")
    op.drop_table("instance_admin")
