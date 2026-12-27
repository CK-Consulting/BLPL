"""Git-backed projects: the sync spine for roaming between workstations.

Uses real git against local file:// remotes — no network, no mocks — because the
whole value of this module is that it drives git correctly, and a mock would just
assert that we call the functions we call. The traversal guard and the
clean/dirty/ahead/behind accounting are what carry risk, so those are the focus.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.projects import Projects, ProjectError  # noqa: E402
from app.gitidentity import GitIdentity  # noqa: E402

# Every commit is somebody's now; these are the tests'.
IDENT = GitIdentity("Test", "test@example.com")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True)


def _make_remote(tmp_path: Path) -> Path:
    """A bare repo with one commit on main, standing in for a real git remote."""
    work = tmp_path / "seed"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    (work / "design.md").write_text("# design\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "initial")

    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)
    return bare


@pytest.fixture
def projects(tmp_path: Path) -> Projects:
    p = Projects(tmp_path / "projects")
    return p


def test_project_dir_refuses_traversal(projects: Projects) -> None:
    with pytest.raises(ProjectError):
        projects.project_dir("../escape")


def test_clone_brings_down_the_remote(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    dest = projects.clone("dev04", f"file://{remote}", "main")
    assert (dest / "design.md").is_file()
    assert projects.exists("dev04")


def test_clone_refuses_to_clobber_an_existing_project(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    projects.clone("dev04", f"file://{remote}", "main")
    with pytest.raises(ProjectError, match="already exists"):
        projects.clone("dev04", f"file://{remote}", "main")


def test_a_fresh_clone_is_clean_and_synced(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    projects.clone("dev04", f"file://{remote}", "main")
    st = projects.status("dev04")
    assert st.branch == "main"
    assert not st.dirty
    assert st.ahead == 0 and st.behind == 0
    assert st.has_remote


def test_an_edit_shows_as_dirty_then_clean_after_commit(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")

    (d / "design.md").write_text("# design\nmore\n")
    assert projects.status("dev04").dirty is True

    out = projects.commit_all("dev04", "edit design", identity=IDENT)
    assert out is not None
    assert projects.status("dev04").dirty is False


def test_commit_on_a_clean_tree_is_a_noop(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")
    assert projects.commit_all("dev04", "nothing changed", identity=IDENT) is None


def test_a_local_commit_shows_as_ahead(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")
    (d / "design.md").write_text("# design\nlocal change\n")
    projects.commit_all("dev04", "local edit", identity=IDENT)
    st = projects.status("dev04")
    assert st.ahead == 1 and st.behind == 0


def test_commit_then_push_clears_ahead(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")
    (d / "design.md").write_text("# design\npushed change\n")
    projects.commit_all("dev04", "to push", identity=IDENT)
    projects.push("dev04")
    assert projects.status("dev04").ahead == 0


def test_init_local_creates_a_git_repo_with_no_remote(projects: Projects) -> None:
    d = projects.init_local("scratch", identity=IDENT)
    assert (d / ".git").is_dir()
    st = projects.status("scratch")
    assert st.has_remote is False
    assert st.ahead == 0 and st.behind == 0


def test_pull_brings_down_a_remote_commit(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    projects.clone("dev04", f"file://{remote}", "main")

    # A second clone commits and pushes, so the remote moves ahead of our copy.
    other = tmp_path / "other"
    subprocess.run(["git", "clone", f"file://{remote}", str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "o@o")
    _git(other, "config", "user.name", "o")
    (other / "new.md").write_text("added elsewhere\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-m", "from another workstation")
    _git(other, "push")

    projects.pull("dev04")
    assert (projects.project_dir("dev04") / "new.md").is_file()


# -- the commit log ---------------------------------------------------------


def _edit_and_commit(projects: Projects, d: Path, text: str, message: str) -> None:
    (d / "design.md").write_text(text)
    projects.commit_all(d.name, message, identity=IDENT)


def test_the_log_lists_commits_newest_first_and_says_which_origin_has(
    tmp_path: Path, projects: Projects
) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _edit_and_commit(projects, d, "# design\none\n", "first local edit")
    _edit_and_commit(projects, d, "# design\ntwo\n", "second local edit")

    log = projects.log("dev04")
    assert log["branch"] == "main" and log["more"] is False
    assert [c["subject"] for c in log["commits"]] == [
        "second local edit", "first local edit", "initial"]
    # What the strip counts as "not pushed", commit by commit.
    assert [c["pushed"] for c in log["commits"]] == [False, False, True]
    newest = log["commits"][0]
    assert newest["author"] == "Test"
    assert len(newest["sha"]) == 40 and newest["sha"].startswith(newest["short"])
    assert 7 <= len(newest["short"]) < 40
    # ISO 8601 with its offset, so the browser can say it in the reader's zone.
    assert newest["date"][4] == "-" and "T" in newest["date"]
    # A name and nothing else of the author's: no address in what members read.
    assert "test@example.com" not in str(log)

    projects.push("dev04")
    assert [c["pushed"] for c in projects.log("dev04")["commits"]] == [True, True, True]


def test_the_log_stops_at_its_limit_and_says_there_is_more(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _edit_and_commit(projects, d, "# design\none\n", "first local edit")
    _edit_and_commit(projects, d, "# design\ntwo\n", "second local edit")

    two = projects.log("dev04", limit=2)
    assert [c["subject"] for c in two["commits"]] == ["second local edit", "first local edit"]
    assert two["more"] is True
    assert projects.log("dev04", limit=3)["more"] is False
    # A limit nobody meant is brought into range, not passed to git.
    assert len(projects.log("dev04", limit=0)["commits"]) == 1
    assert len(projects.log("dev04", limit=10_000)["commits"]) == 3


def test_the_log_of_a_project_with_no_remote_says_nothing_about_pushed(projects: Projects) -> None:
    d = projects.init_local("scratch", identity=IDENT)
    _edit_and_commit(projects, d, "# scratch\n", "a local edit")
    log = projects.log("scratch")
    assert log["commits"] and all(c["pushed"] is None for c in log["commits"])


def test_the_log_of_a_repository_with_no_commit_is_empty(projects: Projects) -> None:
    d = projects.root / "unborn"
    d.mkdir(parents=True)
    _git(d, "init", "-b", "main")
    assert projects.log("unborn") == {"branch": "main", "commits": [], "more": False}


def test_a_subject_is_one_line_whatever_it_holds(tmp_path: Path, projects: Projects) -> None:
    """The fields are cut on bytes no subject can hold, not on a character a
    commit message is free to use."""
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _edit_and_commit(projects, d, "# design\none\n", "fix | the \"R1\" value; see <notes>\n\nand a body")
    (newest, _) = projects.log("dev04")["commits"]
    assert newest["subject"] == 'fix | the "R1" value; see <notes>'


def test_a_subject_holding_a_separator_byte_is_still_one_commit(tmp_path: Path, projects: Projects) -> None:
    """Git allows any byte but NUL in a message, the ASCII unit and record
    separators included. Cut on those, a commit whose subject held one came
    back as too few or too many fields and was dropped without a word: a
    repository with one such commit read as "No commits yet" (Codex, PR #217).
    """
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    before = len(projects.log("dev04")["commits"])
    odd = "one\x1ftwo\x1ethree"
    _edit_and_commit(projects, d, "# design\none\n", odd)
    _edit_and_commit(projects, d, "# design\ntwo\n", "after it")
    commits = projects.log("dev04")["commits"]
    assert [c["subject"] for c in commits[:2]] == ["after it", odd]
    assert len(commits) == before + 2
    # Whole records: every field of the odd one is its own.
    assert len(commits[1]["sha"]) == 40 and commits[1]["author"] and commits[1]["date"]


def test_a_remote_with_a_problem_is_not_evidence_of_what_was_pushed(
    tmp_path: Path, projects: Projects
) -> None:
    """Status measures nothing against an origin that pushes somewhere other
    than it fetches from, and the log does not either: "pushed" would be a
    statement about a repository the push never reaches."""
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _edit_and_commit(projects, d, "# design\none\n", "a local edit")
    _git(d, "config", "--add", "remote.origin.pushurl", f"file://{remote}")
    _git(d, "config", "--add", "remote.origin.pushurl", f"file://{tmp_path / 'elsewhere.git'}")
    assert projects.status("dev04").remote_problem
    assert [c["pushed"] for c in projects.log("dev04")["commits"]] == [None, None]


def test_a_branch_origin_has_never_seen_marks_only_what_origin_lacks(
    tmp_path: Path, projects: Projects
) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    _git(d, "checkout", "-q", "-b", "rework")
    _edit_and_commit(projects, d, "# design\nrework\n", "start the rework")
    log = projects.log("dev04")
    assert log["branch"] == "rework"
    assert [(c["subject"], c["pushed"]) for c in log["commits"]] == [
        ("start the rework", False), ("initial", True)]


def test_operations_on_a_non_git_dir_are_rejected(projects: Projects) -> None:
    projects.project_dir("plain")  # resolves, but never gets a .git
    (projects.root / "plain").mkdir()
    with pytest.raises(ProjectError, match="not a git project"):
        projects.status("plain")


def test_diff_shows_a_modified_file_with_line_counts(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    (d / "design.md").write_text("# design\nnew line one\nnew line two\n")
    res = projects.diff("dev04")
    assert res["clean"] is False
    f = next(f for f in res["files"] if f["path"] == "design.md")
    assert f["status"] == "modified"
    assert f["additions"] >= 2
    assert "new line one" in f["diff"]


def test_diff_shows_an_untracked_file_as_added(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    (d / ".pipeline").mkdir()
    (d / ".pipeline" / "hdm.yaml").write_text("project:\n  name: x\n")
    res = projects.diff("dev04")
    f = next(f for f in res["files"] if f["path"].endswith("hdm.yaml"))
    assert f["status"] == "untracked"
    assert f["additions"] >= 2


def test_diff_respects_gitignore(tmp_path: Path, projects: Projects) -> None:
    """A project that doesn't track .pipeline/ must not see it in the diff."""
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    (d / ".gitignore").write_text(".pipeline/\n")
    (d / ".pipeline").mkdir()
    (d / ".pipeline" / "hdm.yaml").write_text("generated\n")
    res = projects.diff("dev04")
    paths = [f["path"] for f in res["files"]]
    assert not any("hdm.yaml" in p for p in paths)
    assert ".gitignore" in paths  # the gitignore itself is a new tracked-able file


def test_diff_caps_a_huge_file(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    d = projects.clone("dev04", f"file://{remote}", "main")
    (d / "big.kicad_pcb").write_text("x\n" * 60000)  # well over the per-file cap
    res = projects.diff("dev04")
    f = next(f for f in res["files"] if f["path"] == "big.kicad_pcb")
    assert f["truncated"] is True
    assert f["diff"] is None
    assert f["additions"] >= 60000  # counts still reported


def test_diff_is_clean_on_a_fresh_clone(tmp_path: Path, projects: Projects) -> None:
    remote = _make_remote(tmp_path)
    projects.clone("dev04", f"file://{remote}", "main")
    assert projects.diff("dev04") == {"clean": True, "files": []}


def _hooked_clone(tmp_path: Path, projects: Projects, hook: str) -> tuple[Path, Path]:
    """A clone one commit ahead of a remote whose pre-receive hook is ``hook``,
    and the file the hook counts its runs in."""
    remote = _make_remote(tmp_path)
    runs = tmp_path / "hook-runs"
    script = remote / "hooks" / "pre-receive"
    script.write_text(f"#!/bin/sh\necho run >> '{runs}'\n{hook}\n")
    script.chmod(0o755)
    d = projects.clone("dev04", f"file://{remote}", "main")
    (d / "design.md").write_text("# design\npushed change\n")
    projects.commit_all("dev04", "to push", identity=IDENT)
    return d, runs


def test_a_push_the_server_fails_is_tried_once_more(tmp_path: Path, projects: Projects, monkeypatch) -> None:
    # What GitHub said to a push from the app on 2026-10-30; the same commit
    # went through on the next try.
    import app.projects as mod

    monkeypatch.setattr(mod, "PUSH_RETRY_PAUSE_S", 0)
    _, runs = _hooked_clone(tmp_path, projects, (
        f"if [ $(wc -l < '{tmp_path / 'hook-runs'}') -eq 1 ]; then "
        "echo 'Internal Server Error' >&2; exit 1; fi; exit 0"))
    projects.push("dev04")
    assert len(runs.read_text().splitlines()) == 2
    assert projects.status("dev04").ahead == 0


def test_a_server_that_fails_twice_is_named_as_the_fault(tmp_path: Path, projects: Projects, monkeypatch) -> None:
    import app.projects as mod

    monkeypatch.setattr(mod, "PUSH_RETRY_PAUSE_S", 0)
    _, runs = _hooked_clone(tmp_path, projects, "echo 'Internal Server Error' >&2; exit 1")
    with pytest.raises(ProjectError, match="server failed this push twice.*Internal Server Error"):
        projects.push("dev04")
    assert len(runs.read_text().splitlines()) == 2


def test_a_push_refused_on_its_merits_is_not_retried(tmp_path: Path, projects: Projects, monkeypatch) -> None:
    import app.projects as mod

    monkeypatch.setattr(mod, "PUSH_RETRY_PAUSE_S", 0)
    _, runs = _hooked_clone(tmp_path, projects, "echo 'protected branch: pushes are not allowed' >&2; exit 1")
    with pytest.raises(ProjectError, match="protected branch") as caught:
        projects.push("dev04")
    assert "twice" not in str(caught.value)
    assert len(runs.read_text().splitlines()) == 1
