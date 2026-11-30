"""A project this process cannot write is found before the work, not after it.

Another user's files cannot be made here without being root, so these tests
stand in for one: a read-only file is not writable, and ``uid`` says whose
the caller is. Root can write anything, so there is nothing to test as root.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from blpl.core import cli, writable

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root can write everything")

SOMEONE_ELSE = os.geteuid() + 1


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    (proj / "project.yaml").write_text("project: {name: p}\n")
    (proj / ".pipeline" / "autoroute_report.json").write_text('{"ok": true}\n')
    yield proj
    for path in [proj, *proj.rglob("*")]:  # let pytest clear it away
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o755)


def _locked(path: Path) -> Path:
    path.chmod(0o444 if path.is_file() else 0o555)
    return path


def test_a_project_all_our_own_has_nothing_to_report(project):
    report = writable.ensure(project)
    assert report.ok and not report.taken_over and not report.blocked
    assert writable.describe(project, report) == []


def test_another_users_unwritable_file_is_taken_over_with_its_content_and_mode(project):
    """pet-collar: root's `git pull` left the report root-owned and the run
    failed writing it after routing. The directory was ours, which is all it
    takes to put a copy in its place."""
    target = _locked(project / ".pipeline" / "autoroute_report.json")
    before = target.stat().st_ino
    assert writable.find(project, uid=SOMEONE_ELSE) == [target]
    report = writable.ensure(project, uid=SOMEONE_ELSE)
    assert report.ok and report.taken_over == [target]
    assert target.read_text() == '{"ok": true}\n'
    # A new file (so, ours), the old permissions plus our own write bit.
    assert target.stat().st_ino != before and stat.S_IMODE(target.stat().st_mode) == 0o644
    target.write_text("{}")
    assert [p.name for p in target.parent.iterdir()] == ["autoroute_report.json"]  # no temp file left
    assert ".pipeline/autoroute_report.json" in "\n".join(writable.describe(project, report))


def test_a_taken_over_file_keeps_its_modification_time(project):
    """The pipeline tells a stale report from a current one by comparing its
    time with the board's. Copies stamped as they are made would reorder
    them: an old report taken over after a newer board reads as current."""
    report = project / ".pipeline" / "validation_report.json"
    board = project / ".pipeline" / "b.kicad_pcb"
    report.write_text("{}")
    board.write_text("(kicad_pcb)")
    os.utime(report, ns=(1_600_000_000_123_456_789, 1_600_000_000_123_456_789))
    os.utime(board, ns=(1_700_000_000_987_654_321, 1_700_000_000_987_654_321))
    _locked(report), _locked(board)
    done = writable.ensure(project, uid=SOMEONE_ELSE)
    assert sorted(done.taken_over) == [board, report]
    assert report.stat().st_mtime_ns == 1_600_000_000_123_456_789
    assert board.stat().st_mtime_ns == 1_700_000_000_987_654_321
    assert report.stat().st_mtime_ns < board.stat().st_mtime_ns


def test_what_is_mounted_read_only_is_neither_entered_nor_reported(project, monkeypatch):
    """The app's run containers bind the project's .git read-only over it,
    from the same disk, so its device is the project's. Root-owned there, it
    was reported as blocking a run that never writes it."""
    git = project / ".git"
    (git / "refs").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    _locked(git / "HEAD"), _locked(git / "refs"), _locked(git)
    (project / "pinned.kicad_sym").write_text("x")
    one_file = _locked(project / "pinned.kicad_sym")
    mine = _locked(project / ".pipeline" / "autoroute_report.json")
    assert set(writable.find(project, uid=SOMEONE_ELSE)) == {git, git / "HEAD", git / "refs", one_file, mine}
    mounted = {git, one_file}
    monkeypatch.setattr(writable, "_read_only", lambda p: p in mounted or any(m in p.parents for m in mounted))
    assert writable.find(project, uid=SOMEONE_ELSE) == [mine]
    report = writable.ensure(project, uid=SOMEONE_ELSE)
    assert report.ok and report.taken_over == [mine]


def test_a_file_we_made_read_only_ourselves_is_left_alone(project):
    target = _locked(project / "project.yaml")
    report = writable.ensure(project)
    assert report.ok and not report.taken_over and not os.access(target, os.W_OK)


def test_a_file_in_a_directory_we_cannot_write_is_reported_with_the_fix(project):
    target = _locked(project / ".pipeline" / "autoroute_report.json")
    _locked(project / ".pipeline")
    report = writable.ensure(project, uid=SOMEONE_ELSE)
    assert not report.ok and not report.taken_over
    assert dict(report.blocked) == {
        project / ".pipeline": "a directory can only be given back by its owner or root",
        target: "its directory is not writable either"}
    said = "\n".join(writable.describe(project, report))
    assert f"chown -R {os.geteuid()}:{os.getegid()} {project}" in said and ".pipeline/autoroute_report.json" in said


def test_git_objects_are_read_only_by_design_but_their_directories_must_take_new_ones(project):
    fan = project / ".git" / "objects" / "ab"
    fan.mkdir(parents=True)
    (fan / "cdef").write_bytes(b"x")
    _locked(fan / "cdef")
    assert writable.find(project, uid=SOMEONE_ELSE) == []
    _locked(fan)
    assert writable.find(project, uid=SOMEONE_ELSE) == [fan]
    # Elsewhere in .git a file counts: root's pull left HEAD its own.
    head = project / ".git" / "HEAD"
    head.write_text("ref: refs/heads/main\n")
    _locked(head)
    assert head in writable.find(project, uid=SOMEONE_ELSE)


def test_links_are_not_followed_out_of_the_project(project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "lib.kicad_sym").write_text("x")
    _locked(outside / "lib.kicad_sym")
    (project / "libs").symlink_to(outside)
    (project / "one.kicad_sym").symlink_to(outside / "lib.kicad_sym")
    assert writable.find(project, uid=SOMEONE_ELSE) == []


def test_a_run_stops_before_its_first_stage_when_the_project_cannot_be_written(project, monkeypatch, capsys):
    _locked(project / ".pipeline" / "autoroute_report.json")
    _locked(project / ".pipeline")
    monkeypatch.setattr(writable.os, "geteuid", lambda: SOMEONE_ELSE)
    ran = []
    monkeypatch.setattr(cli, "_cmd_stage0_det", lambda ns: ran.append("stage0") or 0)
    assert cli.main(["run", "--project-dir", str(project), "--from", "stage0", "--to", "stage0"]) == 2
    err = capsys.readouterr().err
    assert not ran and "nothing was run" in err and "chown -R" in err
    # The route is refused the same way, before the router is looked for.
    assert cli.main(["autoroute", "--project-dir", str(project)]) == 2


def test_a_run_takes_over_what_it_can_says_so_and_goes_on(project, monkeypatch, capsys):
    target = _locked(project / ".pipeline" / "autoroute_report.json")
    monkeypatch.setattr(writable.os, "geteuid", lambda: SOMEONE_ELSE)
    ran = []
    monkeypatch.setattr(cli, "_cmd_stage0_det", lambda ns: ran.append("stage0") or 0)
    assert cli.main(["run", "--project-dir", str(project), "--from", "stage0", "--to", "stage0"]) == 0
    assert ran == ["stage0"] and os.access(target, os.W_OK)
    assert "replaced with copies this run owns" in capsys.readouterr().err
