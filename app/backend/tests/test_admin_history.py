"""The admin side's changes are a git history, and a few settings are live.

See app/adminrepo.py and app/adminconfig.py.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import enter_admin, sign_in  # noqa: E402

BOSS = "boss@example.com"


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """A data root of this test's own, so its history starts empty."""
    from app import adminconfig

    monkeypatch.setenv("BLPL_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(adminconfig, "_seen", (None, {}))
    return tmp_path / "admin-config"


@pytest.fixture()
def boss(client, repo, monkeypatch):
    monkeypatch.setenv("BLPL_SUPER_ADMIN", BOSS)
    sign_in(client, email=BOSS)
    return enter_admin(client)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout


def _setting(client, name: str) -> dict:
    rows = client.get("/api/admin/config").json()["settings"]
    return next(r for r in rows if r["name"] == name)


def test_a_setting_changed_here_takes_effect_and_is_a_commit_by_that_admin(boss, repo):
    import app.main as main

    before = main.upload_max_bytes()
    r = boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True

    assert main.upload_max_bytes() == 250 * 1024 * 1024 != before
    row = _setting(boss, "BLPL_UPLOAD_MAX_MB")
    assert (row["value"], row["source"], row["applies"]) == ("250", "admin", "now")

    assert json.loads((repo / "settings.json").read_text()) == {"BLPL_UPLOAD_MAX_MB": 250}
    assert _git(repo, "log", "-1", "--format=%an|%cn|%s").strip() == (
        f"{BOSS}|BLPL admin interface|BLPL_UPLOAD_MAX_MB: set to 250")
    # Nothing left uncommitted: the file and the history say the same thing.
    assert _git(repo, "status", "--porcelain").strip() == ""


def test_the_history_lists_the_change_and_shows_its_diff(boss, repo):
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 300})

    body = boss.get("/api/admin/history").json()
    newest, oldest = body["commits"]
    assert newest["summary"] == "BLPL_UPLOAD_MAX_MB: 250 to 300"
    assert newest["by"] == BOSS and newest["made_here"] is True
    assert newest["files"] == ["settings.json"]
    assert oldest["summary"] == "BLPL_UPLOAD_MAX_MB: set to 250"
    assert [f["name"] for f in body["files"]] == ["settings.json"]

    shown = boss.get(f"/api/admin/history/{newest['sha']}").json()
    assert '-  "BLPL_UPLOAD_MAX_MB": 250' in shown["diff"]
    assert '+  "BLPL_UPLOAD_MAX_MB": 300' in shown["diff"]


def test_saving_the_same_value_is_not_a_change(boss, repo):
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    r = boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    assert r.json() == {"ok": True, "changed": False, "commit": None}
    assert len(boss.get("/api/admin/history").json()["commits"]) == 1


def test_removing_it_goes_back_to_the_deployments_value(boss, repo, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "UPLOAD_MAX_BYTES", 7 * 1024 * 1024)
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    assert boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": None}).status_code == 200
    assert main.upload_max_bytes() == 7 * 1024 * 1024
    assert _setting(boss, "BLPL_UPLOAD_MAX_MB")["source"] != "admin"
    assert boss.get("/api/admin/history").json()["commits"][0]["summary"] == (
        "BLPL_UPLOAD_MAX_MB: back to the deployment's value (was 250)")


def test_out_of_range_and_start_time_settings_are_refused(boss, repo):
    assert boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 0}).status_code == 422
    assert boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 501}).status_code == 422
    r = boss.put("/api/admin/config/BLPL_CLAMD_PORT", json={"value": 3311})
    assert r.status_code == 409 and "restart" in r.json()["detail"]
    assert boss.put("/api/admin/config/BLPL_NOPE", json={"value": 1}).status_code == 404
    assert boss.get("/api/admin/history").json()["commits"] == []
    assert not (repo / "settings.json").exists()


def test_a_value_the_file_should_not_hold_is_ignored_not_obeyed(boss, repo):
    """The file can be edited by hand or pulled from a remote."""
    import app.main as main
    from app import adminconfig, adminrepo

    adminrepo.ensure()
    (repo / "settings.json").write_text(json.dumps({
        "BLPL_UPLOAD_MAX_MB": 999999,        # out of range
        "BLPL_CLAMD_PORT": 1,                # not live
        "BLPL_SERVER_KEY": 5,                # not a setting at all
        "BLPL_ADMIN_IDLE_MINUTES": 30,       # fine
    }))
    assert adminconfig.overrides() == {"BLPL_ADMIN_IDLE_MINUTES": 30}
    assert main.upload_max_bytes() == main.UPLOAD_MAX_BYTES

    (repo / "settings.json").write_text("not json")
    assert adminconfig.overrides() == {}


def test_each_live_setting_reaches_the_code_that_enforces_it(boss, repo):
    """A setting marked live that some reader ignored would be a field that
    accepts a value and does nothing."""
    import app.main as main
    from app import adminconfig, admingate, chat

    assert {s.name for s in adminconfig.SETTINGS if s.live} == {
        "BLPL_UPLOAD_MAX_MB", "BLPL_ATTACHMENT_BUDGET_BYTES", "BLPL_ADMIN_IDLE_MINUTES"}
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 3})
    boss.put("/api/admin/config/BLPL_ATTACHMENT_BUDGET_BYTES", json={"value": 2 * 1024 * 1024})
    boss.put("/api/admin/config/BLPL_ADMIN_IDLE_MINUTES", json={"value": 45})
    assert main.upload_max_bytes() == 3 * 1024 * 1024
    assert chat.attachment_budget() == 2 * 1024 * 1024
    assert admingate.idle_minutes() == 45
    assert boss.get("/api/admin/auth/state").json()["idle_minutes"] == 45


def test_the_privilege_needed_is_the_settings_category(client, repo, monkeypatch):
    import app.main as main
    from app.db import SessionFactory
    from app.models import User
    from sqlalchemy import select

    monkeypatch.setenv("BLPL_SUPER_ADMIN", BOSS)
    sign_in(client, email=BOSS)
    enter_admin(client)
    sign_in(client, clerk_id="user_ada", email="ada@example.com")
    with SessionFactory() as s:
        ada = s.scalar(select(User).where(User.email == "ada@example.com")).id

    def as_(clerk_id):
        email = BOSS if clerk_id == "user_test" else "ada@example.com"
        client.headers["Authorization"] = f"Bearer stub:{clerk_id}:{email}"

    as_("user_test")
    assert client.put(f"/api/admin/roles/{ada}", json={"privileges": ["network"]}).status_code == 200
    as_("user_ada")
    enter_admin(client, "user_ada")
    assert client.get("/api/admin/history").status_code == 200
    # storage is not hers; access is nobody's but the super admin's.
    assert client.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 9}).status_code == 403
    assert client.put("/api/admin/config/BLPL_ADMIN_IDLE_MINUTES", json={"value": 9}).status_code == 403

    as_("user_test")
    assert client.put(f"/api/admin/roles/{ada}", json={"privileges": ["storage"]}).status_code == 200
    as_("user_ada")
    enter_admin(client, "user_ada")
    assert client.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 9}).status_code == 200
    assert client.put("/api/admin/config/BLPL_ADMIN_IDLE_MINUTES", json={"value": 9}).status_code == 403
    assert main.upload_max_bytes() == 9 * 1024 * 1024
    assert _git(repo, "log", "-1", "--format=%an").strip() == "ada@example.com"


def test_role_and_network_changes_are_recorded_with_their_author(boss, repo):
    from app.db import SessionFactory
    from app.models import User
    from sqlalchemy import select

    sign_in(boss, clerk_id="user_ada", email="ada@example.com")
    boss.headers["Authorization"] = f"Bearer stub:user_test:{BOSS}"
    with SessionFactory() as s:
        ada = s.scalar(select(User).where(User.email == "ada@example.com")).id

    r = boss.put(f"/api/admin/roles/{ada}", json={"privileges": ["storage", "network"]})
    assert r.json()["recorded"] is True
    assert json.loads((repo / "admins.json").read_text()) == {
        "admins": [{"email": "ada@example.com", "privileges": ["network", "storage"]}]}

    r = boss.post("/api/admin/egress/hosts", json={"host": "api.vendor.example", "ssh": True},
                  headers={"Origin": "https://testserver"})
    assert r.status_code == 200 and r.json()["recorded"] is True
    assert json.loads((repo / "network.json").read_text()) == {
        "hosts": [{"host": "api.vendor.example", "ssh": True}]}

    assert boss.delete(f"/api/admin/roles/{ada}").json()["recorded"] is True
    assert json.loads((repo / "admins.json").read_text()) == {"admins": []}

    summaries = [c["summary"] for c in boss.get("/api/admin/history").json()["commits"]]
    assert summaries == [
        "ada@example.com: no longer an admin",
        "api.vendor.example: allowed for every run, git over ssh too",
        "ada@example.com: admin (network, storage)",
    ]
    assert {c["by"] for c in boss.get("/api/admin/history").json()["commits"]} == {BOSS}


def test_a_change_whose_record_fails_still_stands_and_says_so(boss, repo, monkeypatch):
    from app import adminrepo

    def broken(*a, **k):
        raise adminrepo.RepoError("disk full")

    monkeypatch.setattr(adminrepo, "update", broken)
    r = boss.post("/api/admin/egress/hosts", json={"host": "api.vendor.example", "ssh": False})
    assert r.status_code == 200 and r.json()["recorded"] is False
    assert "api.vendor.example" in [h["host"] for h in boss.get("/api/admin/egress").json()["hosts"]]
    # A setting has no other store, so there the change is refused outright.
    r = boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 9})
    assert r.status_code == 500 and "was not made" in r.json()["detail"]


def test_the_history_is_behind_the_door_and_takes_no_revision_but_a_commit(client, boss, repo):
    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 9})
    for bad in ("HEAD", "--all", "main", "zzzzzzz", "0000000"):
        assert boss.get(f"/api/admin/history/{bad}").status_code == 404
    import app.main as main

    main.entered = type(main.entered)()
    assert boss.get("/api/admin/history").status_code == 403


def test_a_save_whose_commit_fails_leaves_the_old_value_in_force(boss, repo, monkeypatch):
    """The file is what the server obeys. A failed save that left its new
    file behind would be in force while the response said it was not made
    (Codex, PR #150)."""
    import app.main as main
    from app import adminrepo

    boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 100})
    real = adminrepo._git

    def no_commits(*args, **kwargs):
        if args[0] == "commit":
            raise adminrepo.RepoError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(adminrepo, "_git", no_commits)
    r = boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250})
    assert r.status_code == 500
    assert main.upload_max_bytes() == 100 * 1024 * 1024
    assert json.loads((repo / "settings.json").read_text()) == {"BLPL_UPLOAD_MAX_MB": 100}

    # And the failed one is not left staged for the next save to commit.
    monkeypatch.setattr(adminrepo, "_git", real)
    assert _git(repo, "status", "--porcelain").strip() == ""
    boss.put("/api/admin/config/BLPL_ADMIN_IDLE_MINUTES", json={"value": 30})
    assert json.loads((repo / "settings.json").read_text()) == {
        "BLPL_UPLOAD_MAX_MB": 100, "BLPL_ADMIN_IDLE_MINUTES": 30}


def test_a_first_save_that_fails_leaves_no_file(boss, repo, monkeypatch):
    from app import adminrepo

    real = adminrepo._git
    monkeypatch.setattr(adminrepo, "_git", lambda *a, **k: (_ for _ in ()).throw(
        adminrepo.RepoError("disk full")) if a[0] == "commit" else real(*a, **k))
    assert boss.put("/api/admin/config/BLPL_UPLOAD_MAX_MB", json={"value": 250}).status_code == 500
    assert not (repo / "settings.json").exists()


def test_two_saves_that_overlap_both_survive(boss, repo):
    """Each save writes the whole file. Reading it before taking the lock let
    two overlapping saves start from the same contents, and the second drop
    the first's setting (Codex, PR #150). The read is now inside the lock:
    the second waits, and starts from what the first wrote."""
    import threading

    from app import adminconfig, adminrepo

    inside, release = threading.Event(), threading.Event()
    real = adminrepo._replace

    def slow(path, text):
        real(path, text)
        if not inside.is_set():
            inside.set()
            release.wait(5)

    adminrepo._replace = slow
    try:
        first = threading.Thread(target=adminconfig.change,
                                 args=("BLPL_UPLOAD_MAX_MB", 250), kwargs={"by": BOSS})
        first.start()
        assert inside.wait(5)
        second = threading.Thread(target=adminconfig.change,
                                  args=("BLPL_ADMIN_IDLE_MINUTES", 30), kwargs={"by": BOSS})
        second.start()
        second.join(0.5)
        assert second.is_alive(), "the second save did not wait for the first"
        release.set()
        first.join(5)
        second.join(5)
    finally:
        adminrepo._replace = real
        release.set()
    assert json.loads((repo / "settings.json").read_text()) == {
        "BLPL_UPLOAD_MAX_MB": 250, "BLPL_ADMIN_IDLE_MINUTES": 30}
    assert len(adminrepo.history()) == 2

