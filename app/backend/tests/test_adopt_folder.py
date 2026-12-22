"""A working copy already in the projects folder can be made a project.

One put there by hand (copied in, cloned from a shell) had no way into the
app: every creation route refuses a name whose folder exists. The super admin
can now adopt it where it is, and gets what a clone would have recorded.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conftest import bare_remote

BOSS = "test@example.com"


def _git(d, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=d, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _folder(name: str, *, remote: bool = True) -> Path:
    """A repository with one commit, sitting in the projects folder with no
    project record, as one copied there would."""
    import app.main as main

    d = main.PROJECTS_ROOT / name
    d.mkdir()
    _git(d, "init", "-q", "-b", "main")
    (d / "design.md").write_text("# by hand\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "by hand")
    if remote:
        url = bare_remote()
        _git(d, "remote", "add", "origin", url)
        _git(d, "push", "-q", "-u", "origin", "main")
    return d


def _body(name: str, **extra) -> dict:
    return {"name": name, "push_policy": "manual", "git_name": "Ad Opter",
            "git_email": "ad@example.com", **extra}


@pytest.fixture
def boss(unlocked, monkeypatch):
    monkeypatch.setenv("BLPL_SUPER_ADMIN", BOSS)
    return unlocked


def test_the_signed_in_test_user_is_who_the_fixture_names(unlocked):
    # The fixture above names the super admin by this address.
    assert unlocked.get("/api/me").json()["email"] == BOSS


def test_a_folder_on_disk_is_listed_and_becomes_a_project_where_it_is(boss):
    import app.main as main

    d = _folder("byhand")
    head = _git(d, "rev-parse", "HEAD")
    assert boss.get("/api/projects").json() == []

    listed = boss.get("/api/projects/adoptable").json()
    assert listed["allowed"] is True
    (row,) = listed["folders"]
    assert row["name"] == "byhand" and row["branch"] == "main" and row["problem"] is None
    assert row["remote"].endswith(".git") or row["remote"]

    r = boss.post("/api/projects/adopt", json=_body("byhand", save_as_default=False))
    assert r.status_code == 200, r.text
    assert [p["id"] for p in boss.get("/api/projects").json()] == ["byhand"]
    # Where it is, as it was: not moved, not re-cloned, no commit added.
    assert _git(main.PROJECTS_ROOT / "byhand", "rev-parse", "HEAD") == head
    st = boss.get("/api/projects/byhand/git/status").json()
    assert st["push_policy"] == "manual" and st["has_remote"] is True
    assert boss.get("/api/projects/byhand/git/identity").json()["project"] == {
        "name": "Ad Opter", "email": "ad@example.com",
    }
    # And it works as a project: a save commits as the adopter.
    boss.put("/api/projects/byhand/files/design.md", json={"content": "# in the app\n"})
    assert _git(d, "log", "-1", "--format=%an <%ae>") == "Ad Opter <ad@example.com>"
    # Adopted, so no longer on the list.
    assert boss.get("/api/projects/adoptable").json()["folders"] == []


def test_a_folder_with_no_remote_is_adopted_when_automatic_pushing_was_chosen(boss):
    # It was a 400 ("has no remote, so pushing cannot be automatic"), which
    # stopped the adoption over a choice that could not apply yet.
    d = _folder("local", remote=False)
    r = boss.post("/api/projects/adopt", json=_body("local", push_policy="auto"))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["remote"] == "" and out["push_policy"] == "manual"
    assert "automatic pushing is not enabled until a remote is added" in out["warning"]
    st = boss.get("/api/projects/local/git/status").json()
    # Manual, not auto: an auto project with nowhere to push records a failed
    # push on every save.
    assert st["push_policy"] == "manual" and st["has_remote"] is False
    saved = boss.put("/api/projects/local/files/design.md", json={"content": "# kept\n"})
    assert saved.status_code == 200, saved.text
    assert _git(d, "log", "-1", "--format=%an") == "Ad Opter"
    # Chosen manual from the start, or with a remote, there is nothing to say.
    _folder("quiet", remote=False)
    assert boss.post("/api/projects/adopt", json=_body("quiet")).json()["warning"] == ""


def test_only_the_super_admin_is_offered_it_or_may_do_it(unlocked):
    import app.main as main

    _folder("byhand")
    assert unlocked.get("/api/projects/adoptable").json() == {"allowed": False, "folders": []}
    r = unlocked.post("/api/projects/adopt", json=_body("byhand"))
    assert r.status_code == 403
    assert unlocked.get("/api/projects").json() == []
    assert (main.PROJECTS_ROOT / "byhand").is_dir()


def test_a_folder_that_cannot_be_adopted_is_listed_with_the_reason(boss):
    import app.main as main

    (main.PROJECTS_ROOT / "plain").mkdir()
    detached = _folder("detached", remote=False)
    _git(detached, "checkout", "-q", "--detach")
    by_name = {f["name"]: f for f in boss.get("/api/projects/adoptable").json()["folders"]}
    assert "not a git repository" in by_name["plain"]["problem"]
    assert "not on a branch" in by_name["detached"]["problem"]
    for name, why in (("plain", "not a git repository"), ("detached", "not on a branch")):
        r = boss.post("/api/projects/adopt", json=_body(name))
        assert r.status_code == 400 and why in r.json()["detail"]
    assert boss.get("/api/projects").json() == []


def test_a_name_with_no_folder_or_one_reaching_outside_is_refused(boss, tmp_path):
    import app.main as main

    assert boss.post("/api/projects/adopt", json=_body("nothing")).status_code == 400
    assert boss.post("/api/projects/adopt", json=_body("../x")).status_code == 400
    # A link out of the projects folder is not a folder in it.
    outside = tmp_path / "outside"
    outside.mkdir()
    _git(outside, "init", "-q", "-b", "main")
    (main.PROJECTS_ROOT / "linked").symlink_to(outside)
    r = boss.post("/api/projects/adopt", json=_body("linked"))
    assert r.status_code == 400
    assert all(f["name"] != "linked" for f in boss.get("/api/projects/adoptable").json()["folders"])
    assert boss.get("/api/projects").json() == []


def test_a_folder_whose_history_is_a_link_to_somewhere_else_is_refused(boss, tmp_path):
    # Sealing archives a link without following it, so the history would be
    # left behind and the project could not be reopened once sealed.
    d = _folder("linkedgit", remote=False)
    elsewhere = tmp_path / "history.git"
    (d / ".git").rename(elsewhere)
    (d / ".git").symlink_to(elsewhere)
    assert _git(d, "rev-parse", "HEAD")  # git itself is content with it
    (row,) = boss.get("/api/projects/adoptable").json()["folders"]
    assert "its own .git directory" in row["problem"]
    r = boss.post("/api/projects/adopt", json=_body("linkedgit"))
    assert r.status_code == 400 and "its own .git directory" in r.json()["detail"]
    assert boss.get("/api/projects").json() == []


def test_an_existing_project_cannot_be_adopted_again(boss):
    _folder("byhand")
    assert boss.post("/api/projects/adopt", json=_body("byhand")).status_code == 200
    assert boss.post("/api/projects/adopt", json=_body("byhand")).status_code == 409


@pytest.mark.parametrize("override, why", [
    ({"push_policy": None}, "push"),
    ({"git_email": ""}, "email"),
])
def test_the_choices_clone_asks_for_are_asked_here_too(boss, override, why):
    _folder("byhand")
    r = boss.post("/api/projects/adopt", json=_body("byhand", **override))
    assert r.status_code == 400 and why in r.json()["detail"].lower()
    assert boss.get("/api/projects").json() == []


def test_automatic_pushing_is_checked_against_the_remote_first(boss):
    d = _folder("byhand")
    r = boss.post("/api/projects/adopt", json=_body("byhand", push_policy="auto"))
    assert r.status_code == 200, r.text
    assert boss.get("/api/projects/byhand/git/status").json()["push_policy"] == "auto"

    # A branch the remote has never seen cannot be pushed to automatically.
    other = _folder("other")
    _git(other, "checkout", "-q", "-b", "elsewhere")
    r = boss.post("/api/projects/adopt", json=_body("other", push_policy="auto"))
    assert r.status_code == 400 and "elsewhere" in r.json()["detail"]
    assert d.is_dir()
