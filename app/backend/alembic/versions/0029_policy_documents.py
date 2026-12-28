"""A project says whether its documents may be shared, and who agreed to share.

``documents`` is a fourth answer beside the three a project already gives
about the shared library: whether the files themselves (a data sheet, an
application note, a vendor's drawing) go with what it contributes, or stay in
the project and are only named. Every existing project gets the closed answer.
None of them was asked, and a document may be under terms that what was read
from it is not.

``consent_by`` is who agreed to the statement. The statement now has the
person say that what the project contributes is theirs to share, and an
agreement with no name on it is nobody's. Existing agreements stay as they
are, with nobody named: they were to an earlier wording, which the app no
longer counts as agreement to this one, so each of those projects is asked
again and the name is recorded then.

Revision ID: 0029
Revises: 0028
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_policy",
        sa.Column("documents", sa.String(32), nullable=False, server_default="keep_in_project"),
    )
    op.add_column("project_policy", sa.Column("consent_by", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_project_policy_consent_by", "project_policy", "users", ["consent_by"], ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_project_policy_consent_by", "project_policy", type_="foreignkey")
    op.drop_column("project_policy", "consent_by")
    op.drop_column("project_policy", "documents")
