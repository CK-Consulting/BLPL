"""An endpoint's requests can carry headers beside its key.

A model server with no login of its own gets put behind a proxy that has one,
and the proxy answers only a request carrying its own credential, in headers
of its own naming. An endpoint had a key and nothing else.

``endpoint_header`` holds one row per header, per endpoint, per user. The
value is a credential and is kept as ``provider_key`` keeps a key: nonce and
ciphertext, sealed under its owner's master key, nothing in the clear. The
name is in the clear, and ``name_key`` is the same name lower-cased, which is
what makes one header one row however it is capitalised.

Nothing existing changes, and there is nothing to carry over.

Revision ID: 0028
Revises: 0027
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "endpoint_header",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("endpoint", sa.String(128), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("name_key", sa.String(128), nullable=False),
        sa.Column("nonce", sa.LargeBinary(12), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.UniqueConstraint("user_id", "endpoint", "name_key",
                            name="uq_endpoint_header_user_endpoint_name"),
    )
    op.create_index("ix_endpoint_header_user", "endpoint_header", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_endpoint_header_user", table_name="endpoint_header")
    op.drop_table("endpoint_header")
