"""Before a run: files a blobs.json names and the disk lacks are fetched."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from blpl.core import blob_fetch as bf
from blpl.core import blob_manifest as m
from blpl.core import blobstore as b
from test_blobstore import CFG, FakeBucket, bucket  # noqa: F401 - the fixture

ENV = {"R2_ENDPOINT": CFG.endpoint, "R2_BUCKET_NAME": CFG.bucket,
       "R2_ACCESS_KEY_ID": CFG.access_key_id, "R2_SECRET_KEY": CFG.secret_key}


def _env(tmp_path: Path) -> dict[str, str]:
    return {**ENV, "BLPL_BLOB_CACHE": str(tmp_path / "cache")}


def _stored(folder: Path, rel: str, data: bytes) -> None:
    """A file recorded in the folder's manifest and in the bucket, then
    removed from disk: what a fresh clone of the folder looks like."""
    f = folder / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    m.add(CFG, folder, rel)
    f.unlink()


@pytest.fixture(autouse=True)
def _forget():
    bf.remember(None)
    yield
    bf.remember(None)


def test_what_is_missing_is_fetched_in_the_project_and_the_shared_library(
        tmp_path: Path, bucket: FakeBucket) -> None:
    proj, mods = tmp_path / "proj", tmp_path / "modules"
    _stored(proj / "libraries", "3dmodels/BM20BC.step", b"solid")
    _stored(mods, "vendor/WIO.step", b"other solid")
    (proj / "libraries" / "kept.step").write_bytes(b"here")
    m.add(CFG, proj / "libraries", "kept.step")
    gets_before = sum(1 for c in bucket.calls if c[0] == "GET")

    report = bf.fetch_missing(proj, modules_root=mods, env=_env(tmp_path))

    assert report == {"configured": True, "failed": [], "not_fetched": [],
                      "fetched": ["libraries/3dmodels/BM20BC.step", "shared library: vendor/WIO.step"]}
    assert (proj / "libraries/3dmodels/BM20BC.step").read_bytes() == b"solid"
    assert (mods / "vendor/WIO.step").read_bytes() == b"other solid"
    # Only the two that were absent were asked for: a file that is there is
    # not fetched, and not hashed either.
    assert sum(1 for c in bucket.calls if c[0] == "GET") - gets_before == 2
    assert bf.lines(report) == ["blobs: fetched libraries/3dmodels/BM20BC.step",
                                "blobs: fetched shared library: vendor/WIO.step"]


def test_a_file_that_is_there_is_left_alone_whatever_its_bytes(tmp_path: Path, bucket) -> None:
    proj = tmp_path / "proj"
    _stored(proj / "libraries", "a.step", b"recorded")
    (proj / "libraries" / "a.step").write_bytes(b"someone's edit")

    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert not bf.has_news(report)
    assert (proj / "libraries" / "a.step").read_bytes() == b"someone's edit"


def test_with_no_store_the_missing_files_are_named_and_stay_missing(tmp_path: Path, bucket) -> None:
    proj = tmp_path / "proj"
    _stored(proj / "libraries", "3d/a.step", b"a")
    (proj / "libraries" / "3d").rmdir()

    report = bf.fetch_missing(proj, env={"BLPL_BLOB_CACHE": str(tmp_path / "cache")})

    assert report["configured"] is False
    assert report["not_fetched"] == ["libraries/3d/a.step"] and not report["fetched"]
    assert not (proj / "libraries" / "3d").exists()     # no folder made for a file that did not come
    (line,) = bf.lines(report)
    assert "not configured" in line and "libraries/3d/a.step" in line
    assert bf.reason_for("${KIPRJMOD}/../libraries/3d/a.step").endswith("blob storage is not configured")


def test_a_project_with_no_manifest_is_told_nothing(tmp_path: Path) -> None:
    (tmp_path / "libraries").mkdir()
    report = bf.fetch_missing(tmp_path, env={})
    assert bf.lines(report) == [] and not bf.has_news(report)


def test_one_file_that_fails_does_not_stop_the_others(tmp_path: Path, bucket: FakeBucket) -> None:
    proj = tmp_path / "proj"
    _stored(proj / "libraries", "gone.step", b"deleted from the bucket")
    _stored(proj / "libraries", "ok.step", b"fine")
    sha = m.load(proj / "libraries")["gone.step"]["sha256"]
    del bucket.objects[f"/lib/{b.key_for(sha)}"]

    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert report["fetched"] == ["libraries/ok.step"]
    assert [f["path"] for f in report["failed"]] == ["libraries/gone.step"]
    assert not (proj / "libraries" / "gone.step").exists()
    assert any(line.startswith("blobs: could not fetch libraries/gone.step: ") for line in bf.lines(report))
    assert bf.reason_for("gone.step").startswith("in blobs.json but not fetched: ")
    assert bf.reason_for("ok.step") == "" and bf.reason_for("never-listed.step") == ""


def test_bytes_that_do_not_match_their_hash_are_not_put_in_place(tmp_path: Path, bucket: FakeBucket) -> None:
    proj = tmp_path / "proj"
    _stored(proj / "libraries", "a.step", b"the real model")
    bucket.corrupt = True

    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert not report["fetched"] and "different bytes" in report["failed"][0]["error"]
    assert not (proj / "libraries" / "a.step").exists()
    assert not list((proj / "libraries").glob(".*part"))


@pytest.mark.skipif(not bf._SAFE, reason="needs folder-relative opens")
def test_a_manifest_that_is_a_link_to_another_projects_is_not_read(tmp_path: Path, bucket) -> None:
    victim, mine = tmp_path / "victim", tmp_path / "mine"
    _stored(victim / "libraries", "secret.step", b"theirs")
    (mine / "libraries").mkdir(parents=True)
    os.symlink(victim / "libraries" / m.NAME, mine / "libraries" / m.NAME)

    report = bf.fetch_missing(mine, env=_env(tmp_path))

    # A linked manifest is not even a manifest to the walk; and read directly,
    # it is refused.
    assert not report["fetched"] and not (mine / "libraries" / "secret.step").exists()
    fd = os.open(mine / "libraries", os.O_RDONLY)
    try:
        with pytest.raises(bf._Refused):
            bf._read_manifest(fd)
    finally:
        os.close(fd)


@pytest.mark.skipif(not bf._SAFE, reason="needs folder-relative opens")
def test_a_folder_that_is_a_link_is_not_written_through(tmp_path: Path, bucket) -> None:
    proj, outside = tmp_path / "proj", tmp_path / "outside"
    outside.mkdir()
    _stored(proj / "libraries", "3d/a.step", b"a")
    (proj / "libraries" / "3d").rmdir()
    os.symlink(outside, proj / "libraries" / "3d")

    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert not report["fetched"] and report["failed"][0]["path"] == "libraries/3d/a.step"
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(not bf._SAFE, reason="needs folder-relative opens")
def test_a_link_where_the_file_goes_is_left_alone(tmp_path: Path, bucket) -> None:
    proj, target = tmp_path / "proj", tmp_path / "target.txt"
    target.write_text("not yours")
    _stored(proj / "libraries", "a.step", b"a")
    os.symlink(target, proj / "libraries" / "a.step")

    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert "left alone" in report["failed"][0]["error"]
    assert target.read_text() == "not yours" and (proj / "libraries" / "a.step").is_symlink()


def test_manifests_are_found_near_the_top_and_not_in_other_tools_folders(tmp_path: Path) -> None:
    for d in ("", "libraries", "docs/datasheets", ".pipeline", ".git/x", "retrieved", "a/b/c/d"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
        (tmp_path / d / m.NAME).write_text('{"schema_version": 1, "files": {}}')
    assert bf.manifest_dirs(tmp_path) == ["", "docs/datasheets", "libraries"]


def test_a_report_handed_over_by_the_caller_is_used_and_nothing_is_fetched(tmp_path: Path, bucket) -> None:
    report = {"configured": True, "fetched": [f"libraries/{i}.step" for i in range(60)],
              "failed": [{"path": "libraries/x.step", "error": "404"}], "not_fetched": []}
    raw = bf.to_env(report)
    assert len(json.loads(raw)["fetched"]) == 40 and json.loads(raw)["more_fetched"] == 20

    back = bf.from_env({bf.REPORT_ENV: raw})
    assert back["failed"] == report["failed"] and bf.last() is back
    assert bf.reason_for("x.step") == "in blobs.json but not fetched: 404"
    assert bf.lines(back)[-1] == "blobs: and 20 more file(s) not listed here"
    assert bf.from_env({bf.REPORT_ENV: "not json"}) is None and bf.from_env({}) is None


BOM = ("# T\n\n## BOM\n\n| Ref | MPN | Manufacturer | Package | Qty |\n|---|---|---|---|---|\n"
       "| R1 | RC0402FR-0710KL | Yageo | 0402 | 1 |\n")


def test_a_cli_command_fetches_first_and_records_it_in_the_run_manifest(
        tmp_path: Path, bucket, monkeypatch, capsys) -> None:
    from blpl.core import cli, run_manifest

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "board.md").write_text(BOM)
    _stored(proj / "libraries", "3dmodels/a.step", b"solid")
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    monkeypatch.delenv(bf.REPORT_ENV, raising=False)
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "7")

    cli.main(["stage0-det", "--project-dir", str(proj)])

    assert (proj / "libraries/3dmodels/a.step").read_bytes() == b"solid"
    assert "blobs: fetched libraries/3dmodels/a.step" in capsys.readouterr().out
    saved = json.loads((proj / ".pipeline" / "runs" / "7.json").read_text())
    assert saved["blobs"]["fetched"] == ["libraries/3dmodels/a.step"]

    # Nothing missing the second time: nothing said, nothing recorded.
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "8")
    (proj / "board.md").write_text(BOM + "| R2 | RC0402FR-0710KL | Yageo | 0402 | 1 |\n")
    cli.main(["stage0-det", "--project-dir", str(proj)])
    assert "blobs:" not in capsys.readouterr().out
    assert "blobs" not in json.loads((proj / ".pipeline" / "runs" / "8.json").read_text())


def test_inside_the_apps_sandbox_the_command_takes_the_workers_word(
        tmp_path: Path, bucket, monkeypatch, capsys) -> None:
    from blpl.core import cli, run_manifest

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "board.md").write_text(BOM)
    _stored(proj / "libraries", "a.step", b"solid")
    for k in ENV:
        monkeypatch.delenv(k, raising=False)        # the run has no credentials
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "9")
    monkeypatch.setenv(bf.REPORT_ENV, bf.to_env(
        {"configured": True, "fetched": [], "not_fetched": [],
         "failed": [{"path": "libraries/a.step", "error": "the store did not answer"}]}))

    cli.main(["stage0-det", "--project-dir", str(proj)])

    out = capsys.readouterr().out
    assert "blobs:" not in out          # the worker already wrote its lines; no "not configured"
    saved = json.loads((proj / ".pipeline" / "runs" / "9.json").read_text())
    assert saved["blobs"]["failed"][0]["path"] == "libraries/a.step"


def test_blobs_status_is_not_changed_by_a_fetch_behind_it(tmp_path: Path, bucket, monkeypatch, capsys) -> None:
    from blpl.core import cli

    root = tmp_path / "lib"
    _stored(root, "m.step", b"model")
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    assert cli.main(["blobs", "status", "--dir", str(root)]) == 0
    assert "missing  m.step" in capsys.readouterr().out and not (root / "m.step").exists()


def test_stage_8_says_a_model_was_not_fetched_rather_than_never_uploaded() -> None:
    from blpl.core import stage8_review

    bf.remember({"configured": True, "fetched": [], "not_fetched": [],
                 "failed": [{"path": "libraries/3dmodels/U1.step", "error": "the store did not answer"}]})
    part = {"ref": "U1", "footprint": "x:y", "state": "missing_file",
            "model": "${KIPRJMOD}/../libraries/3dmodels/U1.step"}
    row = stage8_review._without_a_body(part)
    assert row["why"] == "in blobs.json but not fetched: the store did not answer"
    assert "why" not in stage8_review._without_a_body({**part, "model": "${KIPRJMOD}/other.step"})
    assert "why" not in stage8_review._without_a_body({**part, "state": "no_model", "model": None})
    text = "\n".join(stage8_review._models_markdown(
        {"summary": {"parts": 1, "ok": 0, "none_needed": 0}, "step": "board_3d.step",
         "without_a_body": [row]}))
    assert "which is not there (in blobs.json but not fetched: the store did not answer)" in text


def test_a_file_put_there_while_the_bytes_were_coming_is_not_replaced(
        tmp_path: Path, bucket, monkeypatch) -> None:
    """Codex, PR #136: the look for the file is before the download, and a
    rename into place afterwards would replace what someone saved meanwhile."""
    proj = tmp_path / "proj"
    _stored(proj / "libraries", "U1.step", b"from the bucket")
    real = b.cached

    def slow(cfg, sha256, cache_dir):
        src = real(cfg, sha256, cache_dir)
        (proj / "libraries" / "U1.step").write_bytes(b"mine, saved just now")
        return src

    monkeypatch.setattr(b, "cached", slow)
    report = bf.fetch_missing(proj, env=_env(tmp_path))

    assert (proj / "libraries" / "U1.step").read_bytes() == b"mine, saved just now"
    assert report["fetched"] == [] and report["failed"] == []
    assert [f.name for f in (proj / "libraries").iterdir() if f.name.endswith(".part")] == []


def test_without_the_setting_the_shared_library_is_the_one_the_stages_load(
        tmp_path: Path, bucket, monkeypatch, capsys) -> None:
    """Codex, PR #136: with BLPL_MODULES_ROOT unset the stages read
    ~/.blpl/modules, and the fetch looked nowhere."""
    from blpl.core import cli

    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "board.md").write_text(BOM)
    _stored(home / ".blpl" / "modules", "vendor/WIO.step", b"shared")
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("BLPL_MODULES_ROOT", raising=False)
    monkeypatch.delenv(bf.REPORT_ENV, raising=False)

    cli.main(["stage0-det", "--project-dir", str(proj)])

    assert (home / ".blpl/modules/vendor/WIO.step").read_bytes() == b"shared"
    assert "blobs: fetched shared library: vendor/WIO.step" in capsys.readouterr().out


def test_a_fetch_told_to_stop_writes_nothing_more(tmp_path: Path, bucket) -> None:
    """The app cancels a run while its files are being fetched, and waits for
    this to return before it lets anything else into the checkout."""
    proj, mods = tmp_path / "proj", tmp_path / "modules"
    for name in ("a.step", "b.step", "c.step"):
        _stored(proj / "libraries", name, name.encode())
    _stored(mods, "vendor/w.step", b"shared")
    asked = []

    def stop() -> bool:
        asked.append(1)
        return (proj / "libraries/a.step").exists()

    report = bf.fetch_missing(proj, modules_root=mods, env=_env(tmp_path), stop=stop)
    assert report["fetched"] == ["libraries/a.step"] and report["stopped"] is True
    assert report["failed"] == []
    assert not (proj / "libraries/b.step").exists() and not (mods / "vendor/w.step").exists()
    # Not stopped: every file, and no word about stopping.
    assert "stopped" not in bf.fetch_missing(proj, modules_root=mods, env=_env(tmp_path),
                                             stop=lambda: False)
    assert (mods / "vendor/w.step").read_bytes() == b"shared"


# --- pointers --------------------------------------------------------------------

P1, P2 = "bp_AAAAAAAAAAAAAAAAAAAAAA", "bp_BBBBBBBBBBBBBBBBBBBBBB"


def _pointed(folder: Path, rel: str, data: bytes, pointer: str) -> str:
    """As _stored, with the entry then naming the file by pointer. Returns the
    hash the pointer stands for."""
    _stored(folder, rel, data)
    files = m.load(folder)
    sha = files[rel].pop("sha256")
    files[rel]["pointer"] = pointer
    m.save(folder, files)
    return sha


def test_a_pointer_is_resolved_by_whoever_issued_it_and_the_file_fetched(tmp_path: Path, bucket) -> None:
    proj, mods = tmp_path / "proj", tmp_path / "modules"
    asked = []
    known = {("project", P1): _pointed(proj / "libraries", "a.step", b"solid", P1),
             ("library", P2): _pointed(mods, "vendor/w.step", b"other", P2)}

    def resolve(scope, pointer):
        asked.append((scope, pointer))
        return known.get((scope, pointer))

    report = bf.fetch_missing(proj, modules_root=mods, env=_env(tmp_path),
                              resolve=resolve, pointers_only=True)
    assert report["fetched"] == ["libraries/a.step", "shared library: vendor/w.step"]
    assert report["failed"] == []
    assert (proj / "libraries/a.step").read_bytes() == b"solid"
    assert asked == [("project", P1), ("library", P2)]
    assert P1 in (proj / "libraries" / m.NAME).read_text()
    assert known[("project", P1)] not in (proj / "libraries" / m.NAME).read_text()


def test_a_pointer_issued_to_another_project_fetches_nothing(tmp_path: Path, bucket) -> None:
    """The point of pointers: a name copied from another project's manifest
    is not a way to its file."""
    proj = tmp_path / "proj"
    _pointed(proj, "theirs.step", b"someone else's", P1)
    report = bf.fetch_missing(proj, env=_env(tmp_path), resolve=lambda scope, p: None,
                              pointers_only=True)
    assert report["fetched"] == []
    assert report["failed"] == [{"path": "theirs.step",
                                 "error": f"pointer {P1} was not issued for this project"}]
    assert not (proj / "theirs.step").exists()


def test_where_only_pointers_are_taken_a_hash_fetches_nothing(tmp_path: Path, bucket) -> None:
    proj = tmp_path / "proj"
    _stored(proj, "a.step", b"solid")
    gets = sum(1 for c in bucket.calls if c[0] == "GET")
    report = bf.fetch_missing(proj, env=_env(tmp_path), resolve=lambda s, p: None, pointers_only=True)
    assert report["fetched"] == [] and "named by its hash" in report["failed"][0]["error"]
    assert sum(1 for c in bucket.calls if c[0] == "GET") == gets
    # Outside a server the same manifest fetches as it always did.
    assert bf.fetch_missing(proj, env=_env(tmp_path))["fetched"] == ["a.step"]


def test_a_pointer_with_nobody_to_resolve_it_says_so(tmp_path: Path, bucket) -> None:
    proj = tmp_path / "proj"
    _pointed(proj, "a.step", b"solid", P1)
    report = bf.fetch_missing(proj, env=_env(tmp_path))
    assert "only the server that issued it" in report["failed"][0]["error"]


def test_a_resolver_that_answers_with_something_that_is_no_hash_is_refused(tmp_path: Path, bucket) -> None:
    proj = tmp_path / "proj"
    _pointed(proj, "a.step", b"solid", P1)
    report = bf.fetch_missing(proj, env=_env(tmp_path), resolve=lambda s, p: "../../etc/passwd")
    assert report["fetched"] == [] and len(report["failed"]) == 1


def test_an_entry_names_its_file_one_way(tmp_path: Path) -> None:
    for entry in ({"sha256": "a" * 64, "pointer": P1}, {"size": 3}, {"pointer": "bp_short"},
                  {"pointer": "../x"}, {"pointer": 7}):
        with pytest.raises((ValueError, TypeError)):
            m.check_entry(entry)
    assert m.check_entry({"pointer": P1}) == "pointer"
    assert m.check_entry({"sha256": "a" * 64}) == "sha256"


def test_status_and_pull_say_what_they_cannot_do_with_a_pointer(tmp_path: Path, bucket, capsys, monkeypatch) -> None:
    from blpl.core import cli

    folder = tmp_path / "libraries"
    _pointed(folder, "a.step", b"solid", P1)
    assert [(r["path"], r["state"]) for r in m.status(folder)] == [("a.step", "pointer_missing")]
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    assert cli.main(["blobs", "pull", "--dir", str(folder)]) == 0
    err = capsys.readouterr()
    assert "named by a pointer" in err.err and "1 behind a pointer" in err.out
    assert not (folder / "a.step").exists()
    (folder / "a.step").write_bytes(b"anything")
    assert m.status(folder)[0]["state"] == "pointer"
    assert cli.main(["blobs", "status", "--dir", str(folder)]) == 0
    assert P1 in capsys.readouterr().out
