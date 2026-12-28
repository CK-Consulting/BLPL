"""Demo mode: the real app, open to anyone, with a private throwaway project each.

``BLPL_DEMO=1`` turns a deployment into the public demo (app/demo/). It is the
same app with three things changed, all of them here:

* **Who you are.** There are no accounts. Starting the demo creates a visitor: a
  user row, a private copy of the demo project, and a signed cookie naming them.
  Everything behind that is the app's own ownership check, so one visitor cannot
  open another's copy for the same reason one user cannot open another's project.
* **What you may do.** Every request is refused unless its route is in
  ``ALLOWED``. A list of what is on, not of what is off, so that a route added to
  the app next month is off in the demo until someone decides otherwise.
* **How long and how much.** A copy expires, a visitor has one run at a time and
  a size limit, and the site has a limit on how many visitors it holds.

It is off unless the variable is set, and none of it runs then. It is not a way
to run a private deployment without sign-in: anyone who can reach a demo can use
it, and everything in it is deleted on a timer.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse
from starlette.routing import Match

from . import appconfig, csrf, db, gitidentity, grants, llmconfig, projectacl, runqueue
from . import profile as profile_mod
from . import unlock as unlock_mod
from .db import session_scope
from .models import Project, Run, User

logger = logging.getLogger("blpl.app")

COOKIE = "blpl_demo"
#: What marks a user row as a visitor. The reaper deletes rows by it, so nothing
#: a real sign-in produces may start with it: Clerk's ids start ``user_``.
PREFIX = "demo_"

OFF = "This is switched off in the public demo."

_P = "/api/projects/{project_id}"

#: Every request the demo answers, by method and route template.
ALLOWED: frozenset[tuple[str, str]] = frozenset(
    (method, path)
    for method, paths in {
        "GET": (
            "/api/health",
            "/api/demo",
            "/api/me",
            "/api/onboarding",
            "/api/auth/config",
            "/api/auth/lock-state",
            "/api/projects",
            "/api/dashboard",
            "/api/invitations",
            "/api/blob-store",
            "/api/pipeline/options",
            "/api/runs/{run_id}/stream",
            "/api/runs/{run_id}/log",
            f"{_P}/artifacts",
            f"{_P}/artifacts/{{name:path}}",
            f"{_P}/blob",
            f"{_P}/blob/verdict",
            f"{_P}/boards",
            f"{_P}/boards/{{board}}/config",
            f"{_P}/bom.csv",
            f"{_P}/chat/endpoints",
            f"{_P}/chat/{{turn_id}}/events",
            f"{_P}/conversations",
            f"{_P}/conversations/{{filename}}",
            f"{_P}/design",
            f"{_P}/files",
            f"{_P}/files/{{name:path}}",
            f"{_P}/git/diff",
            f"{_P}/git/log",
            f"{_P}/git/status",
            f"{_P}/libraries/symbols/{{library}}",
            f"{_P}/lifecycle",
            f"{_P}/llm-ignore",
            f"{_P}/modules",
            f"{_P}/outputs",
            f"{_P}/preflight",
            f"{_P}/proposals",
            f"{_P}/quarantine",
            f"{_P}/release",
            f"{_P}/release/latest.zip",
            f"{_P}/release/{{stamp}}.zip",
            f"{_P}/releases",
            f"{_P}/report-runs",
            f"{_P}/rules-review",
            f"{_P}/runs",
            f"{_P}/schematic.pdf",
            f"{_P}/tool-calls",
            f"{_P}/tree",
        ),
        "POST": (
            "/api/demo/session",
            "/api/demo/reset",
            f"{_P}/open",
            f"{_P}/acceptance",
            f"{_P}/acceptance/preview",
            f"{_P}/acceptance/assess",
            f"{_P}/chat/{{turn_id}}/approvals/{{call_id}}",
            f"{_P}/chat/{{turn_id}}/cancel",
            f"{_P}/conversations",
            f"{_P}/conversations/{{filename}}/archive",
            f"{_P}/conversations/{{filename}}/chat",
            f"{_P}/files/move",
            f"{_P}/folders",
            f"{_P}/git/commit",
            f"{_P}/lifecycle",
            f"{_P}/pipeline",
            f"{_P}/proposals/{{proposal_id}}",
            f"{_P}/release",
            f"{_P}/stages/{{stage_name}}",
        ),
        "PUT": (
            f"{_P}/boards/{{board}}/config",
            f"{_P}/files/{{name:path}}",
        ),
        "DELETE": (
            "/api/runs/{run_id}",
            f"{_P}/conversations/{{filename}}/messages/{{index}}",
            f"{_P}/files/{{name:path}}",
        ),
    }.items()
    for path in paths
)

#: Stages that would ask a model to read the design. The stand-in answers one
#: question (which library symbol a part is), so these would fail, not run.
_STAGES_OFF = frozenset({"stage0-llm", "stage0-compare", "stage1-synthesize-connectors"})
#: Switches that need a model or the network, neither of which a demo has.
_OPTIONS_OFF = frozenset({"stage0_llm", "stage0_both", "lifecycle"})
_RELEASE_OFF = frozenset({"lcsc"})

#: Names in the environment a stage has no business reading. Its input is a
#: stranger's file; what it could leak is the key every visitor's cookie is
#: signed with.
_SECRET_NAME = re.compile(r"SERVER_KEY|DATABASE_URL|PASSWORD|SECRET|TOKEN")


def enabled() -> bool:
    return os.environ.get("BLPL_DEMO", "").strip() == "1"


def _number(name: str, default: int) -> int:
    return int(os.environ.get(name, "").strip() or default)


def child_env(env: dict[str, str]) -> dict[str, str]:
    """``env`` as a stage may have it: without the app's own secrets."""
    return {k: v for k, v in env.items() if not _SECRET_NAME.search(k)}


def run_seconds() -> int:
    """How long one run may take. The demo project's full pipeline is under a
    minute; what this stops is an edit that makes a tool never finish."""
    return _number("BLPL_DEMO_RUN_SECONDS", 300)


def harden_worker() -> None:
    """Close this process to the stages it starts.

    They run as the same user, so without this a stage could read the worker's
    own environment out of /proc and get back everything ``child_env`` removed.
    """
    import ctypes

    PR_SET_DUMPABLE = 4
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        # Not a warning: the demo's threat model rests on it.
        raise OSError(ctypes.get_errno(), "could not make the worker non-dumpable")


def limit_child() -> None:
    """Run in a stage's process before it starts: no file over 64 MB, no core."""
    import resource

    size = 64 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _aware(when: datetime) -> datetime:
    """SQLite, which the tests run on, hands a timestamp back without its zone."""
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


class OnlyAllowed:
    """Refuse every request whose route is not in ``ALLOWED``.

    In front of routing rather than a dependency on each route: a dependency has
    to be remembered, and the app also serves routes nobody wrote (the API docs,
    the built frontend). The route is found the way Starlette will find it, so
    what is checked is the template that is about to run.
    """

    def __init__(self, app, routes) -> None:
        self.app = app
        self._routes = routes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        why = self._refusal(scope) if scope["type"] == "http" else OFF
        if why is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        return await JSONResponse({"detail": why}, status_code=403)(scope, receive, send)

    def _refusal(self, scope) -> str | None:
        for route in self._routes():
            match, child = route.matches(scope)
            if match is not Match.FULL:
                continue
            if (scope["method"], getattr(route, "path", "")) not in ALLOWED:
                return OFF
            return self._refused_argument(route.path, child.get("path_params") or {}, scope)
        return OFF

    @staticmethod
    def _refused_argument(path: str, params: dict, scope) -> str | None:
        query = Request(scope).query_params
        if path.endswith("/stages/{stage_name}") and params.get("stage_name") in _STAGES_OFF:
            return OFF
        if path.endswith("/pipeline") and _OPTIONS_OFF & set(query.getlist("option")):
            return OFF
        if path.endswith("/release") and any(
                query.get(name, "false").lower() not in ("false", "0", "") for name in _RELEASE_OFF):
            return OFF
        return None


class Site:
    """The running demo: its visitors, their copies, and the limits on both."""

    def __init__(self, *, projects, unlocked, projects_root: Path, data_root: Path,
                 server_key) -> None:
        self._projects = projects
        self._unlocked = unlocked
        self._projects_root = Path(projects_root)
        self._data_root = Path(data_root)
        self._server_key = server_key  # called when needed: it may not exist yet
        self.seed = Path(os.environ.get("BLPL_DEMO_SEED", "/app/demo-seed"))
        self.name = os.environ.get("BLPL_DEMO_NAME", "").strip() or "room-sensor"
        self.document = os.environ.get("BLPL_DEMO_DOCUMENT", "").strip() or "room-sensor.md"
        self.llm_url = os.environ.get("BLPL_DEMO_LLM_URL", "").strip() or "http://llm:8100/v1"
        self.minutes = _number("BLPL_DEMO_MINUTES", 120)
        self.max_visitors = _number("BLPL_DEMO_MAX_VISITORS", 40)
        self.max_queue = _number("BLPL_DEMO_MAX_QUEUE", 12)
        self.starts_per_hour = _number("BLPL_DEMO_STARTS_PER_HOUR", 12)
        self.max_bytes = _number("BLPL_DEMO_MAX_MB", 200) * 1024 * 1024
        self.secure_cookie = os.environ.get("BLPL_DEMO_INSECURE_COOKIE", "") != "1"
        # Trusted because nothing reaches this app except through the proxy that
        # sets it (app/demo/nginx.conf). Without the header the peer's address
        # counts, which behind a proxy is one address for everybody: too strict
        # rather than too loose.
        self.ip_header = os.environ.get("BLPL_DEMO_IP_HEADER", "").strip() or "X-Demo-Client"
        self._starting = threading.Lock()
        self._starts: dict[str, deque[float]] = defaultdict(deque)

    # -- wiring ------------------------------------------------------------

    def install(self, app: FastAPI) -> None:
        app.add_middleware(OnlyAllowed, routes=lambda: app.router.routes)

        @app.get("/api/demo")
        def state(request: Request, session: Session = Depends(session_scope)) -> dict:
            """Whether this browser has a copy, and until when."""
            user = self._visitor(request, session)
            return self._as_json(session, user)

        @app.post("/api/demo/session")
        def start(request: Request, response: Response,
                  session: Session = Depends(session_scope)) -> dict:
            """This browser's copy, made now if it has none."""
            self._same_site(request)
            user = self._visitor(request, session)
            if user is None:
                user = self._start(request, response, session)
            return self._as_json(session, user)

        @app.post("/api/demo/reset")
        def reset(request: Request, response: Response,
                  session: Session = Depends(session_scope)) -> dict:
            """A fresh copy, and the old one given up."""
            self._same_site(request)
            old = self._visitor(request, session)
            user = self._start(request, response, session, instead_of=old)
            return self._as_json(session, user)

    @staticmethod
    def _same_site(request: Request) -> None:
        if not csrf.same_site(request.headers.get("origin"), request.headers.get("referer"),
                              request.headers.get("host")):
            raise HTTPException(status_code=403, detail="cross-site request refused")

    def _as_json(self, session: Session, user: User | None) -> dict:
        project = None if user is None else session.scalar(
            select(Project.name).where(Project.owner_id == user.id))
        return {
            "active": user is not None,
            "project": project,
            "document": self.document,
            "expires_at": None if user is None else self._expires(user).isoformat(),
            "minutes": self.minutes,
        }

    # -- who is asking -----------------------------------------------------

    def _sign(self, purpose: str, value: str) -> bytes:
        return hmac.new(self._server_key(), f"demo:{purpose}:{value}".encode(), hashlib.sha256).digest()

    def _expires(self, user: User) -> datetime:
        return _aware(user.created_at) + timedelta(minutes=self.minutes)

    def _visitor(self, request: Request, session: Session) -> User | None:
        """The visitor this cookie names, if the cookie is ours and still good."""
        ident, _, mark = (request.cookies.get(COOKIE) or "").partition(".")
        if not ident or not hmac.compare_digest(mark.encode(), self._sign("cookie", ident).hex().encode()):
            return None
        user = session.scalar(select(User).where(User.clerk_user_id == PREFIX + ident))
        if user is None or self._expires(user) <= datetime.now(timezone.utc):
            return None
        return user

    def user_for(self, request: Request, session: Session) -> User:
        """The visitor, for ``require_user``. 401 when there is none."""
        user = self._visitor(request, session)
        if user is None:
            raise HTTPException(status_code=401, detail="this demo session has ended")
        # Derived, not stored: there is no passphrase to unlock with, and a
        # restart of the backend must not end every visit in progress.
        self._unlocked.put(unlock_mod.session_key_for(user.clerk_user_id, {}), self._master_key(user))
        if request.method in ("POST", "PUT", "PATCH"):
            # Deleting stays possible, being the way back under the limit.
            self._check_size(session, user)
        return user

    def _master_key(self, user: User) -> bytes:
        return self._sign("master", user.clerk_user_id or "")

    # -- limits ------------------------------------------------------------

    def _check_size(self, session: Session, user: User) -> None:
        name = session.scalar(select(Project.name).where(Project.owner_id == user.id))
        if name and _bytes_in(self._projects_root / name) > self.max_bytes:
            raise HTTPException(
                status_code=413, detail="Your copy of the demo is full. Reset it to start again.")

    def check_queue(self, session: Session) -> None:
        """Refuse a run when the line is already long: a visitor told to wait
        ten minutes has been told no, less clearly."""
        waiting = session.scalar(
            select(func.count()).select_from(Run).where(Run.status == runqueue.QUEUED)) or 0
        if waiting >= self.max_queue:
            raise HTTPException(
                status_code=503, detail="The demo is busy right now. Try the run again in a minute.")

    def _check_rate(self, request: Request) -> None:
        who = request.headers.get(self.ip_header) or (request.client.host if request.client else "")
        now = time.monotonic()
        for ip in [ip for ip, seen in self._starts.items() if not seen or now - seen[-1] > 3600]:
            del self._starts[ip]
        seen = self._starts[who]
        while seen and now - seen[0] > 3600:
            seen.popleft()
        if len(seen) >= self.starts_per_hour:
            raise HTTPException(
                status_code=429, detail="Too many fresh copies from this address. Try again in an hour.")
        seen.append(now)

    # -- a visitor's life --------------------------------------------------

    def _start(self, request: Request, response: Response, session: Session,
               instead_of: User | None = None) -> User:
        with self._starting:  # so the count below is still true when the row lands
            self._check_rate(request)
            copies = select(func.count()).select_from(User).where(
                User.clerk_user_id.startswith(PREFIX, autoescape=True))
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=self.minutes)
            live = session.scalar(copies.where(User.created_at > cutoff)) or 0
            # One who is giving up a copy takes no new place, even on a full
            # site, and a copy given up holds none while it waits for the
            # reaper. It does hold disk, so those are bounded too.
            live -= instead_of is not None
            if live >= self.max_visitors or (session.scalar(copies) or 0) >= 2 * self.max_visitors:
                raise HTTPException(
                    status_code=503, detail="The demo is full right now. Try again in a few minutes.")
            ident = secrets.token_hex(16)
            user = self._create(session, ident)
            if instead_of is not None:
                # Left for the reaper rather than deleted here: a run may be
                # writing in it. Its cookie is replaced below.
                instead_of.created_at = datetime.fromtimestamp(0, timezone.utc)
            session.commit()
        response.set_cookie(
            COOKIE, f"{ident}.{self._sign('cookie', ident).hex()}",
            max_age=self.minutes * 60, httponly=True, secure=self.secure_cookie, samesite="strict",
            path="/api",
        )
        logger.info("demo: %d visitor(s)", live + 1, extra={"event": "demo_start"})
        return user

    def _create(self, session: Session, ident: str) -> User:
        # .invalid is reserved never to resolve: no mail can go to these.
        email = f"visitor-{ident[:8]}@demo.invalid"
        user = User(clerk_user_id=PREFIX + ident, email=email,
                    git_name="Demo visitor", git_email=email)
        session.add(user)
        session.flush()
        master_key = self._master_key(user)
        cfg = llmconfig.load(session, user)
        endpoint = llmconfig.new_id()
        cfg.endpoints[endpoint] = appconfig.Endpoint(
            name="Scripted demo", kind="openai-compatible", model="scripted-demo",
            base_url=self.llm_url, auth="none", vision=False, id=endpoint)
        cfg.tasks["default"] = [endpoint]
        llmconfig.save(session, user, cfg)
        grants.ensure_keypair(session, user, master_key)

        # Unique across visitors because the directory is: ident[:8] is also in
        # the address above, so a commit and its project can be matched up.
        name = f"{self.name}-{ident[:8]}"
        identity = gitidentity.GitIdentity("Demo visitor", email)
        dest = self._projects_root / name
        try:
            self._projects.init_local(name, identity=identity)
            shutil.copytree(self.seed, dest, dirs_exist_ok=True)
            _rehome(dest, str(self.seed), str(dest))
            self._projects.commit_checkout(dest, "Add the demo project", identity=identity)
            project = projectacl.create(session, user, name)
            gitidentity.set_for_project(session, user, project, identity)
            # Not noted as an open workspace, so the idle sweeper never seals
            # it: a copy is deleted on its own timer, not encrypted.
            grants.create_project_key(session, project, user, master_key)
            profile_mod.mark_complete(session, user)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        return user

    def reap(self) -> int:
        """Delete every visitor whose time is up, and all they made."""
        gone = 0
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=self.minutes)
        with db.SessionFactory() as session:
            for user in session.scalars(select(User).where(
                    User.clerk_user_id.startswith(PREFIX, autoescape=True))).all():
                if _aware(user.created_at) > cutoff:
                    continue
                owned = session.scalars(select(Project).where(Project.owner_id == user.id)).all()
                runs = session.scalars(
                    select(Run).where(Run.project_id.in_([p.id for p in owned]))).all()
                busy = [r for r in runs if r.status in (
                    runqueue.QUEUED, runqueue.RUNNING, runqueue.CANCELLING)]
                if busy:
                    # Stopped first and collected next time round: deleting the
                    # directory under a running tool leaves it writing files
                    # nobody owns.
                    for run in busy:
                        runqueue.request_cancel(session, run.id)
                    session.commit()
                    continue
                names, logs = [p.name for p in owned], [r.id for r in runs]
                self._unlocked.drop_all_for(f"{user.clerk_user_id}:")
                for project in owned:
                    session.delete(project)
                session.flush()
                session.delete(user)
                # The rows first: a directory without a row is litter the next
                # start-up finds, a row without a directory is a broken project.
                session.commit()
                for name in names:
                    self._remove(name)
                for run_id in logs:
                    runqueue.log_path(self._data_root / "runs", run_id).unlink(missing_ok=True)
                gone += 1
        return gone

    def _remove(self, name: str) -> None:
        for d in (self._projects_root / name, self._projects_root / ".worktrees" / name):
            shutil.rmtree(d, ignore_errors=True)

    def sweep_orphans(self) -> None:
        """Remove copies with no row, left by a crash between the two."""
        with db.SessionFactory() as session:
            known = set(session.scalars(select(Project.name)))
        if self._projects_root.is_dir():
            pattern = re.compile(re.escape(self.name) + r"-[0-9a-f]{8}")
            for d in self._projects_root.iterdir():
                if d.is_dir() and pattern.fullmatch(d.name) and d.name not in known:
                    self._remove(d.name)

    async def keep_tidy(self) -> None:
        await asyncio.to_thread(self.sweep_orphans)
        while True:
            try:
                gone = await asyncio.to_thread(self.reap)
                if gone:
                    logger.info("demo: %d visit(s) ended", gone, extra={"event": "demo_reap"})
            except Exception:  # noqa: BLE001 - one bad pass must not be the last
                logger.exception("demo: could not remove expired copies")
            await asyncio.sleep(60)


def _rehome(root: Path, old: str, new: str) -> None:
    """Point what the pipeline wrote in the seed at the copy it is now in.

    Reports and library tables name files by absolute path. Left alone, a
    visitor's stage would read the seed's design where it meant its own.
    Times are kept: what is newer than what decides which stages are stale.
    """
    for f in root.rglob("*"):
        if f.is_symlink() or not f.is_file():
            continue
        if f.suffix not in (".json", ".md", ".yaml") and not f.name.endswith("-lib-table"):
            continue
        raw = f.read_bytes()
        if old.encode() in raw:
            at = f.stat()
            f.write_bytes(raw.replace(old.encode(), new.encode()))
            os.utime(f, ns=(at.st_atime_ns, at.st_mtime_ns))


def _bytes_in(root: Path) -> int:
    total = 0
    for base, _dirs, files in os.walk(root):
        for f in files:
            try:
                total += os.lstat(os.path.join(base, f)).st_size
            except OSError:
                continue
    return total
