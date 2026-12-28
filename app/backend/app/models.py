"""Who exists, and which provider keys belong to them.

Two tables, and the interesting part is the ownership edge between them: a
provider key belongs to a *user*, which is the whole reason the SQLite vault had
to go. Everything else here is bookkeeping.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    false as sa_false,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_uid() -> str:
    """A fresh identity for a row that is named by one outside its table."""
    return str(uuid.uuid4())


class User(Base):
    """A person, as Clerk knows them.

    ``clerk_user_id`` is the identity, not the email: Clerk lets a user change
    their address, and several sign-in methods can land on one account. Keying
    on email would silently split or merge accounts when that happens — and a
    merge here means one user reading another's provider keys.

    The email is stored anyway, for display and for the operator to recognise a
    row, and refreshed on each sign-in.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Null for a *placeholder*: someone invited by email who has never signed in.
    # They exist so an invitation has something to point at, and are claimed by
    # the first Clerk account that proves control of the address. Nothing about a
    # placeholder is trusted — it holds an email and nothing else.
    clerk_user_id: Mapped[str | None] = mapped_column(
        String(255), unique=True, index=True, nullable=True
    )
    email: Mapped[str] = mapped_column(String(320), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    # Null until onboarding is finished. The gate reads this and nothing else,
    # so "has this user set up" is one column rather than a rule spread across
    # several tables that could disagree.
    profile_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    # The commit identity used when a project has none of its own for this
    # user (see gitidentity). Null until the user sets one; a commit with no
    # identity anywhere is refused, never signed with a placeholder.
    git_name: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    git_email: Mapped[str | None] = mapped_column(String(254), nullable=True, default=None)

    keys: Mapped[list["ProviderKey"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    endpoint_headers: Mapped[list["EndpointHeader"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    master_key: Mapped["UserMasterKey | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )
    credentials: Mapped[list["UserKeyCredential"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    endpoints: Mapped[list["LlmEndpoint"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    task_routes: Mapped[list["LlmTaskRoute"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    memberships: Mapped[list["ProjectMember"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    keypair: Mapped["UserKeypair | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )


class ProjectPolicy(Base):
    """What one project has declared about the shared component library.

    In the database rather than in the project, and that is the point rather
    than a convenience. Everything inside a project directory is proposable: the
    design assistant can offer an edit to any file there, and a person accepting
    a diff is not reading it as a permissions change. A consent setting a model
    can propose relaxing is not a consent setting. This sits where no tool can
    reach it, and only an explicit settings call moves it.

    Three declarations, and none has a silent default. A project is created with
    them stated, because "nobody asked, so we assumed the permissive thing" is
    the failure this exists to prevent.

    ``unique_components`` is the subtle one, and the reason the other two are not
    enough by themselves. A component nobody else holds is identifying by its
    mere presence: stripping a record of any mention of the project does not
    hide that somebody is designing with an exotic part. So the safe
    contribution is *enriching a record that already exists* — adding a footprint
    to a part several people already hold reveals nothing — and creating a new
    record is a separate act needing its own answer.
    """

    __tablename__ = "project_policy"
    __table_args__ = (
        UniqueConstraint("project_id", name="uq_project_policy_project"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))

    #: never | enrich_existing | ask
    contribute: Mapped[str] = mapped_column(String(32), default="never")
    #: ask | freely
    consume: Mapped[str] = mapped_column(String(32), default="ask")
    #: never_contribute | allow
    unique_components: Mapped[str] = mapped_column(String(32), default="never_contribute")
    #: keep_in_project | share. Whether the files themselves (a data sheet, a
    #: vendor's drawing) go with what is contributed. Its own answer, because a
    #: document may be under terms that what was read from it is not.
    documents: Mapped[str] = mapped_column(String(32), default="keep_in_project")

    #: The consent wording in force when this was agreed, by hash, and when.
    #: Consent to a policy that later changes is not consent to the new one, so
    #: the text is pinned; a changed hash means asking again rather than assuming
    #: the old answer still stands.
    consent_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Who agreed. The wording is a person saying they have the right to share
    #: what the project contributes and will answer for it, and an agreement
    #: with no name on it is nobody's. Each change is in the activity feed as
    #: well, which is the history; this is who stands behind it now.
    consent_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProviderKey(Base):
    """One user's API key for one configured endpoint, sealed at rest.

    Only the ciphertext and its nonce are stored — the plaintext exists in this
    process for the length of one request, on its way into a stage subprocess's
    environment. There is deliberately no column that could hold a key in the
    clear, so a stray SELECT or a pg_dump cannot leak one.

    The endpoint's id is the AES-GCM associated data (see vault.encrypt_secret),
    so a ciphertext is bound to the row it belongs to: moving the bytes from one
    endpoint to another fails authentication instead of quietly handing back the
    wrong key.
    """

    __tablename__ = "provider_key"
    __table_args__ = (
        # One key per (user, endpoint). The upsert in the settings route relies
        # on this, and without it a user could accumulate silent duplicates and
        # never know which one a run actually used.
        UniqueConstraint("user_id", "endpoint", name="uq_provider_key_user_endpoint"),
        Index("ix_provider_key_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Which endpoint: LlmEndpoint.uid, not its name and not a provider kind.
    # Two Anthropic endpoints on different accounts are different rows, which
    # is the whole point of the endpoint registry, and a key stays with its
    # endpoint when the endpoint is renamed.
    endpoint: Mapped[str] = mapped_column(String(128))
    # What the ciphertext was sealed as, when that is not ``endpoint``. Keys
    # stored while an endpoint's name was its identity are bound to that name,
    # and only their owner's master key can re-seal them, which a migration
    # does not have. The name is kept here so they still open; storing the
    # key again binds it to the id and clears this.
    sealed_as: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="keys")


class EndpointHeader(Base):
    """One header that one user's requests to one endpoint carry, sealed at rest.

    For an endpoint behind something that wants a credential of its own on
    every request: a proxy with a login, in front of a model server that has
    none. The value is a credential and is kept exactly as a key is (see
    ProviderKey): only ciphertext and nonce, sealed under its owner's master
    key, with no column that could hold it in the clear.

    The name is in the clear. It is not the secret, and the settings screen
    lists what is set while the account is locked.

    The associated data is the endpoint's id and the header's name together
    (see headerstore), so a ciphertext opens only as the header it was stored
    as: the bytes of a secret moved under another name, or another endpoint,
    fail authentication instead of being sent somewhere they were not meant
    for.
    """

    __tablename__ = "endpoint_header"
    __table_args__ = (
        # One row per header, however its name is capitalised. Header names
        # are not case-sensitive; two rows for one would both be sent, and
        # which value was read would be the receiving end's business.
        UniqueConstraint(
            "user_id", "endpoint", "name_key", name="uq_endpoint_header_user_endpoint_name"
        ),
        Index("ix_endpoint_header_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Which endpoint: LlmEndpoint.uid, as ProviderKey.endpoint is.
    endpoint: Mapped[str] = mapped_column(String(128))
    # The name as its owner typed it, which is how it is shown and sent.
    name: Mapped[str] = mapped_column(String(128))
    # The same name in the one spelling names are compared in.
    name_key: Mapped[str] = mapped_column(String(128))
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="endpoint_headers")


class GitEndpoint(Base):
    """One user's credential for one git host, sealed at rest.

    The clone dialog used to say "auth to the remote uses the deploy's git
    credentials" — credentials that had no storage, no env var, and no way to
    exist. This is their home, and it is per-user for the same reason provider
    keys are: a shared deploy credential would mean every signed-in user pushing
    and pulling as the operator, on the operator's account.

    Modeled on ProviderKey deliberately. Only ciphertext and nonce are stored,
    sealed under the user's master key with the endpoint's own name as the
    AES-GCM associated data — so a ciphertext cannot be replayed into another
    endpoint or another user, and no SELECT or pg_dump can produce a plaintext
    token. The secret is the token for HTTPS or the private key for SSH; it
    exists in this process only inside a request, on its way into a git
    subprocess's environment.

    ``host`` is what a remote URL is matched against, so the clone form never
    asks "which credential" — pasting a GitHub URL finds the GitHub row. Which
    is exactly why host is unique per user: matching is the ONLY selection
    mechanism there is, and a second credential for the same host would make
    every clone, pull and push a coin toss between identities — a wrong-account
    push being the kind of failure that looks like success. Two accounts on one
    host need a selector this app does not have; until it does, the store
    refuses the second row rather than guessing.
    """

    __tablename__ = "git_endpoint"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_git_endpoint_user_name"),
        # Host and access method: an SSH key and an HTTPS token for one host
        # are different credentials for different remotes (gitstore.method_for).
        UniqueConstraint("user_id", "host", "method", name="uq_git_endpoint_user_host_method"),
        Index("ix_git_endpoint_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    #: User-facing label: "github", "work-gitlab". The AES-GCM associated data.
    name: Mapped[str] = mapped_column(String(64))
    #: The hostname remotes are matched against: "github.com", "git.corp.example".
    host: Mapped[str] = mapped_column(String(255))
    #: https_token | ssh_key
    method: Mapped[str] = mapped_column(String(16))
    #: The username the credential belongs to. Required for HTTPS (basic auth
    #: needs one; GitLab tokens want "oauth2", GitHub accepts anything). Unused
    #: for SSH, where the key is the identity.
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_now
    )


class OpenWorkspaceRow(Base):
    """An unsealed project, recorded so a restart does not lose track of it.

    The registry in app/workspace.py is a process-local dict, which was fine for
    every path that ends in a user saying they are done. It is not fine for the
    one that matters most: if the server dies while a project is open, the dict
    dies with it, the idle sweeper has nothing to sweep, and the project stays
    **plaintext on disk indefinitely** — until somebody happens to open and lock
    it again. The encryption's whole claim is that data at rest is sealed, and a
    crash quietly suspended it.

    Recording the workspace alone would not be enough, because sealing needs the
    project key and that key is normally reachable only through a *user's* master
    key, which exists while they have a session and nowhere else. After a restart
    there is no such user. So the project key is wrapped under the server key
    (app/serverkey.py) and stored here, which is what lets the sweeper seal a
    workspace whose owner never came back.

    Be exact about what that costs, because it reads worse than it is. This row
    exists **only while the project is already plaintext on disk**, and it is
    deleted the moment the workspace is sealed. For its whole lifetime, anyone
    who could use it — the operator, someone holding the database and the server
    key — could equally just read the unsealed directory sitting next to it. The
    row adds no window; it closes one.
    """

    __tablename__ = "open_workspace"

    #: The project directory's name, and the AES-GCM associated data for the
    #: wrapped key — so a row cannot be replayed into another project.
    workspace: Mapped[str] = mapped_column(String(128), primary_key=True)
    #: Where it was unsealed to. Stored rather than recomputed because the
    #: projects root is deployment configuration and may move.
    path: Mapped[str] = mapped_column(String(1024))
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    #: The project key, sealed under the server key. Never the plaintext.
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    #: User ids currently in it. A JSON array rather than a child table: it is
    #: read and written whole, always with its row, and never queried across.
    holders: Mapped[list] = mapped_column(JSON, default=list)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    #: Drives idle sealing. Written through from the in-memory registry, but
    #: throttled — every file access touches the registry, and a write per
    #: access would put the sealing deadline on the hot path.
    last_touched: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=_now
    )


class UserMasterKey(Base):
    """One user's master key, wrapped under their passphrase.

    Only the wrapping is stored. The plaintext master key exists in this
    process's memory for the length of an unlocked session and nowhere else —
    not in this table, not on disk, and never in a response body.

    The Argon2id parameters live beside the salt because a later unlock must use
    exactly the ones the material was created with. Raising the cost for new
    users therefore does not lock out existing ones.
    """

    __tablename__ = "user_master_key"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    kdf_salt: Mapped[bytes] = mapped_column(LargeBinary(16))
    kdf_time_cost: Mapped[int] = mapped_column()
    kdf_memory_kib: Mapped[int] = mapped_column()
    kdf_parallelism: Mapped[int] = mapped_column()
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="master_key")


class UserKeyCredential(Base):
    """A second way to unwrap the same master key — the WebAuthn PRF slot.

    Empty today. It exists now because the alternative is a migration over live
    user data later: every row here wraps the *same* master key the passphrase
    wraps, so adding a passkey is an INSERT and losing one is a DELETE, with no
    provider key or project file re-encrypted either way.

    ``prf_salt`` is the input handed to the authenticator's PRF evaluation. It is
    not secret — it is the "which key" selector — but it must be stable, because
    a different salt produces a different secret and the wrapping stops opening.
    """

    __tablename__ = "user_key_credential"
    __table_args__ = (UniqueConstraint("credential_id", name="uq_credential_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(128), default="")
    # Base64url of the WebAuthn credential id.
    credential_id: Mapped[str] = mapped_column(String(512))
    # COSE public key from registration, for verifying later assertions. Not
    # what protects the master key — a forged assertion yields no PRF output, so
    # the unwrap fails regardless — but checking the signature stops this
    # endpoint being a free oracle.
    public_key: Mapped[bytes] = mapped_column(LargeBinary, default=b"")
    # The authenticator's signature counter. Zero forever on most platform
    # authenticators, which is legitimate; it only detects cloning for the ones
    # that implement it.
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    prf_salt: Mapped[bytes] = mapped_column(LargeBinary(32))
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="credentials")


class LlmEndpoint(Base):
    """One user's named place to send an LLM request.

    This lived in blpl.toml until it turned out to be install-wide: a second
    person finishing setup rewrote the first person's routing, and the symptom
    was someone else's provider quietly becoming your default. Keys were already
    per-user; the registry naming them was not, which is a mismatch that only
    shows up once there are two people.

    The columns mirror appconfig.Endpoint exactly, so the resolver and every
    validation rule keep working on rows loaded from here — the storage moved,
    the model did not.

    ``uid`` is what an endpoint is called by everything that is not a person:
    task routes, the stored key, the API, the variable a run reads the key
    from. ``name`` is the label a person gave it, unique among their own so
    they can tell two apart, and shown wherever an endpoint is shown. The name
    was the identity once, and every reference to it was a string that a
    rename silently broke: the key stayed sealed under the old name, project
    routes pointed at nothing, and "my-ep" and "my.ep" read their keys from
    the same variable.
    """

    __tablename__ = "llm_endpoint"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_llm_endpoint_user_name"),
        UniqueConstraint("uid", name="uq_llm_endpoint_uid"),
        Index("ix_llm_endpoint_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(36), default=new_uid)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128), default="")
    base_url: Mapped[str] = mapped_column(String(512), default="")
    auth: Mapped[str] = mapped_column(String(16), default="vault")
    # Null means "infer from kind" — the same tri-state appconfig.Endpoint uses,
    # because a local server's vision support genuinely cannot be guessed and a
    # wrong guess makes the datasheet extractor read nothing at all.
    vision: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    # Null means "work it out" — discovered from the server where one will say,
    # inferred from the model id otherwise. Stated here when neither is right,
    # which is the ordinary case for a self-hosted model: the same weights serve
    # 128k or 1M depending on how the server was started, and Ollama publishes
    # neither number.
    context_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="endpoints")


class LlmTaskRoute(Base):
    """Which of a user's endpoints serve one task, in fallback order.

    The chain is a JSON array rather than a row per position. Order is the whole
    content of this table — index 0 is tried first — and an array keeps that
    order as one atomic value instead of something maintained across rows, where
    a partial write would silently reorder a fallback chain.

    ``project_id`` is NULL for the account-wide default and set for an override
    that applies to one project. Both live here rather than in a second table
    because they are the same thing at two scopes: an override is a route, read
    by the same resolver, and a separate table would have meant two shapes, two
    validations and two places for a chain to be wrong.

    An override replaces its task's chain outright rather than extending it.
    Merging two ordered fallback lists has no answer anyone could predict, and
    "this project uses the cheap model for stage1" is the actual request —
    which is a replacement.
    """

    __tablename__ = "llm_task_route"
    __table_args__ = (
        # NULLs do not collide in a UNIQUE index, so this constrains the
        # per-project rows; the account-wide default is kept single by the
        # partial index the migration adds beside it.
        UniqueConstraint("user_id", "project_id", "task", name="uq_llm_task_user_project_task"),
        Index("ix_llm_task_route_project", "project_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    #: NULL = this user's default for every project. Set = an override for one.
    #: Deleted with the project, because a route to a project that is gone is
    #: not a setting anyone can find or clear.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=True
    )
    task: Mapped[str] = mapped_column(String(64))
    #: LlmEndpoint.uid values, first tried first.
    endpoints: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="task_routes")


class Project(Base):
    """A design, and who it belongs to.

    Lived in blpl.toml until projects needed owners. The file records a name, a
    remote and a branch, and nothing about *whose* it is — which is why both
    sign-ins landed in the same project and could have edited it.

    ``name`` is globally unique because it is the directory name on disk. Two
    users cannot each have a "baseboard" until working copies are namespaced per
    user, which is the worktree work in the worker-pool phase. Until then the
    constraint is honest about what the filesystem allows.
    """

    __tablename__ = "project"
    __table_args__ = (UniqueConstraint("name", name="uq_project_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    remote: Mapped[str] = mapped_column(String(512), default="")
    branch: Mapped[str] = mapped_column(String(128), default="main")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    #: auto | manual, or null for a project created before anyone was asked.
    #: Null behaves as manual — today's behaviour — and Project settings shows
    #: it as not chosen. No default, because whether unpushed work may sit on
    #: this server alone is the owner's call, made knowingly.
    push_policy: Mapped[str | None] = mapped_column(String(16), nullable=True, default=None)
    #: Minutes of inactivity before the project is sealed again; null is the
    #: default (idlepolicy.DEFAULT_MINUTES).
    idle_seal_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    members: Mapped[list["ProjectMember"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ProjectMember(Base):
    """Who may see and change one project.

    The owner gets a row here too, rather than being implied by
    ``Project.owner_id`` alone. One table answers "may this person touch this
    project", so no permission check has to remember to also consider ownership
    — the case that gets forgotten exactly once and then silently allows or
    denies the wrong person.

    ``role`` distinguishes what only an owner may do: share, unshare, and say
    what each member may do. A member's row alone is the right to *read*; the
    four ``can_`` columns are what its owner granted beyond that, and they are
    separate columns rather than a level because they do not nest: someone
    trusted with a project's settings is not thereby trusted to delete it.
    The owner's row has all four, so no check needs a special case for them.
    """

    __tablename__ = "project_member"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        Index("ix_project_member_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16), default="member")  # owner | member
    #: Change the project's content: files, commits and pushes, runs, chat.
    can_write: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    #: Send the project to the archive.
    can_archive: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    #: Delete the project.
    can_delete: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    #: Change the project's own settings: its remote, push and idle policy, and
    #: what it shares with the component library.
    can_settings: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    #: This member's commit identity for this project, overriding their account
    #: default. On the membership because it is exactly that: one person in one
    #: project. See gitidentity.
    git_name: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    git_email: Mapped[str | None] = mapped_column(String(254), nullable=True, default=None)
    #: The last push of this member's checkout, automatic or by hand. Per member
    #: because each pushes their own worktree's branch with their own
    #: credential, so one member's failure says nothing about another's. A
    #: failed automatic push must never be silent; this is where it is kept
    #: until a later push succeeds. The error is redacted before it is stored.
    last_push_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    last_push_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    last_push_error: Mapped[str | None] = mapped_column(String(2000), nullable=True, default=None)
    #: How many automatic pushes have been asked for, and the highest of those
    #: the recorded last push answers for. The client is handed the number of
    #: the push its save started and waits until last_push_seq reaches it —
    #: a completion signal for a push that runs after the response has gone.
    push_requested: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_push_seq: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    project: Mapped[Project] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class ProjectInvitation(Base):
    """An offer of access that the recipient has to accept.

    Sharing used to take effect the moment the owner clicked. That is fine for a
    row in a table and wrong for anything with consequences: being added to a
    project puts it in your list, spends your provider key on its runs, and — once
    project files are encrypted — hands you material you are then responsible for.
    Opting in should be a choice, the way it is for a repository invitation.

    The recipient must already have an account. That looks like a limitation next
    to inviting any email address, and it is the encryption that makes it one
    worth having: granting access means wrapping the project key for someone, and
    the owner has to be unlocked to do it. An invitation to an address nobody
    holds would either carry no key for anyone — so acceptance would need the
    owner back, unlocked, at a moment nobody can predict — or attach to whoever
    claims that address next, which is a way to hand someone your design.

    Expiry is not tidiness. A pending invitation is a standing grant waiting to
    be taken; one forgotten for a year is a way into a project whose owner has
    long since stopped thinking about it.
    """

    __tablename__ = "project_invitation"
    __table_args__ = (
        # One live invitation per (project, invitee). Re-inviting updates the
        # existing row rather than stacking duplicates that would each have to
        # be revoked separately.
        UniqueConstraint("project_id", "invitee_id", name="uq_invitation_project_invitee"),
        Index("ix_invitation_invitee", "invitee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    invitee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    invited_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # pending | accepted | declined | revoked. Kept after the fact rather than
    # deleted, so "did I already turn this down" has an answer and a declined
    # invitation is not silently re-sent on a loop.
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    # Set only when the invitee had no account. The project key is wrapped under
    # a key derived from a secret that exists nowhere but the emailed link, so
    # the invitee can take it up alone — no keypair of theirs existed to seal to,
    # and requiring the owner back later would defeat the point of inviting.
    #
    # Cleared the moment it is redeemed: the wrapped copy is re-sealed to the new
    # account's real key, and this one is destroyed so the link cannot be used
    # twice.
    key_nonce: Mapped[bytes | None] = mapped_column(LargeBinary(12), nullable=True)
    key_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # What the invitee will be able to do beyond reading, decided when the
    # offer is made so that accepting it cannot be how someone gains more than
    # was offered. Copied onto the membership on acceptance.
    can_write: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    can_archive: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    can_delete: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    can_settings: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())

    project: Mapped[Project] = relationship()
    invitee: Mapped[User] = relationship(foreign_keys=[invitee_id])
    invited_by: Mapped[User] = relationship(foreign_keys=[invited_by_id])


class UserKeypair(Base):
    """One user's X25519 keypair — the address others can send them a key at.

    The public half is stored in the clear, deliberately: it is what makes it
    possible to grant somebody access while they are offline. The private half is
    sealed under that user's master key, so it is readable only while they have
    an unlocked session, exactly like their provider keys.

    Symmetric crypto alone could not do this. Granting would need both people
    unlocked at the same instant — the owner to read the project key, the
    recipient to have theirs derived — which makes "invite now, accept tomorrow"
    impossible.
    """

    __tablename__ = "user_keypair"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    public_key: Mapped[bytes] = mapped_column(LargeBinary(32))
    private_nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    private_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="keypair")


class ProjectKeyGrant(Base):
    """One project's key, wrapped for one member.

    Every grant for a project wraps the *same* key — that is what makes a shared
    project readable by several people without re-encrypting anything when the
    membership changes. Adding a member is an INSERT here; removing one is a
    DELETE.

    Removing a grant does not make already-copied data unreadable, and nothing
    here pretends otherwise: someone who held the project key can have kept it.
    What it does is stop them getting the *next* version. Rotating the project
    key after a removal is the stronger answer and is deliberately not automatic,
    because it means rewriting every encrypted artefact.
    """

    __tablename__ = "project_key_grant"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_grant_project_user"),
        Index("ix_grant_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The sealed-box ephemeral public key. Fresh per grant, so two grants of one
    # project key look unrelated.
    ephemeral_public: Mapped[bytes] = mapped_column(LargeBinary(32))
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship()
    user: Mapped[User] = relationship()


class ProjectActivity(Base):
    """What happened to a project, and when.

    Exists because "most recently worked on" has to be answerable. The
    filesystem knows when a file changed but not who changed it or whether
    anyone merely looked; git knows about commits but not about runs, imports or
    shares. Neither can order a dashboard the way someone actually thinks about
    their own work.

    Deliberately append-only and deliberately coarse. This is a feed and a sort
    key, not an audit log — it records that a run started, not the argv, and it
    is not consulted for any permission decision. Treating it as evidence later
    would be a mistake; it is written on a best-effort basis and a failure to
    record must never fail the thing being recorded.
    """

    __tablename__ = "project_activity"
    __table_args__ = (
        # The dashboard's two questions: "what did I touch last" and "what
        # happened in this project", so both directions get an index.
        Index("ix_activity_user_time", "user_id", "created_at"),
        Index("ix_activity_project_time", "project_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    # Nullable: some things happen to a project without a person doing them, and
    # attributing those to whoever happened to trigger the request would be a
    # lie the feed then repeats.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # opened | edited | ran | imported | shared | joined
    kind: Mapped[str] = mapped_column(String(24))
    detail: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship()
    user: Mapped["User | None"] = relationship()


class Run(Base):
    """One stage invocation: queued, claimed, executed, recorded.

    This was SQLite plus an in-memory fan-out, which is exactly what pinned the
    server to a single worker. A second API process could not see the first's
    runs, and an SSE reader attached to the wrong process saw nothing — so the
    fix is not "share the queue", it is to stop the API executing anything at
    all. It enqueues; workers claim and run.

    Claiming is SELECT ... FOR UPDATE SKIP LOCKED, which is a queue Postgres
    already knows how to be. Two workers racing for the same row is the normal
    case, not an error: one wins, the other skips to the next.

    Logs stay files on the shared volume. They are append-heavy streaming text,
    which a database is a poor home for, and a file can be tailed by any process
    that can see it — which removes the need for a broker entirely.
    """

    __tablename__ = "run"
    __table_args__ = (
        # The claim query orders by this and filters on status, and it runs on
        # every worker poll.
        Index("ix_run_status_created", "status", "created_at"),
        Index("ix_run_project", "project_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    # Who asked for it. Kept even after they leave the project, because a run
    # that happened is a fact about the past.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(64))
    cmd: Mapped[list] = mapped_column(JSON)
    # The subprocess environment, sealed under the server key.
    #
    # It carries the user's provider API keys, which a worker cannot obtain any
    # other way: they are sealed under that user's master key, which exists only
    # in an unlocked API session. So the API resolves them while the user is
    # present and hands them to the job. Sealed rather than plain because this
    # row outlives the request, and cleared the moment the run finishes so the
    # window is the run's lifetime rather than forever.
    env_nonce: Mapped[bytes | None] = mapped_column(LargeBinary(12), nullable=True)
    env_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # queued | running | done | cancelling | cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued")
    # Which worker holds it. Only for operators reading the table — nothing
    # depends on it, because a worker that dies must not leave a row that only
    # it could have released.
    claimed_by: Mapped[str] = mapped_column(String(64), default="")
    exit_code: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Refreshed while running, so a worker that vanishes can be told apart from
    # one that is merely slow.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship()
    user: Mapped["User | None"] = relationship()


class PdfVerdict(Base):
    """What this backend's own inspection found in one PDF, by content hash.

    The browser renders a PDF inline only if the exact bytes being sent have a
    clean verdict here. Before this table the decision went by path and suffix:
    any ``.pdf`` outside ``retrieved/`` was served inline, and PDFs reach a
    checkout by many doors that never pass quarantine — a commit pulled from a
    remote, an import, a library part staged into ``datasheets/``, a pipeline
    stage, the KiCad desktop. A path says where a file is, not what it is.

    Keyed on (project, sha256), not sha256 alone, so one project's history
    cannot vouch for, or cast doubt on, the same bytes in another.

    Only the backend writes a row, from an assessment it ran itself: at upload,
    at chat attach, or when a member asks for one ("Inspect now"). The in-tree
    ledger, ``retrieved/quarantine.json``, is committed, so a pull can bring in
    a row claiming any hash was released; it is imported only where it says
    *held*, which can deny the browser a file and never grant one.
    """

    __tablename__ = "pdf_verdict"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    # clean | unscanned | held | not_inspected (blpl.core.quarantine)
    verdict: Mapped[str] = mapped_column(String(16))
    # pdf_inspect/<VERSION>. A clean verdict from another inspector does not
    # count: it answered a question this one would ask differently.
    inspector: Mapped[str] = mapped_column(String(64), default="")
    inspection_state: Mapped[str] = mapped_column(String(24), default="")
    scanner: Mapped[str] = mapped_column(String(64), default="")
    scan_state: Mapped[str] = mapped_column(String(16), default="")
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    # upload | attachment | inspect | ledger
    source: Mapped[str] = mapped_column(String(16))
    decided_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class BlobPointer(Base):
    """A name this server issued for one file kept in blob storage.

    A project's ``blobs.json`` names its large files by pointer, not by hash
    (docs/blob-storage.md). The hash is here and nowhere a member writes: a
    hash in a file a member edits is a name anyone who learns it can use, and
    the worker would fetch another project's file for whoever listed it. The
    worker resolves a pointer only for the project it was issued to, or, with
    no project, for the shared library.

    A row is never updated. A pointer always stands for the same bytes, so a
    ``blobs.json`` in an old commit still means the file it meant; changed
    bytes get a new pointer. That, with who and when, is the audit trail: what
    a project could ever fetch is exactly the rows that name it.
    """

    __tablename__ = "blob_pointer"

    # "bp_" and 22 url-safe characters (128 random bits).
    pointer: Mapped[str] = mapped_column(String(72), primary_key=True)
    # Null: the shared library, which every project's runs may fetch from.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=True, index=True
    )
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    # Where the file was when it was registered. A note for whoever reads the
    # record; the manifest, not this, says where it is now.
    path: Mapped[str] = mapped_column(String(512), default="")
    # upload | register
    source: Mapped[str] = mapped_column(String(16), default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EgressGrant(Base):
    """A proxy credential for one run or one git operation in a workspace.

    Squid authenticates every request a workspace sends (app/egress/squid.conf)
    and asks the control plane, through app/egress_server.py, whether this
    grant may reach that host. The answer is the shipped defaults, the
    administrators' list, and ``hosts``: the hosts of the LLM endpoints in the
    run's own chain. A member's own endpoint is reachable from their runs and
    from nobody else's (egress.py).

    The password is never stored, only its SHA-256: it is random, 32 bytes,
    and lives only in the environment of the one operation it was issued for.
    Revoked when that operation ends, and expired regardless.
    """

    __tablename__ = "egress_grant"

    # The proxy username, "g-" and 24 hex characters.
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    token_sha256: Mapped[str] = mapped_column(String(64))
    # run | git
    kind: Mapped[str] = mapped_column(String(8))
    project: Mapped[str] = mapped_column(String(128), default="")
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    hosts: Mapped[list] = mapped_column(JSON, default=list)
    # Port 22 for these hosts only: the project's own ssh remote, on the one
    # git operation that needs it. Everything else on port 22 is the shipped
    # git-hosts.txt and administrators' entries marked for ssh.
    ssh_hosts: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class EgressHost(Base):
    """A host the administrators allow every workspace to reach.

    Added to the shipped defaults (app/egress/allowlist.txt) for every grant.
    Changes take effect within the helper's cache time, without a restart or
    a Squid reload, because Squid asks the control plane on every new host.
    """

    __tablename__ = "egress_host"

    id: Mapped[int] = mapped_column(primary_key=True)
    # A hostname, or a domain with a leading dot (Squid's dstdomain syntax).
    host: Mapped[str] = mapped_column(String(253), unique=True)
    # HTTPS (443) always; git over ssh (22) only when an administrator said
    # so for this entry. A gateway allowed for HTTPS is not thereby an ssh
    # destination.
    ssh: Mapped[bool] = mapped_column(Boolean, default=False)
    added_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EgressHostEvent(Base):
    """Who added or removed a server-wide host, and when. Append-only."""

    __tablename__ = "egress_host_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    host: Mapped[str] = mapped_column(String(253))
    # added | removed | changed
    action: Mapped[str] = mapped_column(String(8))
    # Whether the entry allows git over ssh after this change.
    ssh: Mapped[bool] = mapped_column(Boolean, default=False)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    email: Mapped[str] = mapped_column(String(320), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class InstanceAdmin(Base):
    """An account the super admin made an administrator of this installation.

    The row is the role: the right to see the admin side. ``privileges`` is
    the list of configuration categories this admin may also change
    (instanceroles.CATEGORIES), empty for one who only reads. The super admin
    has no row here; the deployment names that account, so that who may make
    administrators is not something an administrator can edit.
    """

    __tablename__ = "instance_admin"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    privileges: Mapped[list] = mapped_column(JSON, default=list)
    granted_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class InstanceAdminEvent(Base):
    """Who was made an admin, changed or removed, by whom, and when.
    Append-only. Addresses are copied in rather than joined, so the record
    still names both people after either account is gone."""

    __tablename__ = "instance_admin_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_email: Mapped[str] = mapped_column(String(320), default="")
    target_email: Mapped[str] = mapped_column(String(320), default="")
    # granted | changed | revoked
    action: Mapped[str] = mapped_column(String(8))
    detail: Mapped[str] = mapped_column(String(400), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
