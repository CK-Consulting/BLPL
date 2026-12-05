"""Files kept in blob storage reach a run without the bucket's key reaching it.

The worker fetches into the invoker's checkout before the run's container
starts; the run is handed the report and no credentials.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

from app.sandbox import jobs, runpath
from app.sandbox.fake import FakeDriver
from blpl.core import blob_fetch, blobstore

HOST = "/srv/blpl/app/data/projects"
STORE = {
    "R2_ENDPOINT": "https://acct123.r2.example.com", "R2_BUCKET_NAME": "the-bucket-name",
    "R2_ACCESS_KEY_ID": "AKID-SECRET-ID", "R2_SECRET_KEY": "the-secret-key",
}
OTHER_NAMES = {
    "BLPL_BLOB_ENDPOINT": "https://other-acct.example.com", "BLPL_BLOB_BUCKET": "other-bucket",
    "BLPL_BLOB_ACCESS_KEY_ID": "OTHER-KEY-ID", "BLPL_BLOB_SECRET_KEY": "other-secret",
    "R2_TOKEN": "an-api-token",
}


def cfg(tmp_path: Path) -> jobs.WorkspaceRunConfig:
    (tmp_path / "projects" / "pathfinder").mkdir(parents=True, exist_ok=True)
    return jobs.WorkspaceRunConfig.from_env({
        "BLPL_SANDBOX_HOST_PROJECTS": HOST,
        "BLPL_PROJECTS_ROOT": str(tmp_path / "projects"),
    })


class Bucket:
    """What is in the store, by hash. Stands in for blobstore.cached: the
    request and its signature are core's to test."""

    def __init__(self, monkeypatch, tmp_path: Path):
        self.objects: dict[str, bytes] = {}
        self.asked: list[str] = []
        self.fail: Exception | None = None
        self.gate: "asyncio.Event | None" = None
        self._dir = tmp_path / "bucket"
        self._dir.mkdir()
        monkeypatch.setattr(blobstore, "cached", self._cached)
        # The pointers this server issued, by project (None: the shared
        # library). Stands in for app/blob_pointers.py, tested on its own.
        self.pointers: dict[tuple[str | None, str], str] = {}
        monkeypatch.setattr(jobs, "blob_resolver", self._resolver)

    def _resolver(self, project_name):
        def ask(scope, pointer):
            return self.pointers.get((None if scope == "library" else project_name, pointer))
        return ask

    def put(self, data: bytes, project: str | None = "pathfinder") -> dict:
        """Store ``data`` and return the manifest entry that names it: a
        pointer issued to ``project``."""
        sha = hashlib.sha256(data).hexdigest()
        self.objects[sha] = data
        return self.point(sha, len(data), project)

    def point(self, sha: str, size: int, project: str | None = "pathfinder") -> dict:
        pointer = "bp_" + hashlib.sha256(f"{project}:{sha}".encode()).hexdigest()[:22]
        self.pointers[(project, pointer)] = sha
        return {"pointer": pointer, "size": size}

    def _cached(self, cfg, sha256, cache_dir):
        self.asked.append(sha256)
        if self.fail is not None:
            raise self.fail
        if sha256 not in self.objects:
            raise blobstore.BlobError("no such object")
        f = self._dir / sha256
        f.write_bytes(self.objects[sha256])
        return f


def manifest(folder: Path, files: dict[str, dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "blobs.json").write_text(json.dumps({"schema_version": 1, "files": files}))


async def _running() -> str:
    return "running"


def _run(d, c, lines, **kw):
    return asyncio.run(jobs.run_job_in_container(
        d, c, project_name="pathfinder", run_id="r1", cmd=["x"],
        env=kw.pop("env", {}), log=lines.append, poll=kw.pop("poll", _running), **kw))


def test_the_worker_fetches_before_the_run_and_the_run_gets_no_credentials(tmp_path, monkeypatch):
    for k, v in {**STORE, **OTHER_NAMES}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    bucket = Bucket(monkeypatch, tmp_path)
    c = cfg(tmp_path)
    proj = tmp_path / "projects" / "pathfinder"
    manifest(proj / "libraries", {"3dmodels/U1.step": bucket.put(b"solid")})
    seen_at_start: list[bool] = []

    def script(call):
        # The file is there by the time anything in the container runs.
        seen_at_start.append((proj / "libraries/3dmodels/U1.step").read_bytes() == b"solid")
        return 0, []

    d = FakeDriver(script=script)
    lines: list[str] = []
    # The queued environment is a copy of the backend's, credentials included.
    assert _run(d, c, lines, env={**STORE, **OTHER_NAMES, "BLPL_MODULES_ROOT": "/app/data/modules"}) == 0

    assert seen_at_start == [True]
    assert lines == ["blobs: fetched libraries/3dmodels/U1.step\n"]
    env = d.calls[0].env
    assert set(env) == {"BLPL_MODULES_ROOT", blob_fetch.REPORT_ENV}
    report = json.loads(env[blob_fetch.REPORT_ENV])
    assert report["fetched"] == ["libraries/3dmodels/U1.step"] and report["configured"] is True
    blob = json.dumps(env)
    assert not any(secret in blob for secret in (*STORE.values(), *OTHER_NAMES.values()))


def test_no_bucket_setting_is_on_the_runs_allowlist():
    source = {**STORE, **OTHER_NAMES, "BLPL_BLOB_REGION": "auto", "R2_REGION": "auto",
              "BLPL_BLOB_CACHE": "/x", "BLPL_MODULES_ROOT": "/app/data/modules"}
    assert set(runpath.run_env(source)) == {"BLPL_MODULES_ROOT"}
    assert not any(n.startswith(("R2_", "BLPL_BLOB_")) for n in runpath.RUN_ENV_ALLOW)


def test_a_project_with_nothing_to_fetch_starts_as_it_always_did(tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    bucket = Bucket(monkeypatch, tmp_path)
    d = FakeDriver()
    lines: list[str] = []
    assert _run(d, cfg(tmp_path), lines) == 0
    assert d.calls[0].env == {} and bucket.asked == []
    assert not any(line.startswith("blobs:") for line in lines)


def test_a_members_run_fetches_into_their_worktree_and_nobody_elses(tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    bucket = Bucket(monkeypatch, tmp_path)
    root = tmp_path / "projects"
    (root / "pathfinder" / ".git").mkdir(parents=True)
    entry = {"a.step": bucket.put(b"a")}
    manifest(root / "pathfinder" / "libraries", entry)
    for member in ("u7", "u9"):
        (root / ".worktrees" / "pathfinder" / member).mkdir(parents=True)
        (root / ".worktrees" / "pathfinder" / member / ".git").write_text("gitdir: x\n")
        manifest(root / ".worktrees" / "pathfinder" / member / "libraries", entry)

    d = FakeDriver()
    assert _run(d, cfg(tmp_path), [], member="u7") == 0

    assert (root / ".worktrees/pathfinder/u7/libraries/a.step").read_bytes() == b"a"
    assert not (root / ".worktrees/pathfinder/u9/libraries/a.step").exists()
    assert not (root / "pathfinder/libraries/a.step").exists()


def test_the_shared_library_is_fetched_where_the_worker_sees_it(tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    mods = tmp_path / "modules"
    monkeypatch.setenv("BLPL_MODULES_ROOT", str(mods))
    bucket = Bucket(monkeypatch, tmp_path)
    manifest(mods, {"vendor/WIO.step": bucket.put(b"shared", project=None)})

    lines: list[str] = []
    assert _run(FakeDriver(), cfg(tmp_path), lines) == 0
    assert (mods / "vendor/WIO.step").read_bytes() == b"shared"
    assert lines[0] == "blobs: fetched shared library: vendor/WIO.step\n"


def test_a_store_that_does_not_answer_is_said_and_the_run_still_starts(tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    bucket = Bucket(monkeypatch, tmp_path)
    bucket.fail = blobstore.BlobError("blob storage could not be reached: timed out")
    proj = tmp_path / "projects" / "pathfinder"
    c = cfg(tmp_path)
    manifest(proj / "libraries", {"U1.step": bucket.point("ab" * 32, 5)})

    d = FakeDriver()
    lines: list[str] = []
    assert _run(d, c, lines) == 0

    assert lines[0] == ("blobs: could not fetch libraries/U1.step: "
                        "blob storage could not be reached: timed out\n")
    assert not (proj / "libraries" / "U1.step").exists()
    failed = json.loads(d.calls[0].env[blob_fetch.REPORT_ENV])["failed"]
    assert failed[0]["path"] == "libraries/U1.step"


def test_with_no_store_the_run_is_told_which_files_are_absent(tmp_path, monkeypatch):
    for k in (*STORE, *OTHER_NAMES):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    c = cfg(tmp_path)
    manifest(tmp_path / "projects" / "pathfinder" / "libraries",
             {"U1.step": {"sha256": "ab" * 32, "size": 5}})

    d = FakeDriver()
    lines: list[str] = []
    assert _run(d, c, lines) == 0
    assert "blob storage is not configured" in lines[0] and "libraries/U1.step" in lines[0]
    assert json.loads(d.calls[0].env[blob_fetch.REPORT_ENV])["not_fetched"] == ["libraries/U1.step"]


def test_a_fetch_that_breaks_outright_does_not_stop_the_run(tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(blob_fetch, "fetch_missing", boom)
    d = FakeDriver()
    lines: list[str] = []
    assert _run(d, cfg(tmp_path), lines) == 0
    assert lines[0] == "blobs: could not check for files kept in blob storage: disk on fire\n"
    assert len(d.calls) == 1 and blob_fetch.REPORT_ENV not in d.calls[0].env


def test_a_run_cancelled_while_fetching_never_starts_its_container(tmp_path, monkeypatch):
    import threading

    release = threading.Event()
    order: list[str] = []

    def slow(*a, stop, **kw):
        # As the real one: it looks at stop between files and returns once told.
        while not stop() and not release.is_set():
            time.sleep(0.01)
        time.sleep(0.1)                     # the request it was in
        order.append("fetch ended")
        return {"configured": True, "fetched": [], "failed": [], "not_fetched": [], "stopped": True}

    monkeypatch.setattr(blob_fetch, "fetch_missing", slow)
    polls: list[int] = []
    marks: list[tuple[bool, float]] = []

    async def poll():
        polls.append(1)
        return "cancelling" if len(polls) >= 2 else "running"

    async def mark(active, ttl):
        marks.append((active, ttl))
        if not active:
            order.append("mark cleared")

    d = FakeDriver()
    lines: list[str] = []
    try:
        code = _run(d, cfg(tmp_path), lines, poll=poll, mark=mark, poll_every=0.05)
    finally:
        release.set()
    assert code == jobs.CANCELLED_EXIT
    # Nothing is still writing into the checkout when the mark, and after it
    # the project's gate, are let go.
    assert order == ["fetch ended", "mark cleared"]
    assert d.calls == [] and d.run_specs == []
    # The heartbeat and the agent's mark were kept up while it fetched.
    assert len(polls) == 2 and marks[0][0] is True and marks[-1] == (False, 0)
    assert "cancelled" in "".join(lines)


def test_compose_gives_the_bucket_to_the_backend_and_the_worker_only():
    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    if not compose.is_file():
        pytest.skip("the compose file is not beside the backend here")
    text = compose.read_text()
    names = ["R2_ENDPOINT", "R2_BUCKET_NAME", "R2_ACCESS_KEY_ID", "R2_SECRET_KEY", "R2_REGION",
             "BLPL_BLOB_ENDPOINT", "BLPL_BLOB_BUCKET", "BLPL_BLOB_ACCESS_KEY_ID",
             "BLPL_BLOB_SECRET_KEY", "BLPL_BLOB_REGION"]
    for name in names:
        # Passed through from the host's environment, never written here.
        assert len(re.findall(rf"^\s+- {name}=\$\{{{name}:-\}}$", text, flags=re.M)) == 2, name
        assert not re.search(rf"{name}=(?!\$\{{{name}:-\}})\S", text), name
    # Nothing forwards them into a workspace or a run.
    for line in text.splitlines():
        if "BLPL_SANDBOX_" in line and "=" in line:
            assert "R2_" not in line and "BLPL_BLOB_" not in line


pytest.importorskip("fastapi")


def test_any_member_learns_whether_there_is_a_store_and_nothing_else(client, monkeypatch):
    from conftest import sign_in

    sign_in(client, email="member@example.com")
    monkeypatch.setenv("BLPL_ADMIN_EMAILS", "admin@example.com")
    for k in (*STORE, *OTHER_NAMES):
        monkeypatch.delenv(k, raising=False)
    assert client.get("/api/blob-store").json() == {"configured": False, "host": None, "reason": ""}

    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    r = client.get("/api/blob-store")
    assert r.json() == {"configured": True, "host": None, "reason": ""}
    assert not any(v in r.text for v in STORE.values())


def test_an_admin_also_sees_the_host_or_what_is_missing_and_never_a_key(client, monkeypatch):
    from conftest import sign_in

    sign_in(client, email="admin@example.com")
    monkeypatch.setenv("BLPL_ADMIN_EMAILS", "admin@example.com")
    for k in (*STORE, *OTHER_NAMES):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("R2_ENDPOINT", STORE["R2_ENDPOINT"])
    gap = client.get("/api/blob-store").json()
    assert gap["configured"] is False and "BLPL_BLOB_SECRET_KEY" in gap["reason"]

    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    r = client.get("/api/blob-store")
    assert r.json() == {"configured": True, "host": "acct123.r2.example.com", "reason": ""}
    for secret in ("AKID-SECRET-ID", "the-secret-key", "the-bucket-name"):
        assert secret not in r.text.replace("acct123.r2.example.com", "")


def test_the_store_is_not_described_to_someone_not_signed_in(client):
    assert client.get("/api/blob-store").status_code == 401


# --- a run the worker executes itself (BLPL_RUNS_IN_WORKSPACE off) ----------------


class _Job:
    run_id = "run_1"
    project_name = "pathfinder"

    def __init__(self, env, code):
        self.env = env
        self.cmd = [sys.executable, "-c", code]


def _worker(monkeypatch, tmp_path, status="running"):
    from app import runqueue
    from app import worker as w

    monkeypatch.setattr(w, "_HEARTBEAT_EVERY", 0.2)
    monkeypatch.setattr(w, "_LOGS", tmp_path / "logs")
    monkeypatch.setattr(w.runqueue, "heartbeat", lambda s, r: status)
    monkeypatch.setattr(w, "_member", lambda job: None)

    class _S:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def commit(self): pass

    monkeypatch.setattr(w, "SessionFactory", _S)
    monkeypatch.setenv("BLPL_PROJECTS_ROOT", str(tmp_path / "projects"))
    return w, runqueue


def test_a_run_the_worker_executes_itself_gets_its_files_and_not_the_key(tmp_path, monkeypatch):
    """The default deployment: no workspace, the stage is this container's
    own subprocess, and its environment is a copy of the backend's."""
    for k, v in {**STORE, **OTHER_NAMES}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    bucket = Bucket(monkeypatch, tmp_path)
    w, _ = _worker(monkeypatch, tmp_path)
    proj = tmp_path / "projects" / "pathfinder"
    manifest(proj / "libraries", {"U1.step": bucket.put(b"solid"),
                                  "gone.step": bucket.point("ab" * 32, 5)})
    out = tmp_path / "seen.json"
    code = ("import json, os, sys; json.dump({'env': dict(os.environ), "
            f"'there': os.path.exists({str(proj / 'libraries/U1.step')!r})}}, open({str(out)!r}, 'w'))")
    job = _Job({**STORE, **OTHER_NAMES, "PATH": os.environ.get("PATH", ""), "KEEP": "1"}, code)

    assert asyncio.run(w._run_job(job)) == 0
    seen = json.loads(out.read_text())
    assert seen["there"] is True and seen["env"]["KEEP"] == "1"
    blob = json.dumps(seen["env"])
    assert not any(secret in blob for secret in (*STORE.values(), *OTHER_NAMES.values()))
    assert not any(n.startswith("R2_") for n in seen["env"])
    # What could not be fetched is the worker's to say, in the log and to the stage.
    report = json.loads(seen["env"][blob_fetch.REPORT_ENV])
    assert report["fetched"] == ["libraries/U1.step"] and len(report["failed"]) == 1
    log = (tmp_path / "logs").glob("*")
    assert "blobs: fetched libraries/U1.step" in "".join(p.read_text() for p in log)


def test_a_run_the_worker_executes_itself_is_not_started_when_cancelled_in_the_fetch(
        tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    w, _ = _worker(monkeypatch, tmp_path, status="cancelling")
    (tmp_path / "projects" / "pathfinder").mkdir(parents=True)
    ended: list[bool] = []

    def slow(*a, stop, **kw):
        while not stop():
            time.sleep(0.01)
        ended.append(True)
        return {"configured": True, "fetched": [], "failed": [], "not_fetched": []}

    monkeypatch.setattr(blob_fetch, "fetch_missing", slow)
    started = tmp_path / "started"
    job = _Job({"PATH": os.environ.get("PATH", "")}, f"open({str(started)!r}, 'w')")
    assert asyncio.run(w._run_job(job)) == jobs.CANCELLED_EXIT
    assert ended == [True] and not started.exists()


def test_a_run_the_worker_executes_itself_gets_the_shared_library_it_will_load(tmp_path, monkeypatch):
    """With no BLPL_MODULES_ROOT the stages load the library in the home
    folder, and the stage has no key to fetch its files with."""
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    bucket = Bucket(monkeypatch, tmp_path)
    w, _ = _worker(monkeypatch, tmp_path)
    (tmp_path / "projects" / "pathfinder").mkdir(parents=True)
    from blpl.core.symbol_resolution import shared_modules_root

    home_lib = shared_modules_root()
    assert str(home_lib).startswith(str(tmp_path / "home"))
    manifest(home_lib, {"vendor/WIO.step": bucket.put(b"shared", project=None)})
    named = tmp_path / "named"
    manifest(named, {"vendor/N.step": bucket.put(b"named", project=None)})

    job = _Job({"PATH": os.environ.get("PATH", "")}, "pass")
    assert asyncio.run(w._run_job(job)) == 0
    assert (home_lib / "vendor/WIO.step").read_bytes() == b"shared"
    # A run given its own library gets that one fetched.
    job = _Job({"PATH": os.environ.get("PATH", ""), "BLPL_MODULES_ROOT": str(named)}, "pass")
    assert asyncio.run(w._run_job(job)) == 0
    assert (named / "vendor/N.step").read_bytes() == b"named"


# --- pointers: what a project may fetch is what was issued to it -----------------


def test_a_hash_written_into_a_manifest_fetches_nothing_on_the_server(tmp_path, monkeypatch):
    """The hole pointers close: a member who learned another project's file
    hash lists it in their own blobs.json."""
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    bucket = Bucket(monkeypatch, tmp_path)
    theirs = bucket.put(b"another project's model", project="someone-elses")
    sha = hashlib.sha256(b"another project's model").hexdigest()
    proj = tmp_path / "projects" / "pathfinder"
    c = cfg(tmp_path)
    manifest(proj / "libraries", {"by-hash.step": {"sha256": sha, "size": 23},
                                  "by-their-pointer.step": theirs})
    lines: list[str] = []
    assert _run(FakeDriver(), c, lines) == 0
    assert not (proj / "libraries/by-hash.step").exists()
    assert not (proj / "libraries/by-their-pointer.step").exists()
    assert bucket.asked == []          # the bucket was never asked for either
    assert "named by its hash" in lines[0] and "by-hash.step" in lines[0]
    assert "was not issued for this project" in lines[1]


def test_a_library_pointer_is_not_a_project_pointer_and_the_other_way(tmp_path, monkeypatch):
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    mods = tmp_path / "modules"
    monkeypatch.setenv("BLPL_MODULES_ROOT", str(mods))
    bucket = Bucket(monkeypatch, tmp_path)
    proj = tmp_path / "projects" / "pathfinder"
    c = cfg(tmp_path)
    manifest(proj, {"lib.step": bucket.put(b"library file", project=None)})
    manifest(mods, {"proj.step": bucket.put(b"project file")})
    lines: list[str] = []
    assert _run(FakeDriver(), c, lines) == 0
    assert not (proj / "lib.step").exists() and not (mods / "proj.step").exists()
    assert bucket.asked == []
