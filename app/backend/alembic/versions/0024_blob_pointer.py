"""Pointers: the names this server issues for files kept in blob storage.

A project's blobs.json names a file by pointer; the hash it stands for is
here, with the project it was issued to (null for the shared library), who
registered it and when. Rows are never updated.

Revision ID: 0024
Revises: 0023
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "blob_pointer",
        sa.Column("pointer", sa.String(length=72), primary_key=True),
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_blob_pointer_project_id", "blob_pointer", ["project_id"])
    op.create_index("ix_blob_pointer_sha256", "blob_pointer", ["sha256"])


def downgrade() -> None:
    op.drop_index("ix_blob_pointer_sha256", table_name="blob_pointer")
    op.drop_index("ix_blob_pointer_project_id", table_name="blob_pointer")
    op.drop_table("blob_pointer")
