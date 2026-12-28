"""The public demo (app/demo.py): who gets in, what they may do, what is left.

The demo is the one deployment of this app that strangers reach, so most of
these ask what a visitor cannot do.
"""

from __future__ import annotations

import asyncio
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
HERE = {"Origin": "http://testserver"}


@pytest.fixture
def seed(tmp_path):
    d = tmp_path / "seed"
    (d / ".pipeline").mkdir(parents=True)
    (d / "room-sensor.md").write_text("# Room sensor\n")
    (d / "project.yaml").write_text("board: {name: room-sensor}\n")
    (d / ".pipeline" / "report.json").write_text(f'{{"source": "{d}/room-sensor.md"}}')
    return d


@pytest.fixture
def demo_client(seed, tmp_path, monkeypatch, request):
    """The app as the demo runs it: BLPL_DEMO=1, and no Clerk at all."""
    monkeypatch.setenv("BLPL_DEMO", "1")
    monkeypatch.setenv("BLPL_DEMO_SEED", str(seed))
    monkeypatch.setenv("BLPL_DEMO_INSECURE_COOKIE", "1")
    client = request.getfixturevalue("client")
    monkeypatch.delenv("BLPL_CLERK_ISSUER")
    yield client
    # The module stays imported; the next test must not find it a demo.
    import app.main as main

    main._demo = None


def _start(client) -> dict:
    r = client.post("/api/demo/session", headers=HERE)
    assert r.status_code == 200, r.text
    return r.json()


def _another(client):
    from starlette.testclient import TestClient

    return TestClient(client.app)


# -- outside the demo --------------------------------------------------------


def test_an_ordinary_deployment_has_no_demo(client) -> None:
    assert client.get("/api/demo").status_code == 404
    assert client.post("/api/demo/session", headers=HERE).status_code == 404
    client.cookies.set("blpl_demo", "anything.at-all")
    assert client.get("/api/projects").status_code == 401


@pytest.mark.parametrize("value", ["", "0", "true", "yes"])
def test_only_one_spelling_turns_it_on(monkeypatch, value) -> None:
    """It opens the app to everyone, so it takes the documented value and not
    whatever looks like yes."""
    from app import demo

    monkeypatch.setenv("BLPL_DEMO", value)
    assert not demo.enabled()


# -- a visit -----------------------------------------------------------------


def test_a_visitor_gets_a_working_copy_without_signing_in(demo_client, tmp_path) -> None:
    assert demo_client.get("/api/projects").status_code == 401
    assert demo_client.get("/api/demo").json()["active"] is False

    started = _start(demo_client)
    name = started["project"]
    assert re.fullmatch(r"room-sensor-[0-9a-f]{8}", name)
    assert demo_client.get("/api/onboarding").json()["complete"] is True
    assert demo_client.get("/api/auth/lock-state").json()["unlocked"] is True
    assert "Room sensor" in demo_client.get(f"/api/projects/{name}/files/room-sensor.md").text

    saved = demo_client.put(f"/api/projects/{name}/files/room-sensor.md",
                            json={"content": "# Mine\n"}, headers=HERE)
    assert saved.status_code == 200 and saved.json()["committed"] is True
    # The copy's reports speak of the copy, and the seed is untouched.
    copy = tmp_path / "data" / "projects" / name
    assert str(copy) in (copy / ".pipeline" / "report.json").read_text()
    assert (tmp_path / "seed" / "room-sensor.md").read_text() == "# Room sensor\n"


def test_starting_twice_keeps_the_copy_and_reset_replaces_it(demo_client) -> None:
    first = _start(demo_client)
    assert _start(demo_client)["project"] == first["project"]
    fresh = demo_client.post("/api/demo/reset", headers=HERE).json()
    assert fresh["project"] != first["project"]
    assert demo_client.get(f"/api/projects/{first['project']}/tree").status_code == 404
    assert demo_client.get(f"/api/projects/{fresh['project']}/tree").status_code == 200


def test_the_visit_survives_a_restart(demo_client) -> None:
    """Keys are held in memory. A demo that ended every visit on a deploy would
    lose people's edits for a reason they cannot see."""
    name = _start(demo_client)["project"]
    import app.main as main

    main.unlocked._held.clear()
    r = demo_client.put(f"/api/projects/{name}/files/a.md", json={"content": "x"}, headers=HERE)
    assert r.status_code == 200
    assert demo_client.get("/api/auth/lock-state").json()["unlocked"] is True


def test_visitors_cannot_reach_each_other(demo_client) -> None:
    mine = _start(demo_client)["project"]
    other = _another(demo_client)
    theirs = _start(other)["project"]
    assert mine != theirs
    assert other.get(f"/api/projects/{mine}/files/room-sensor.md").status_code == 404
    assert other.put(f"/api/projects/{mine}/files/room-sensor.md",
                     json={"content": "x"}, headers=HERE).status_code == 404
    assert [p["id"] for p in other.get("/api/projects").json()] == [theirs]


@pytest.mark.parametrize("change", [
    lambda c: "0" * 32 + c[32:],            # another visitor's name, this one's mark
    lambda c: c[:-1] + ("0" if c[-1] != "0" else "1"),
    lambda c: c.split(".")[0],
    lambda c: c.split(".")[0] + ".",
    lambda c: "",
])
def test_a_cookie_that_was_not_issued_is_refused(demo_client, change) -> None:
    _start(demo_client)
    good = demo_client.cookies["blpl_demo"]
    stranger = _another(demo_client)
    assert stranger.get("/api/projects", headers={"Cookie": f"blpl_demo={good}"}).status_code == 200
    assert stranger.get("/api/projects",
                        headers={"Cookie": f"blpl_demo={change(good)}"}).status_code == 401


def test_the_cookie_is_closed_to_scripts_and_to_other_sites(demo_client, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main._demo, "secure_cookie", True)
    said = demo_client.post("/api/demo/session", headers=HERE).headers["set-cookie"].lower()
    assert "httponly" in said and "samesite=strict" in said and "secure" in said


def test_another_site_cannot_act_for_a_visitor(demo_client) -> None:
    name = _start(demo_client)["project"]
    for headers in ({}, {"Origin": "https://evil.example"}):
        assert demo_client.post("/api/demo/reset", headers=headers).status_code == 403
        assert demo_client.put(f"/api/projects/{name}/files/a.md", json={"content": "x"},
                               headers=headers).status_code == 403


# -- what is switched off ----------------------------------------------------


def _routes(app) -> list[tuple[str, str]]:
    return [(m, r.path) for r in app.routes for m in sorted(getattr(r, "methods", None) or [])]


def test_every_route_that_is_not_listed_is_refused(demo_client) -> None:
    """Asked of the running app, route by route, so one added later is covered."""
    from app import demo

    _start(demo_client)
    refused = 0
    for method, path in _routes(demo_client.app):
        if (method, path) in demo.ALLOWED:
            continue
        url = re.sub(r"\{[^}]*\}", "1", path)
        r = demo_client.request(method, url, headers=HERE)
        # A generic template can be shadowed by a listed route; that one is on.
        if r.status_code != 403:
            match = [p for m, p in demo.ALLOWED if m == method
                     and re.fullmatch(re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(p)), url)]
            assert match, f"{method} {path} answered {r.status_code}"
            continue
        refused += 1
    assert refused > 80


def test_every_listed_route_exists(demo_client) -> None:
    """A renamed route would otherwise be off without anybody having said so."""
    from app import demo

    assert demo.ALLOWED - set(_routes(demo_client.app)) == set()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/settings"), ("PUT", "/api/settings/llm"), ("GET", "/api/admin/config"),
    ("POST", "/api/projects/init"), ("POST", "/api/projects/clone"), ("POST", "/api/projects/import"),
    ("POST", "/api/projects/{p}/uploads"), ("PUT", "/api/projects/{p}/git/remote"),
    ("POST", "/api/projects/{p}/git/push"), ("POST", "/api/projects/{p}/members"),
    ("PUT", "/api/projects/{p}/references"), ("PUT", "/api/projects/{p}/routing"),
    ("POST", "/api/projects/{p}/kicad/open"), ("POST", "/api/projects/{p}/components"),
    ("POST", "/api/projects/{p}/stages/stage0-llm"),
    ("POST", "/api/projects/{p}/pipeline?option=full&option=stage0_llm"),
    ("POST", "/api/projects/{p}/release?lcsc=true"),
    ("GET", "/docs"), ("GET", "/openapi.json"), ("GET", "/api/no-such-thing"),
])
def test_these_in_particular_are_off(demo_client, method, path) -> None:
    from app import demo

    name = _start(demo_client)["project"]
    r = demo_client.request(method, path.replace("{p}", name), headers=HERE)
    assert r.status_code == 403 and r.json()["detail"] == demo.OFF


# -- limits ------------------------------------------------------------------


def test_one_address_cannot_take_every_place(demo_client, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main._demo, "starts_per_hour", 2)
    head = {**HERE, "X-Demo-Client": "203.0.113.9"}
    codes = [_another(demo_client).post("/api/demo/session", headers=head).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    elsewhere = {**HERE, "X-Demo-Client": "203.0.113.10"}
    assert _another(demo_client).post("/api/demo/session", headers=elsewhere).status_code == 200


def test_a_full_site_says_so_but_still_lets_a_visitor_reset(demo_client, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main._demo, "max_visitors", 1)
    _start(demo_client)
    r = _another(demo_client).post("/api/demo/session", headers=HERE)
    assert r.status_code == 503 and "full" in r.json()["detail"]
    assert demo_client.post("/api/demo/reset", headers=HERE).status_code == 200
    # The copies given up hold no place but they do hold disk, so there is a
    # limit to how many can wait for the reaper.
    assert demo_client.post("/api/demo/reset", headers=HERE).status_code == 503
    assert main._demo.reap() == 1
    assert demo_client.post("/api/demo/reset", headers=HERE).status_code == 200


def test_a_reset_takes_nobody_elses_place(demo_client, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main._demo, "max_visitors", 2)
    _start(demo_client)
    other = _another(demo_client)
    assert other.post("/api/demo/session", headers=HERE).status_code == 200
    assert demo_client.post("/api/demo/reset", headers=HERE).status_code == 200
    assert other.post("/api/demo/reset", headers=HERE).status_code == 200


def test_a_full_copy_takes_no_more_but_can_be_emptied(demo_client, monkeypatch) -> None:
    import app.main as main

    name = _start(demo_client)["project"]
    url = f"/api/projects/{name}/files/big.md"
    assert demo_client.put(url, json={"content": "x" * 5000}, headers=HERE).status_code == 200
    monkeypatch.setattr(main._demo, "max_bytes", 4000)
    assert demo_client.put(url, json={"content": "y"}, headers=HERE).status_code == 413
    assert demo_client.delete(url, headers=HERE).status_code == 200


def test_a_run_is_queued_without_the_servers_secrets(demo_client, monkeypatch) -> None:
    import app.main as main

    # A real key: visitors' cookies are signed with whichever one is in force.
    monkeypatch.setenv("BLPL_SERVER_KEY", main.serverkey.encode(main.serverkey.generate()))
    name = _start(demo_client)["project"]
    monkeypatch.setenv("BLPL_KICAD_HAPPY", "/somewhere")
    sent: dict = {}
    monkeypatch.setattr(main.runqueue, "enqueue",
                        lambda s, p, u, kind, cmd, env, key: sent.update(env) or (_ for _ in ()).throw(
                            main.runqueue.RunActive("stop here")))
    r = demo_client.post(f"/api/projects/{name}/stages/doctor", headers=HERE)
    assert r.status_code == 409
    assert sent["BLPL_KICAD_HAPPY"] == "/somewhere"
    assert "BLPL_SERVER_KEY" not in sent and "BLPL_DATABASE_URL" not in sent


def test_a_long_queue_turns_a_run_away(demo_client, monkeypatch) -> None:
    import app.main as main

    name = _start(demo_client)["project"]
    monkeypatch.setattr(main._demo, "max_queue", 0)
    r = demo_client.post(f"/api/projects/{name}/stages/doctor", headers=HERE)
    assert r.status_code == 503 and "busy" in r.json()["detail"]


# -- afterwards --------------------------------------------------------------


def _age(name: str) -> None:
    from sqlalchemy import select

    from app.db import SessionFactory
    from app.models import Project, User

    with SessionFactory() as s:
        owner = s.scalar(select(Project.owner_id).where(Project.name == name))
        s.get(User, owner).created_at = datetime.now(timezone.utc) - timedelta(days=1)
        s.commit()


def test_an_expired_visit_is_refused_then_removed(demo_client, tmp_path) -> None:
    import app.main as main
    from app.db import SessionFactory
    from app.models import Project, User

    old, kept = _start(demo_client)["project"], _start(_another(demo_client))["project"]
    _age(old)
    assert demo_client.get("/api/projects").status_code == 401  # before it is swept, too
    assert main._demo.reap() == 1
    root = tmp_path / "data" / "projects"
    assert not (root / old).exists() and (root / kept).is_dir()
    with SessionFactory() as s:
        assert [p.name for p in s.query(Project)] == [kept]
        assert s.query(User).count() == 1


def test_a_visit_with_a_run_going_is_stopped_before_it_is_removed(demo_client, tmp_path) -> None:
    import app.main as main
    from sqlalchemy import select

    from app import runqueue
    from app.db import SessionFactory
    from app.models import Project, Run

    name = _start(demo_client)["project"]
    with SessionFactory() as s:
        project = s.scalar(select(Project).where(Project.name == name))
        s.add(Run(id="run_x", project_id=project.id, user_id=project.owner_id, kind="stage7",
                  cmd=["true"], status=runqueue.RUNNING))
        s.commit()
    _age(name)
    assert main._demo.reap() == 0
    assert (tmp_path / "data" / "projects" / name).is_dir()
    with SessionFactory() as s:
        run = s.get(Run, "run_x")
        assert run.status == runqueue.CANCELLING
        run.status = "cancelled"
        s.commit()
    assert main._demo.reap() == 1


def test_the_reaper_leaves_real_accounts_alone(demo_client) -> None:
    import app.main as main
    from app.db import SessionFactory
    from app.models import User

    long_ago = datetime.now(timezone.utc) - timedelta(days=99)
    with SessionFactory() as s:
        s.add_all([User(clerk_user_id="user_real", email="a@b", created_at=long_ago),
                   User(clerk_user_id="demoX1", email="c@d", created_at=long_ago),
                   User(clerk_user_id=None, email="e@f", created_at=long_ago)])
        s.commit()
    assert main._demo.reap() == 0


def test_a_copy_left_by_a_crash_is_found_and_nothing_else_is(demo_client, tmp_path) -> None:
    import app.main as main

    root = tmp_path / "data" / "projects"
    kept = _start(demo_client)["project"]
    for name in ("room-sensor-0123abcd", "room-sensor-notes", "somebody-elses"):
        (root / name).mkdir()
    main._demo.sweep_orphans()
    assert {d.name for d in root.iterdir() if not d.name.startswith(".")} == {
        kept, "room-sensor-notes", "somebody-elses"}


# -- the worker --------------------------------------------------------------


def _follow(cmd: list[str], monkeypatch, tmp_path, env=None) -> tuple[int, str]:
    from types import SimpleNamespace

    from app import worker

    monkeypatch.setattr(worker, "_checkout", lambda job: None)
    monkeypatch.setattr(worker, "_HEARTBEAT_EVERY", 0.2)
    monkeypatch.setattr(worker.runqueue, "heartbeat", lambda s, i: "running")
    said: list[str] = []
    job = SimpleNamespace(run_id="run_t", cmd=cmd, env=env, project_name="p")
    code = asyncio.run(worker._follow(job, SimpleNamespace(write=said.append)))
    return code, "".join(said)


def test_a_stage_in_the_demo_sees_no_secret(client, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("BLPL_DEMO", "1")
    code, said = _follow(
        [sys.executable, "-c", "import os; print(sorted(os.environ))"], monkeypatch, tmp_path,
        env={"BLPL_SERVER_KEY": "x", "BLPL_DATABASE_URL": "y", "POSTGRES_PASSWORD": "z", "KEPT": "1"})
    assert code == 0 and "KEPT" in said
    assert not re.search("SERVER_KEY|DATABASE_URL|PASSWORD", said)


def test_a_stage_that_never_ends_is_stopped_with_what_it_started(client, monkeypatch, tmp_path) -> None:
    import os
    import time

    monkeypatch.setenv("BLPL_DEMO", "1")
    monkeypatch.setenv("BLPL_DEMO_RUN_SECONDS", "1")
    pid = tmp_path / "pid"
    code, said = _follow(
        ["bash", "-c", f"sleep 60 & echo $! > {pid}; wait"], monkeypatch, tmp_path, env=dict(os.environ))
    assert code != 0 and "over the demo's limit" in said
    child = int(pid.read_text())
    for _ in range(50):
        stat = Path(f"/proc/{child}/stat")
        if not stat.exists() or stat.read_text().split(")")[1].split()[0] == "Z":
            return
        time.sleep(0.1)
    pytest.fail("the stage's own child was left running")


def test_a_stage_cannot_fill_the_disk_with_one_file(client, monkeypatch, tmp_path) -> None:
    import os

    monkeypatch.setenv("BLPL_DEMO", "1")
    big = tmp_path / "big"
    code, _ = _follow(["dd", "if=/dev/zero", f"of={big}", "bs=1M", "count=80"],
                      monkeypatch, tmp_path, env=dict(os.environ))
    assert code != 0 and big.stat().st_size <= 64 * 1024 * 1024


def test_the_workers_own_environment_is_closed_to_its_children() -> None:
    """A child runs as the same user, so /proc would hand it the secrets that
    were just taken out of its environment."""
    import os
    import subprocess

    if os.geteuid() == 0:
        pytest.skip("root reads any process, which is one reason the demo runs as nobody special")
    script = ("import os, subprocess, sys; from app import demo; demo.harden_worker();"
              "sys.exit(subprocess.run(['cat', f'/proc/{os.getpid()}/environ'],"
              " capture_output=True).returncode == 0)")
    done = subprocess.run([sys.executable, "-c", script], cwd=REPO / "app" / "backend")
    assert done.returncode == 0


# -- the image ---------------------------------------------------------------


def test_the_demo_image_routes_with_the_same_router() -> None:
    """Two Dockerfiles, one pinned tool: the demo must not show a board the
    product would route differently."""
    def pins(path: str) -> dict[str, str]:
        text = (REPO / path).read_text()
        return dict(re.findall(r"^ARG (KRT_\w+)=(\S+)", text, re.M))

    ours, theirs = pins("app/demo/Dockerfile"), pins("app/backend/Dockerfile")
    assert ours and ours == {k: theirs.get(k) for k in ours}
