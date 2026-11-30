"""Phase 2: a claimed run, executed in its project's workspace.

These cover the DB-free half (sandbox/jobs.py): which secrets a run is given,
the storage a workspace binds, the proxy accepting exactly that storage and
no other, and cancellation through the poll. The worker's half is
test_worker_workspace.py.
"""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from app.sandbox import jobs, runpath
from app.sandbox.docker import DockerConfig, build_create_body
from app.sandbox.fake import FakeDriver
from app.sandbox.policy import ProxyPolicy, Refused
from app.sandbox.proxy import DockerProxy, Request

PY = "/opt/blpl-venv/bin/python"
HOST = "/srv/blpl/app/data/projects"

QUEUED_ENV = {
    # What _stage_env queues today: the backend's whole environment...
    "BLPL_DATABASE_URL": "postgresql://blpl:hunter2@db/blpl",
    "BLPL_SERVER_KEY": "k" * 44,
    "SMTP_PASS": "p",
    "DIGIKEY_OAUTH_CLIENT_SECRET": "dk", "MOUSER_SEARCH_API_KEY": "mk",
    "BLPL_MODULES_ROOT": "/app/data/modules", "PATH": "/usr/bin",
    # ...plus the member's chain.
    "HDM_LLM_CHAIN": json.dumps([{"provider": "anthropic", "endpoint": "main",
                                  "model": "m", "base_url": "", "key_env": "BLPL_LLM_KEY__MAIN"}]),
    "HDM_LLM_PROVIDER": "anthropic",
    "BLPL_LLM_KEY__MAIN": "sk-member",
    "BLPL_LLM_KEY__UNUSED": "sk-not-in-chain",
    "ANTHROPIC_API_KEY": "sk-member",
}


def cfg(tmp_path) -> jobs.WorkspaceRunConfig:
    # A real project directory: the mounts are checked against the disk.
    (tmp_path / "projects" / "pathfinder").mkdir(parents=True, exist_ok=True)
    return jobs.WorkspaceRunConfig.from_env({
        "BLPL_SANDBOX_HOST_PROJECTS": HOST,
        "BLPL_PROJECTS_ROOT": str(tmp_path / "projects"),
        "BLPL_SANDBOX_LIBRARIES": "/srv/blpl/core/kicad-symbols:/app/kicad-symbols,"
                                  "/srv/blpl/app/data/modules:/app/data/modules",
        "BLPL_SANDBOX_HTTP_PROXY": "http://squid:3128",
        "BLPL_SANDBOX_NO_PROXY": "ollama,clamav",
    })


def test_enabled_only_by_the_explicit_flag():
    assert not jobs.enabled({})
    assert not jobs.enabled({"BLPL_RUNS_IN_WORKSPACE": "true"})
    assert jobs.enabled({"BLPL_RUNS_IN_WORKSPACE": "1"})


def test_an_llm_run_gets_its_chain_and_only_the_keys_the_chain_names():
    cmd = [PY, "-m", "blpl.core.cli", "stage1", "--project-dir", "/app/data/projects/p"]
    got = jobs.operation_inject(cmd, QUEUED_ENV)
    assert got == {
        "HDM_LLM_CHAIN": QUEUED_ENV["HDM_LLM_CHAIN"], "HDM_LLM_PROVIDER": "anthropic",
        "BLPL_LLM_KEY__MAIN": "sk-member", "ANTHROPIC_API_KEY": "sk-member",
    }


def test_distributor_credentials_only_reach_a_run_that_includes_stage8():
    plain = {k: v for k, v in QUEUED_ENV.items() if not k.startswith(("HDM_", "BLPL_LLM", "ANTH"))}
    for cmd in ([PY, "-m", "blpl.core.cli", "stage6"],
                [PY, "-m", "blpl.core.release"],
                [PY, "-m", "blpl.core.cli", "run", "--from", "stage0", "--to", "stage7"]):
        assert jobs.operation_inject(cmd, plain) == {}
    for cmd in ([PY, "-m", "blpl.core.cli", "stage8"],
                [PY, "-m", "blpl.core.cli", "run", "--from", "stage0", "--to", "stage8"]):
        assert jobs.operation_inject(cmd, plain) == {
            "DIGIKEY_OAUTH_CLIENT_SECRET": "dk", "MOUSER_SEARCH_API_KEY": "mk"}


def test_the_allowance_is_cpus_and_memory_per_cpu_from_the_environment(tmp_path):
    """pet-collar's eight routing attempts ran two at a time in a workspace
    with sixteen idle cores under it: the allowance was a constant in code."""
    GiB = 1024**3
    # Unset: what it always was, 2 CPUs and 2 GiB each.
    r = cfg(tmp_path).resources
    assert (r.nano_cpus, r.memory_bytes) == (2_000_000_000, 4 * GiB)
    set_ = lambda **kw: jobs.WorkspaceRunConfig.from_env({"BLPL_SANDBOX_HOST_PROJECTS": HOST, **kw}).resources
    # app/docker-compose.yml's values.
    r = set_(BLPL_SANDBOX_CPUS="8", BLPL_SANDBOX_MEMORY_PER_CPU_GB="2")
    assert (r.nano_cpus, r.memory_bytes) == (8_000_000_000, 16 * GiB)
    # Memory follows the CPUs, so more attempts at once never means less each.
    assert set_(BLPL_SANDBOX_CPUS="4").memory_bytes == 8 * GiB
    r = set_(BLPL_SANDBOX_CPUS="1.5", BLPL_SANDBOX_MEMORY_PER_CPU_GB="0.5")
    assert (r.nano_cpus, r.memory_bytes) == (1_500_000_000, int(0.75 * GiB))
    # The other ceilings are not the environment's to move.
    assert (r.pids, r.tmp_bytes) == (512, GiB)
    # An empty value is unset: compose passes "" for a variable nobody set.
    assert set_(BLPL_SANDBOX_CPUS="", BLPL_SANDBOX_MEMORY_PER_CPU_GB="  ").nano_cpus == 2_000_000_000


@pytest.mark.parametrize("name", ["BLPL_SANDBOX_CPUS", "BLPL_SANDBOX_MEMORY_PER_CPU_GB"])
@pytest.mark.parametrize("bad", ["0", "-2", "eight", "nan", "inf"])
def test_an_allowance_that_is_not_a_positive_number_is_refused_at_start(name, bad):
    with pytest.raises(ValueError, match=name):
        jobs.WorkspaceRunConfig.from_env({"BLPL_SANDBOX_HOST_PROJECTS": HOST, name: bad})


def test_the_compose_files_allowance_is_one_the_socket_proxy_accepts():
    """Set in one file and capped in another: the default must fit the cap,
    or every workspace is refused at its first run."""
    import re
    from pathlib import Path

    from app.sandbox import policy
    from app.sandbox.driver import Resources

    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    if not compose.is_file():
        pytest.skip("the compose file is not beside the backend here")
    text = compose.read_text()
    env = {}
    for name in ("BLPL_SANDBOX_CPUS", "BLPL_SANDBOX_MEMORY_PER_CPU_GB"):
        found = set(re.findall(rf"- {name}=\$\{{{name}:-([^}}]+)\}}", text))
        assert len(found) == 1, f"{name}: the backend and the worker must be given the same default"
        env[name] = found.pop()
    r = Resources.from_env(env)
    p = policy.ProxyPolicy.__dataclass_fields__
    assert r.nano_cpus <= p["max_nano_cpus"].default and r.memory_bytes <= p["max_memory"].default


def test_config_refuses_a_relative_or_missing_host_path():
    with pytest.raises(ValueError, match="BLPL_SANDBOX_HOST_PROJECTS"):
        jobs.WorkspaceRunConfig.from_env({})
    with pytest.raises(ValueError, match="BLPL_SANDBOX_HOST_PROJECTS"):
        jobs.WorkspaceRunConfig.from_env({"BLPL_SANDBOX_HOST_PROJECTS": "./data/projects"})
    with pytest.raises(ValueError, match="LIBRARIES"):
        jobs.WorkspaceRunConfig.from_env({"BLPL_SANDBOX_HOST_PROJECTS": HOST,
                                          "BLPL_SANDBOX_LIBRARIES": "kicad-symbols"})


def test_spec_binds_the_project_and_its_worktrees_at_the_workers_own_paths(tmp_path):
    c = cfg(tmp_path)
    spec = jobs.spec_for(c, "pathfinder")
    root = str(tmp_path / "projects")
    assert (spec.storage.source, spec.storage.target) == (f"{HOST}/pathfinder", f"{root}/pathfinder")
    (wt,) = spec.extra_storage
    assert (wt.source, wt.target) == (f"{HOST}/.worktrees/pathfinder",
                                      f"{root}/.worktrees/pathfinder")
    assert (tmp_path / "projects" / ".worktrees" / "pathfinder").is_dir()
    assert all(m.read_only for m in spec.libraries)
    assert spec.env["HTTPS_PROXY"] == "http://squid:3128"
    assert spec.env["NO_PROXY"] == "ollama,clamav"
    for bad in ("../victim", ".worktrees", "a/b", ""):
        with pytest.raises(ValueError):
            jobs.spec_for(c, bad)


# -- the proxy accepts exactly this storage ----------------------------------------


class _Upstream:
    async def get_json(self, path):
        return 404, None


def _policy() -> ProxyPolicy:
    return ProxyPolicy(images=frozenset({"blpl-workspace:dev"}),
                       networks=frozenset({"blpl-egress"}),
                       ro_bind_roots=("/srv/blpl/core/kicad-symbols", "/srv/blpl/app/data/modules"),
                       project_bind_roots=(HOST,))


def _create(body):
    req = Request("POST", "/containers/create", {"name": "blpl-ws-x"}, json.dumps(body).encode())
    return asyncio.run(DockerProxy(_policy(), _Upstream()).decide(req))


def test_proxy_accepts_the_phase2_spec(tmp_path):
    body = build_create_body(jobs.spec_for(cfg(tmp_path), "pathfinder"),
                             DockerConfig(network="blpl-egress"))
    assert json.loads(_create(body).body) == body


@pytest.mark.parametrize("source", [
    f"{HOST}/victim",                  # another project
    f"{HOST}/.worktrees/victim",       # another project's worktrees
    HOST,                              # every project
    f"{HOST}/.worktrees",              # every member's worktree
    f"{HOST}/.sealed",                 # the old blob directory
    "/srv/blpl/app/data/sealed",       # the sealed blobs
    f"{HOST}/pathfinder/.git",         # a subdirectory, not the project
    "/srv/blpl/app/data",              # server.key's directory
    "/srv/blpl/app/data/modules",      # a library, writable
])
def test_proxy_refuses_any_other_writable_bind(tmp_path, source):
    body = build_create_body(jobs.spec_for(cfg(tmp_path), "pathfinder"),
                             DockerConfig(network="blpl-egress"))
    body["HostConfig"]["Mounts"].append(
        {"Type": "bind", "Source": source, "Target": "/x", "ReadOnly": False})
    with pytest.raises(Refused, match="writable bind"):
        _create(body)


def test_a_project_label_that_is_not_a_name_gets_no_writable_bind(tmp_path):
    body = build_create_body(jobs.spec_for(cfg(tmp_path), "pathfinder"),
                             DockerConfig(network="blpl-egress"))
    body["Labels"]["blpl.project"] = "../pathfinder"
    with pytest.raises(Refused, match="writable bind"):
        _create(body)


# -- running and cancelling ----------------------------------------------------------


def test_a_claimed_run_executes_in_its_own_container_with_only_its_own_secrets(tmp_path):
    d = FakeDriver(script=lambda call: (0, [("stdout", b"stage1 ok\n")]))
    lines: list[str] = []
    cmd = [PY, "-m", "blpl.core.cli", "stage1", "--project-dir",
           str(tmp_path / "projects" / "pathfinder")]

    async def poll():
        return "running"

    code = asyncio.run(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="r1", cmd=cmd,
        env=QUEUED_ENV, log=lines.append, poll=poll))
    assert code == 0 and lines == ["stage1 ok\n"]
    (call,) = d.calls
    assert call.key.role == "run"  # never the shared workspace container
    assert call.argv == cmd  # unchanged: same paths, same interpreter
    assert set(call.env) == {"BLPL_MODULES_ROOT", "HDM_LLM_CHAIN", "HDM_LLM_PROVIDER",
                             "BLPL_LLM_KEY__MAIN", "ANTHROPIC_API_KEY"}


def test_a_cancel_seen_by_the_poll_stops_the_run_even_when_it_is_silent(tmp_path):
    async def silent(call):
        await asyncio.Event().wait()

    d = FakeDriver(script=silent)
    polls: list[int] = []

    async def poll():
        polls.append(1)
        return "cancelling" if len(polls) >= 2 else "running"

    async def go():
        return await asyncio.wait_for(jobs.run_job_in_container(
            d, cfg(tmp_path), project_name="pathfinder", run_id="r1", cmd=[sys.executable],
            env={}, log=lambda s: None, poll=poll, poll_every=0.05), timeout=5)

    assert asyncio.run(go()) == jobs.CANCELLED_EXIT
    assert len(polls) == 2
    assert d.calls[0].cancelled and d.boxes == {}


# -- phase 4: a container per run ---------------------------------------------------------


def test_a_run_container_gets_the_projects_git_read_only(tmp_path):
    c = cfg(tmp_path)
    (tmp_path / "projects" / "pathfinder" / ".git").mkdir(parents=True)
    spec = jobs.run_spec_for(c, "pathfinder", "run_abc")
    assert spec.key.role == "run" and spec.key.container_name().startswith("blpl-run-")
    (git,) = spec.overlays
    assert git.read_only and git.source == f"{HOST}/pathfinder/.git"
    assert git.target == f"{tmp_path / 'projects'}/pathfinder/.git"
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    assert json.loads(_create_named(body, spec.key.container_name()).body) == body


def _create_named(body, name):
    req = Request("POST", "/containers/create", {"name": name}, json.dumps(body).encode())
    return asyncio.run(DockerProxy(_policy(), _Upstream()).decide(req))


@pytest.mark.parametrize("source, ro", [
    (f"{HOST}/victim/.git", True),        # another project's history
    (f"{HOST}/pathfinder/.git", False),   # its own, but writable
    (f"{HOST}/pathfinder/design", True),  # read-only, but not .git: not on the list
    (f"{HOST}/.worktrees/pathfinder/.git", True),
])
def test_proxy_refuses_any_other_overlay(tmp_path, source, ro):
    c = cfg(tmp_path)
    (tmp_path / "projects" / "pathfinder" / ".git").mkdir(parents=True)
    spec = jobs.run_spec_for(c, "pathfinder", "r1")
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    body["HostConfig"]["Mounts"].append({"Type": "bind", "Source": source, "Target": "/x",
                                         "ReadOnly": ro})
    with pytest.raises(Refused):
        _create_named(body, spec.key.container_name())


def test_a_run_in_a_container_marks_the_workspace_and_filters_its_env(tmp_path):
    d = FakeDriver(script=lambda call: (2, [("stdout", b"done\n")]))
    marks: list[tuple[bool, float]] = []

    async def mark(active, ttl):
        marks.append((active, ttl))

    async def poll():
        return "running"

    lines: list[str] = []
    code = asyncio.run(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="run_1", cmd=[PY, "-m", "x"],
        env=QUEUED_ENV, log=lines.append, poll=poll, mark=mark))
    assert code == 2 and lines == ["done\n"]
    assert marks[0][0] is True and marks[-1] == (False, 0)
    (spec,) = d.run_specs
    assert spec.key.role == "run"
    assert "BLPL_DATABASE_URL" not in d.calls[0].env and "BLPL_LLM_KEY__MAIN" in d.calls[0].env


def test_cancelling_a_run_container_stops_it(tmp_path):
    async def forever(call):
        await asyncio.Event().wait()

    d = FakeDriver(script=forever)
    polls: list[int] = []

    async def poll():
        polls.append(1)
        return "cancelling"

    code = asyncio.run(asyncio.wait_for(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="r", cmd=["x"], env={},
        log=lambda s: None, poll=poll, poll_every=0.05), timeout=5))
    assert code == jobs.CANCELLED_EXIT
    assert d.calls[0].cancelled and ("stop", d.run_specs[0].key) in d.ops


def test_a_range_run_keeps_every_tasks_chain_and_exactly_their_keys():
    """main._inject_llm_env_for_tasks for stage0..stage1 routed to two
    providers: the task map and both keys reach the run, nothing else does."""
    chains = {
        "stage0": [{"provider": "ollama", "endpoint": "local", "model": "m0",
                    "base_url": "http://ollama:11434", "key_env": ""}],
        "stage1": [{"provider": "anthropic", "endpoint": "main", "model": "m1",
                    "base_url": "", "key_env": "BLPL_LLM_KEY__MAIN"},
                   {"provider": "openai", "endpoint": "backup", "model": "m2",
                    "base_url": "", "key_env": "BLPL_LLM_KEY__BACKUP"}],
    }
    queued = {
        "HDM_LLM_CHAIN": json.dumps(chains["stage0"]), "HDM_LLM_PROVIDER": "ollama",
        "HDM_LLM_MODEL": "m0", "HDM_LLM_CHAINS": json.dumps(chains),
        "BLPL_LLM_KEY__MAIN": "sk-main", "BLPL_LLM_KEY__BACKUP": "sk-backup",
        "BLPL_LLM_KEY__UNRELATED": "sk-not-routed", "BLPL_SERVER_KEY": "k",
    }
    cmd = [PY, "-m", "blpl.core.cli", "run", "--from", "stage0", "--to", "stage1"]
    got = jobs.operation_inject(cmd, queued)
    assert json.loads(got["HDM_LLM_CHAINS"]) == chains
    assert {k for k in got if k.startswith("BLPL_LLM_KEY__")} == {
        "BLPL_LLM_KEY__MAIN", "BLPL_LLM_KEY__BACKUP"}
    assert "BLPL_SERVER_KEY" not in got and "BLPL_LLM_KEY__UNRELATED" not in got
    # And end to end through the run's environment.
    from app.sandbox.runpath import run_env
    env = run_env({**queued, "BLPL_EXTRACT_MAX_TOKENS": "32000"}, got)
    assert env["HDM_LLM_CHAINS"] and env["BLPL_EXTRACT_MAX_TOKENS"] == "32000"


def _two_members(tmp_path):
    root = tmp_path / "projects"
    (root / "pathfinder" / ".git").mkdir(parents=True)
    for m in ("u7", "u9"):
        (root / ".worktrees" / "pathfinder" / m).mkdir(parents=True)
        (root / ".worktrees" / "pathfinder" / m / ".git").write_text("gitdir: x\n")
    return root


def test_a_members_run_gets_only_their_own_worktree(tmp_path):
    """Codex, PR #20: every member's worktree went into every run, so one
    member's stage could read or wreck another's uncommitted work."""
    c = cfg(tmp_path)
    _two_members(tmp_path)
    spec = jobs.run_spec_for(c, "pathfinder", "r1", "u7")
    assert (spec.storage.source, spec.storage.read_only) == (
        f"{HOST}/.worktrees/pathfinder/u7", False)
    assert spec.extra_storage == ()
    # Git data read-only: the shared object store, and this member's gitfile.
    assert {m.source for m in spec.overlays} == {
        f"{HOST}/pathfinder/.git", f"{HOST}/.worktrees/pathfinder/u7/.git"}
    assert all(m.read_only for m in spec.overlays)
    every = [m.source for m in (spec.storage, *spec.extra_storage, *spec.overlays)]
    assert not any("u9" in s for s in every)
    assert f"{HOST}/pathfinder" not in every  # the owner's working copy
    assert spec.extra_labels["blpl.checkout"] == "u7"
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    assert json.loads(_create_named(body, spec.key.container_name()).body) == body


def test_the_owners_run_gets_only_the_owners_checkout(tmp_path):
    c = cfg(tmp_path)
    _two_members(tmp_path)
    spec = jobs.run_spec_for(c, "pathfinder", "r1")
    assert spec.storage.source == f"{HOST}/pathfinder" and spec.extra_storage == ()
    assert {m.source for m in spec.overlays} == {f"{HOST}/pathfinder/.git"}
    assert spec.extra_labels["blpl.checkout"] == "owner"
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    assert json.loads(_create_named(body, spec.key.container_name()).body) == body
    with pytest.raises(ValueError):
        jobs.run_spec_for(c, "pathfinder", "r1", "../u9")


@pytest.mark.parametrize("source, ro, label", [
    (f"{HOST}/.worktrees/pathfinder/u9", False, "u7"),       # another member's worktree
    (f"{HOST}/.worktrees/pathfinder/u9/.git", True, "u7"),   # another member's gitfile
    (f"{HOST}/pathfinder", False, "u7"),                     # the owner's checkout
    (f"{HOST}/.worktrees/pathfinder", False, "u7"),          # every member's
    (f"{HOST}/.worktrees/pathfinder/u7", False, "owner"),    # a member's, in the owner's run
    (f"{HOST}/pathfinder", False, ""),                       # a run naming nobody
])
def test_the_proxy_lets_a_run_bind_only_its_invokers_checkout(tmp_path, source, ro, label):
    c = cfg(tmp_path)
    _two_members(tmp_path)
    spec = jobs.run_spec_for(c, "pathfinder", "r1", "u7")
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    body["Labels"]["blpl.checkout"] = label
    body["HostConfig"]["Mounts"] = [m for m in body["HostConfig"]["Mounts"]
                                    if m["Target"].endswith("/.git") or m.get("ReadOnly")]
    body["HostConfig"]["Mounts"].append({"Type": "bind", "Source": source, "Target": "/x",
                                         "ReadOnly": ro})
    with pytest.raises(Refused):
        _create_named(body, spec.key.container_name())


@pytest.mark.parametrize("source, ro", [
    (f"{HOST}/.worktrees/victim/u9/.git", True),        # another project's gitfile
    (f"{HOST}/.worktrees/pathfinder/u9/.git", False),   # its own, writable
    (f"{HOST}/.worktrees/pathfinder/u9/sub", False),    # not a worktree root
    (f"{HOST}/.worktrees/pathfinder/../victim", False),
])
def test_proxy_refuses_other_worktree_mounts(tmp_path, source, ro):
    c = cfg(tmp_path)
    (tmp_path / "projects" / "pathfinder" / ".git").mkdir(parents=True)
    spec = jobs.run_spec_for(c, "pathfinder", "r1")
    body = build_create_body(spec, DockerConfig(network="blpl-egress"))
    body["HostConfig"]["Mounts"].append({"Type": "bind", "Source": source, "Target": "/x",
                                         "ReadOnly": ro})
    with pytest.raises(Refused):
        _create_named(body, spec.key.container_name())



def test_a_reclaimed_run_container_is_followed_and_not_snapshotted_again(tmp_path):
    """The first worker snapshotted, started the run container and died. The
    retry must neither snapshot again nor start a second container: it follows
    the first (Codex, PR #20)."""
    import app.sandbox.fake as fake_mod

    c = cfg(tmp_path)
    spec = jobs.run_spec_for(c, "pathfinder", "run_3")
    d = FakeDriver()
    d.boxes[spec.key] = fake_mod._Box(spec, jobs.State.RUNNING, "first", argv=["x"],
                                      outcome=(0, [("stdout", b"first attempt finished\n")]))
    snaps: list[str] = []

    async def snap(label):
        snaps.append(label)

    async def poll():
        return "running"

    lines: list[str] = []
    code = asyncio.run(jobs.run_job_in_container(
        d, c, project_name="pathfinder", run_id="run_3", cmd=["x"], env={},
        log=lines.append, poll=poll, snapshot=snap))
    assert code == 0 and "first attempt finished" in "".join(lines)
    assert snaps == [] and ("reattach", spec.key) in d.ops and d.calls == []


# -- what crosses into a workspace: the quarantine policy (Codex, PR #20) ---------


SCANNING = {
    "BLPL_SANDBOX_HOST_PROJECTS": HOST,
    "BLPL_SANDBOX_HTTP_PROXY": "http://squid:3128",
    "BLPL_SANDBOX_NO_PROXY": "localhost,127.0.0.1",
    "BLPL_CLAMD_HOST": "clamav",
    "BLPL_CLAMD_PORT": "3310",
    "BLPL_QUARANTINE_REQUIRE_SCAN": "1",
    "OLLAMA_HOST": "http://ollama:11434",
}


def test_a_workspace_carries_the_scanner_and_the_requirement_to_use_it(tmp_path):
    (tmp_path / "projects" / "pathfinder").mkdir(parents=True)
    c = jobs.WorkspaceRunConfig.from_env({**SCANNING, "BLPL_PROJECTS_ROOT": str(tmp_path / "projects")})
    env = jobs.spec_for(c, "pathfinder").env
    assert env["BLPL_CLAMD_HOST"] == "clamav" and env["BLPL_CLAMD_PORT"] == "3310"
    assert env["BLPL_QUARANTINE_REQUIRE_SCAN"] == "1"
    # clamd is not HTTP and ollama is not on the far side of squid, whatever
    # the operator listed.
    no_proxy = env["NO_PROXY"].split(",")
    assert {"clamav", "ollama", "localhost"} <= set(no_proxy)
    assert env["no_proxy"] == env["NO_PROXY"]


def test_a_scanner_the_workspace_cannot_reach_makes_it_hold_rather_than_release():
    for source in ({"BLPL_CLAMD_SOCKET": "/run/clamd/clamd.sock"},
                   {"BLPL_CLAMD_HOST": "127.0.0.1"},
                   {"BLPL_CLAMD_HOST": "localhost", "BLPL_QUARANTINE_REQUIRE_SCAN": "0"}):
        env = jobs.workspace_env(source)
        assert env["BLPL_QUARANTINE_REQUIRE_SCAN"] == "1", source
        assert "BLPL_CLAMD_HOST" not in env and "BLPL_CLAMD_SOCKET" not in env
        # The same rule for a run's own environment.
        assert runpath.run_env(source)["BLPL_QUARANTINE_REQUIRE_SCAN"] == "1"
    # No scanner and no requirement on the control plane: nothing to keep.
    assert jobs.workspace_env({}) == {}
    # A reachable scanner without a requirement crosses as the operator set it.
    env = jobs.workspace_env({"BLPL_CLAMD_HOST": "clamav", "BLPL_QUARANTINE_REQUIRE_SCAN": "0"})
    assert env == {"BLPL_CLAMD_HOST": "clamav", "BLPL_QUARANTINE_REQUIRE_SCAN": "0"}


def test_the_remote_policy_reaches_the_agent_that_enforces_it():
    env = jobs.workspace_env({"BLPL_GIT_ALLOWED_PROTOCOLS": "https"})
    assert env["BLPL_GIT_ALLOWED_PROTOCOLS"] == "https"


# -- a monitor that fails stops its run (Codex, PR #20) -------------------------------


@pytest.mark.parametrize("failing", ["mark", "poll"])
def test_a_run_container_is_stopped_when_monitoring_fails(tmp_path, failing):
    """Mark renewal or a poll raising mid-run: the container is gone before
    the call returns, and the mark is cleared only after that."""
    async def forever(call):
        await asyncio.Event().wait()

    d = FakeDriver(script=forever)
    events: list[str] = []
    marks = {"n": 0}

    async def mark(active, ttl):
        if active:
            marks["n"] += 1
            if failing == "mark" and marks["n"] > 1:
                raise RuntimeError("agent unreachable")
        else:
            events.append("unmark" + ("" if d.boxes else ":container-gone"))

    async def poll():
        if failing == "poll":
            raise RuntimeError("database gone")
        return "running"

    with pytest.raises(RuntimeError):
        asyncio.run(asyncio.wait_for(jobs.run_job_in_container(
            d, cfg(tmp_path), project_name="pathfinder", run_id="r", cmd=["x"], env={},
            log=lambda s: None, poll=poll, mark=mark, poll_every=0.05), timeout=5))
    assert d.calls[0].cancelled and ("stop", d.run_specs[0].key) in d.ops
    assert d.boxes == {}
    assert events == ["unmark:container-gone"]


def test_a_silent_run_is_stopped_when_polling_fails(tmp_path):
    """Without a mark (no agent), a poll that raises still stops the run's
    container before the call returns."""
    async def forever(call):
        await asyncio.Event().wait()

    d = FakeDriver(script=forever)

    async def poll():
        raise RuntimeError("database gone")

    async def go():
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(jobs.run_job_in_container(
                d, cfg(tmp_path), project_name="pathfinder", run_id="r1", cmd=["x"], env={},
                log=lambda s: None, poll=poll, poll_every=0.05), timeout=5)
        # Before the loop shuts down, which would cancel a leftover anyway.
        assert d.calls and d.calls[-1].cancelled

    asyncio.run(go())


def test_an_agent_run_is_cancelled_when_following_it_fails():
    calls = []

    class Client:
        def run_start(self, cmd, env, workdir, run_id):
            return "r1"

        def run_read(self, rid, offset):
            raise ConnectionError("agent went away")

        def run_cancel(self, rid):
            calls.append(("cancel", rid))

        def close(self):
            calls.append(("close",))

    async def connect():
        return Client()

    async def poll():
        return "running"

    with pytest.raises(ConnectionError):
        asyncio.run(jobs.run_job_via_agent(connect, cmd=["x"], env={}, log=lambda s: None,
                                           poll=poll, run_id="r1"))
    assert calls == [("cancel", "r1"), ("close",)]


# -- a backend without the project mount builds specs from names (Codex, PR #20) -------


def test_without_the_mount_a_spec_is_built_without_touching_the_mask(tmp_path):
    mask = tmp_path / "masked"
    mask.mkdir()
    mask.chmod(0o555)  # what the mountless layout's read-only tmpfs is
    try:
        c = jobs.WorkspaceRunConfig.from_env({
            "BLPL_SANDBOX_HOST_PROJECTS": HOST, "BLPL_PROJECTS_ROOT": str(mask),
            "BLPL_PROJECT_MOUNT": "absent"})
        assert c.sees_projects is False
        spec = jobs.spec_for(c, "pathfinder")
    finally:
        mask.chmod(0o755)
    assert list(mask.iterdir()) == []
    assert (spec.storage.source, spec.storage.target) == (f"{HOST}/pathfinder", f"{mask}/pathfinder")
    (wt,) = spec.extra_storage
    assert wt.source == f"{HOST}/.worktrees/pathfinder"
    # With the mount, the same call still creates and checks.
    assert jobs.WorkspaceRunConfig.from_env({"BLPL_SANDBOX_HOST_PROJECTS": HOST}).sees_projects


def test_the_worker_gives_every_project_its_worktrees_directory(tmp_path):
    root = tmp_path / "projects"
    for name in ("a", "b", ".sealed", ".worktrees"):
        (root / name).mkdir(parents=True)
    (root / ".worktrees" / "b").mkdir()
    (root / "link").symlink_to(root / "a")
    assert jobs.ensure_worktree_dirs(root) == ["a"]
    assert (root / ".worktrees" / "a").is_dir()
    assert not (root / ".worktrees" / "link").exists()


def test_a_run_containers_egress_credential_reaches_that_run_only(tmp_path):
    d = FakeDriver(script=lambda call: (0, []))

    async def poll():
        return "running"

    grant = {"HTTPS_PROXY": "http://g-1:t@squid:3128", "BLPL_FETCH_AUTH": "g-1:t"}
    asyncio.run(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="r", cmd=["x"], env={},
        log=lambda s: None, poll=poll, extra_inject=grant))
    assert {k: d.calls[0].env[k] for k in grant} == grant
    # The workspace container itself carries no credential.
    assert "g-1" not in json.dumps(dict(jobs.spec_for(cfg(tmp_path), "pathfinder").env))


def test_a_first_attempt_that_never_started_is_run_again_not_followed(tmp_path):
    """The fake driver models Docker's `created` as STARTING: the retry runs
    the command and records its own result."""
    from app.sandbox.driver import State
    from app.sandbox.fake import _Box

    d = FakeDriver(script=lambda call: (5, [("stdout", b"ran\n")]))
    spec = jobs.run_spec_for(cfg(tmp_path), "pathfinder", "r")
    d.boxes[spec.key] = _Box(spec, State.STARTING, "run-old", argv=["x"], outcome=(0, []))

    async def poll():
        return "running"

    lines: list[str] = []
    code = asyncio.run(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="r", cmd=["x"], env={},
        log=lines.append, poll=poll))
    assert code == 5 and "ran\n" in "".join(lines)
    assert ("remove_orphan", spec.key) in d.ops and ("reattach", spec.key) not in d.ops


# -- no stage runs in a shared container (Codex, PR #20) ----------------------------------


def test_a_config_asking_for_the_shared_container_is_refused():
    jobs.check_run_isolation({})
    jobs.check_run_isolation({"BLPL_RUNS_IN_CONTAINER": "1"})  # the old opt-in, now a no-op
    for value in ("0", "false", "no"):
        with pytest.raises(ValueError, match="shared"):
            jobs.check_run_isolation({"BLPL_RUNS_IN_CONTAINER": value})
    assert not hasattr(jobs, "run_job"), "the shared-container run path is gone"


def test_run_output_decodes_characters_split_across_chunks(tmp_path):
    ohm = "Ω".encode()
    d = FakeDriver(script=lambda call: (0, [("stdout", b"R1 10k" + ohm[:1]),
                                            ("stdout", ohm[1:] + b"\n")]))
    lines: list[str] = []

    async def poll():
        return "running"

    asyncio.run(jobs.run_job_in_container(
        d, cfg(tmp_path), project_name="pathfinder", run_id="r1", cmd=["x"], env={},
        log=lines.append, poll=poll))
    assert "".join(lines) == "R1 10kΩ\n"


def test_cancelling_the_caller_stops_the_run_container(tmp_path):
    started = asyncio.Event()

    async def forever(call):
        started.set()
        await asyncio.Event().wait()

    d = FakeDriver(script=forever)

    async def poll():
        return "running"

    async def scenario():
        task = asyncio.create_task(jobs.run_job_in_container(
            d, cfg(tmp_path), project_name="pathfinder", run_id="r1",
            cmd=["blpl", "autoroute"], env={}, log=lambda s: None, poll=poll))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert d.calls[0].cancelled and d.boxes == {}



def test_a_run_waits_for_a_seal_in_progress_and_then_does_not_start(tmp_path):
    """A seal holds the project's gate from stopping the workspace to the
    archive; a run claimed meanwhile waits for it, finds the project sealed,
    and starts no container (Codex, PR #20)."""
    from app import workspace
    from app.sandbox import gate

    c = cfg(tmp_path)
    d = FakeDriver(script=lambda call: (0, []))

    async def poll():
        return "running"

    async def scenario():
        async with gate.held_async(c.projects_root, "pathfinder", exclusive=True, wait_s=1):
            run = asyncio.create_task(jobs.run_job_in_container(
                d, c, project_name="pathfinder", run_id="r1", cmd=["x"], env={},
                log=lambda s: None, poll=poll))
            await asyncio.sleep(0.3)
            assert not run.done(), "the run started in the middle of a seal"
            blob = workspace.sealed_path(c.projects_root, "pathfinder")
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(b"sealed")
        with pytest.raises(RuntimeError, match="sealed"):
            await run

    asyncio.run(scenario())
    assert d.calls == [] and d.run_specs == []
