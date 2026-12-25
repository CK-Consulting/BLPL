"""An endpoint has an id, and its name is only what a person calls it.

An LLM endpoint was identified by its name everywhere: a task route was a list
of names, a stored key was filed under the name and sealed with the name as its
associated data, and the API took the name in its paths. A name is something a
person types and later wants to change. Changing one left the key filed under
the old name, where nothing would look for it again, and left every project
route pointing at an endpoint that no longer existed, which the resolver skips
without a word.

Each endpoint now has ``uid``, a UUID that never changes, and everything that
refers to an endpoint refers to that:

- ``llm_task_route.endpoints`` becomes a list of uids. A name in a chain that
  matches none of its owner's endpoints was already being skipped at run time;
  it is dropped here, and a chain left empty is deleted, which reads the same
  as before (the task falls back to the default chain).
- ``provider_key.endpoint`` becomes the uid. The ciphertext cannot be re-sealed
  here: it opens only with its owner's master key, which exists while they are
  signed in and unlocked. So the name it was sealed as is kept in the new
  ``sealed_as`` column and used to open it; storing the key again seals it to
  the uid.
- A key filed under a name that matches none of its owner's endpoints is left
  as it is. Nothing can reach it, as nothing could before.

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _chain(value) -> list:
    """A stored chain, whichever way the driver hands a JSON column back."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return list(value) if isinstance(value, list) else []


def upgrade() -> None:
    op.add_column("llm_endpoint", sa.Column("uid", sa.String(36), nullable=True))
    op.add_column("provider_key", sa.Column("sealed_as", sa.String(128), nullable=True))

    conn = op.get_bind()
    # (user, name) -> uid, for rewriting what referred to an endpoint by name.
    uid_of: dict[tuple[int, str], str] = {}
    for row_id, user_id, name in conn.execute(
        sa.text("SELECT id, user_id, name FROM llm_endpoint")
    ).fetchall():
        uid = str(uuid.uuid4())
        uid_of[(user_id, name)] = uid
        conn.execute(
            sa.text("UPDATE llm_endpoint SET uid = :uid WHERE id = :id"),
            {"uid": uid, "id": row_id},
        )

    for row_id, user_id, endpoints in conn.execute(
        sa.text("SELECT id, user_id, endpoints FROM llm_task_route")
    ).fetchall():
        chain = [uid_of[(user_id, n)] for n in _chain(endpoints) if (user_id, n) in uid_of]
        if chain:
            conn.execute(
                sa.text("UPDATE llm_task_route SET endpoints = :e WHERE id = :id"),
                {"e": json.dumps(chain), "id": row_id},
            )
        else:
            conn.execute(sa.text("DELETE FROM llm_task_route WHERE id = :id"), {"id": row_id})

    for row_id, user_id, name in conn.execute(
        sa.text("SELECT id, user_id, endpoint FROM provider_key")
    ).fetchall():
        uid = uid_of.get((user_id, name))
        if uid is None:
            continue
        conn.execute(
            sa.text("UPDATE provider_key SET endpoint = :uid, sealed_as = :name WHERE id = :id"),
            {"uid": uid, "name": name, "id": row_id},
        )

    op.alter_column("llm_endpoint", "uid", existing_type=sa.String(36), nullable=False)
    op.create_unique_constraint("uq_llm_endpoint_uid", "llm_endpoint", ["uid"])


def downgrade() -> None:
    conn = op.get_bind()
    name_of: dict[str, str] = {
        uid: name
        for uid, name in conn.execute(sa.text("SELECT uid, name FROM llm_endpoint")).fetchall()
    }

    for row_id, endpoints in conn.execute(
        sa.text("SELECT id, endpoints FROM llm_task_route")
    ).fetchall():
        chain = [name_of[u] for u in _chain(endpoints) if u in name_of]
        conn.execute(
            sa.text("UPDATE llm_task_route SET endpoints = :e WHERE id = :id"),
            {"e": json.dumps(chain), "id": row_id},
        )

    # A key goes back under the name it is sealed as, and only if that is
    # still its endpoint's name. The old code finds a key by its endpoint's
    # name and opens it with that name as associated data, so:
    #
    # - one stored since the upgrade is sealed as its uid and could not be
    #   opened there. It is removed: a key that is listed and fails to decrypt
    #   is worse than one that has to be entered again.
    # - one whose endpoint has been renamed since is sealed as a name the
    #   endpoint no longer has. Filed under that old name it would open for
    #   whichever endpoint carries the name now, and be sent to that
    #   endpoint's server. It is removed as well.
    conn.execute(sa.text(
        "DELETE FROM provider_key WHERE id IN ("
        "SELECT pk.id FROM provider_key pk JOIN llm_endpoint e ON pk.endpoint = e.uid "
        "WHERE pk.sealed_as IS NULL OR pk.sealed_as <> e.name)"
    ))
    conn.execute(sa.text("UPDATE provider_key SET endpoint = sealed_as WHERE sealed_as IS NOT NULL"))

    op.drop_constraint("uq_llm_endpoint_uid", "llm_endpoint", type_="unique")
    op.drop_column("provider_key", "sealed_as")
    op.drop_column("llm_endpoint", "uid")
