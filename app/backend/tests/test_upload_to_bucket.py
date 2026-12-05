"""An upload the uploader asked to keep in blob storage, not in git."""

from __future__ import annotations

import hashlib
import json

import pytest
from conftest import init_body

from test_uploads_api import BENIGN, PHONES_HOME, _git, _upload

STORE = {"R2_ENDPOINT": "https://acct.r2.example.com", "R2_BUCKET_NAME": "b",
         "R2_ACCESS_KEY_ID": "id", "R2_SECRET_KEY": "secret"}
STEP = b"ISO-10303-21;\n" + b"x" * 4096


@pytest.fixture(autouse=True)
def _no_scanner(monkeypatch):
    for k in ("BLPL_CLAMD_SOCKET", "BLPL_CLAMD_HOST", "BLPL_QUARANTINE_REQUIRE_SCAN"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def bucket(monkeypatch):
    """What reached the bucket, by hash. Stands in for blobstore.put_file."""
    from blpl.core import blobstore

    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    sent: dict[str, bytes] = {}

    def put_file(cfg, path):
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        new = sha not in sent
        sent[sha] = data
        return {"sha256": sha, "size": len(data), "uploaded": new}

    monkeypatch.setattr(blobstore, "put_file", put_file)
    return sent


def test_a_released_file_goes_to_the_bucket_and_git_keeps_only_its_pointer(unlocked, bucket):
    import app.main as main
    from app import blob_pointers as bp

    unlocked.post("/api/projects/init", json=init_body("mine"))
    r = _upload(unlocked, [
        ("enclosure.step", STEP, {"kind": "reference", "store": "bucket"}),
        ("guide.pdf", BENIGN, {"kind": "reference"}),
    ])
    assert r.status_code == 200, r.text
    by = {x["name"]: x for x in r.json()["results"]}
    assert by["enclosure.step"]["stored"] == "bucket"
    assert by["enclosure.step"]["manifest"] == "references/blobs.json"
    assert "stored" not in by["guide.pdf"]
    sha = hashlib.sha256(STEP).hexdigest()
    assert bucket == {sha: STEP}

    proj = main.PROJECTS_ROOT / "mine"
    entry = json.loads((proj / "references/blobs.json").read_text())["files"]["enclosure.step"]
    assert set(entry) == {"pointer", "size"} and entry["size"] == len(STEP)
    # The hash is in the database, and nowhere in the project.
    assert sha not in (proj / "references/blobs.json").read_text()
    assert bp.resolver("mine")("project", entry["pointer"]) == sha
    # The file is in the checkout for the uploader, and out of history.
    assert (proj / "references/enclosure.step").read_bytes() == STEP
    tracked = _git(proj, "ls-files").splitlines()
    assert "references/blobs.json" in tracked and "references/.gitignore" in tracked
    assert "references/guide.pdf" in tracked and "references/enclosure.step" not in tracked
    assert _git(proj, "status", "--porcelain").strip() == ""
    listed = unlocked.get("/api/projects/mine/blob-pointers").json()["pointers"]
    assert [(p["path"], p["source"]) for p in listed] == [("references/enclosure.step", "upload")]


def test_a_held_file_never_reaches_the_bucket(unlocked, bucket):
    unlocked.post("/api/projects/init", json=init_body("mine"))
    r = _upload(unlocked, [("evil.pdf", PHONES_HOME, {"kind": "reference", "store": "bucket"})])
    assert r.status_code == 200, r.text
    out = r.json()["results"][0]
    assert out["state"] == "held" and "stored" not in out
    assert bucket == {}
    assert unlocked.get("/api/projects/mine/blob-pointers").json() == {"pointers": []}


def test_a_second_file_joins_the_same_manifest_and_a_model_lands_under_libraries(unlocked, bucket):
    import app.main as main

    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("a.step", STEP, {"kind": "reference", "store": "bucket"})])
    r = _upload(unlocked, [
        ("b.step", STEP + b"b", {"kind": "reference", "store": "bucket"}),
        ("U1.step", STEP + b"m", {"kind": "3d_model", "store": "bucket"}),
    ])
    assert r.status_code == 200, r.text
    by = {x["name"]: x for x in r.json()["results"]}
    proj = main.PROJECTS_ROOT / "mine"
    assert set(json.loads((proj / "references/blobs.json").read_text())["files"]) == {"a.step", "b.step"}
    model = by["U1.step"]
    assert model["stored"] == "bucket" and model["manifest"] == "libraries/blobs.json"
    files = json.loads((proj / "libraries/blobs.json").read_text())["files"]
    assert list(files) == [model["path"].removeprefix("libraries/")]
    assert model["path"] not in _git(proj, "ls-files")


def test_asking_for_the_bucket_where_there_is_none_or_for_a_kind_it_does_not_take_is_refused(
        unlocked, monkeypatch):
    import app.main as main

    for k in STORE:
        monkeypatch.delenv(k, raising=False)
    unlocked.post("/api/projects/init", json=init_body("mine"))
    r = _upload(unlocked, [("a.step", STEP, {"kind": "reference", "store": "bucket"})])
    assert r.status_code == 400 and "not configured" in r.json()["detail"]
    # Refused whole: nothing went to git in its place.
    assert not (main.PROJECTS_ROOT / "mine/references/a.step").exists()
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    r = _upload(unlocked, [("x.kicad_sym", b"(kicad_symbol_lib)", {"kind": "symbol", "store": "bucket"})])
    assert r.status_code == 400 and "kept in git" in r.json()["detail"]


def test_a_bucket_that_does_not_take_the_file_leaves_it_in_git_and_says_so(unlocked, bucket, monkeypatch):
    import app.main as main
    from blpl.core import blobstore

    def refuse(cfg, path):
        raise blobstore.BlobError("blob storage could not be reached: timed out")

    monkeypatch.setattr(blobstore, "put_file", refuse)
    unlocked.post("/api/projects/init", json=init_body("mine"))
    r = _upload(unlocked, [("a.step", STEP, {"kind": "reference", "store": "bucket"})])
    assert r.status_code == 200, r.text
    out = r.json()["results"][0]
    assert out["state"] == "released" and "stored" not in out
    assert "kept in git" in out["store_note"] and "timed out" in out["store_note"]
    proj = main.PROJECTS_ROOT / "mine"
    assert "references/a.step" in _git(proj, "ls-files") and not (proj / "references/blobs.json").exists()


def test_a_file_git_already_tracks_leaves_the_index_when_it_goes_to_the_bucket(unlocked, bucket):
    """Uploaded last month into git, uploaded again today into blob storage:
    the ignore block alone does nothing for a file git already tracks."""
    import app.main as main

    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("a.step", STEP, {"kind": "reference"}),
                       ("keep.step", STEP + b"k", {"kind": "reference"})])
    proj = main.PROJECTS_ROOT / "mine"
    assert "references/a.step" in _git(proj, "ls-files").splitlines()

    r = _upload(unlocked, [("a.step", STEP, {"kind": "reference", "store": "bucket"})])
    assert r.status_code == 200, r.text
    out = r.json()["results"][0]
    assert out["stored"] == "bucket" and out["path"] == "references/a.step" and r.json()["committed"]
    tracked = _git(proj, "ls-files").splitlines()
    assert "references/a.step" not in tracked and "references/keep.step" in tracked
    assert (proj / "references/a.step").read_bytes() == STEP      # the working copy stays
    assert _git(proj, "status", "--porcelain").strip() == ""
    assert "references/a.step" in _git(proj, "show", "--stat", "--format=", "HEAD")
