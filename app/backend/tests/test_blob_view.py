"""A file blob storage holds, shown in a checkout that does not have it."""

from __future__ import annotations

import hashlib
import json

import pytest
from conftest import init_body

from test_upload_to_bucket import STEP, STORE, _no_scanner, bucket  # noqa: F401
from test_uploads_api import BENIGN, _upload


@pytest.fixture
def store(bucket, monkeypatch, tmp_path):
    """The bucket of test_upload_to_bucket, readable: blobstore.fetch writes
    what was put, and counts the requests."""
    from blpl.core import blobstore

    monkeypatch.setenv("BLPL_BLOB_CACHE", str(tmp_path / "cache"))
    asked: list[str] = []

    def fetch(cfg, sha256, dest):
        asked.append(sha256)
        if sha256 not in bucket:
            raise blobstore.BlobError(f"blob storage has no {sha256[:12]}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bucket[sha256])
        return dest

    monkeypatch.setattr(blobstore, "fetch", fetch)
    return asked


def _another_checkout(name="mine"):
    """The project as a member who did not upload has it: the manifests, and
    none of the files they name."""
    import app.main as main

    proj = main.PROJECTS_ROOT / name
    for manifest in proj.rglob("blobs.json"):
        for rel in json.loads(manifest.read_text())["files"]:
            (manifest.parent / rel).unlink()
    return proj


def _node(client, path, project="mine"):
    nodes = client.get(f"/api/projects/{project}/tree").json()["nodes"]
    return next((n for n in nodes if n["path"] == path), None)


def test_the_tree_lists_a_file_the_bucket_holds_and_opening_it_reads_the_bucket(unlocked, store):
    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("enclosure.step", STEP, {"kind": "reference", "store": "bucket"}),
                       ("guide.pdf", BENIGN, {"kind": "reference"})])
    here = _node(unlocked, "references/enclosure.step")
    assert here["stored"] == "bucket" and "absent" not in here
    assert "stored" not in _node(unlocked, "references/guide.pdf")

    proj = _another_checkout()
    node = _node(unlocked, "references/enclosure.step")
    assert node == {"path": "references/enclosure.step", "name": "enclosure.step", "dir": False,
                    "role": node["role"], "bytes": len(STEP), "stored": "bucket", "absent": True}
    r = unlocked.get("/api/projects/mine/blob", params={"path": "references/enclosure.step"})
    assert r.status_code == 200 and r.content == STEP
    assert "enclosure.step" in r.headers["content-disposition"]
    # Served from the cache: the checkout is not written to, and a second
    # open asks the bucket nothing.
    assert not (proj / "references/enclosure.step").exists()
    unlocked.get("/api/projects/mine/blob", params={"path": "references/enclosure.step"})
    assert store == [hashlib.sha256(STEP).hexdigest()]


def test_a_pdf_from_the_bucket_is_judged_as_the_same_bytes_in_the_checkout_are(unlocked, store):
    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("ds.pdf", BENIGN, {"kind": "datasheet", "mpn": "TPS62840", "store": "bucket"})])
    where = {"path": "datasheets/TPS62840.pdf"}
    here = unlocked.get("/api/projects/mine/blob/verdict", params=where).json()
    assert here["pdf"] and here["sha256"] == hashlib.sha256(BENIGN).hexdigest()
    _another_checkout()
    assert unlocked.get("/api/projects/mine/blob/verdict", params=where).json() == here
    # Inspected from the bucket's copy, and shown as that verdict allows.
    r = unlocked.post("/api/projects/mine/blob/inspect", json=where)
    assert r.status_code == 200, r.text
    inline = r.json()["inline"]
    r = unlocked.get("/api/projects/mine/blob", params=where)
    assert r.status_code == 200 and r.content == BENIGN
    assert (r.headers["content-type"] == "application/pdf") is inline
    assert r.headers["content-disposition"].startswith("inline" if inline else "attachment")


def test_a_folder_that_exists_only_in_a_manifest_is_listed_with_its_file(unlocked, store):
    import app.main as main

    unlocked.post("/api/projects/init", json=init_body("mine"))
    out = _upload(unlocked, [("U1.step", STEP, {"kind": "3d_model", "store": "bucket"})]).json()["results"][0]
    _another_checkout()
    proj = main.PROJECTS_ROOT / "mine"
    folder = out["path"].rpartition("/")[0]
    if folder != "libraries":
        (proj / folder).rmdir()
        assert _node(unlocked, folder) == {"path": folder, "name": folder.rpartition("/")[2],
                                           "dir": True, "role": _node(unlocked, folder)["role"]}
    assert _node(unlocked, out["path"])["absent"] is True


def test_only_a_pointer_issued_to_this_project_is_followed(unlocked, store):
    import app.main as main

    unlocked.post("/api/projects/init", json=init_body("mine"))
    unlocked.post("/api/projects/init", json=init_body("theirs"))
    _upload(unlocked, [("secret.step", STEP, {"kind": "reference", "store": "bucket"})], project="theirs")
    theirs = json.loads((main.PROJECTS_ROOT / "theirs/references/blobs.json").read_text())["files"]["secret.step"]
    sha = hashlib.sha256(STEP).hexdigest()
    refs = main.PROJECTS_ROOT / "mine/references"
    refs.mkdir(exist_ok=True)

    # Their pointer, copied into this project's manifest.
    (refs / "blobs.json").write_text(json.dumps({"version": 1, "files": {"copied.step": theirs}}))
    r = unlocked.get("/api/projects/mine/blob", params={"path": "references/copied.step"})
    assert r.status_code == 409 and "did not issue" in r.json()["detail"]
    # Their hash, likewise.
    (refs / "blobs.json").write_text(json.dumps(
        {"version": 1, "files": {"copied.step": {"sha256": sha, "size": len(STEP)}}}))
    r = unlocked.get("/api/projects/mine/blob", params={"path": "references/copied.step"})
    assert r.status_code == 409 and "by its hash" in r.json()["detail"]
    assert store == []
    # And a file nothing names is still simply not there.
    assert unlocked.get("/api/projects/mine/blob", params={"path": "references/none.step"}).status_code == 404


def test_a_file_the_bucket_cannot_give_says_so(unlocked, store, bucket, monkeypatch):
    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("enclosure.step", STEP, {"kind": "reference", "store": "bucket"})])
    _another_checkout()
    bucket.clear()
    r = unlocked.get("/api/projects/mine/blob", params={"path": "references/enclosure.step"})
    assert r.status_code == 502 and "could not be fetched" in r.json()["detail"]
    for k in STORE:
        monkeypatch.delenv(k)
    r = unlocked.get("/api/projects/mine/blob", params={"path": "references/enclosure.step"})
    assert r.status_code == 503 and "not configured" in r.json()["detail"]


def test_a_manifest_entry_with_a_size_that_is_not_one_does_not_take_the_tree_down(unlocked, store):
    unlocked.post("/api/projects/init", json=init_body("mine"))
    _upload(unlocked, [("enclosure.step", STEP, {"kind": "reference", "store": "bucket"})])
    proj = _another_checkout()
    manifest = proj / "references/blobs.json"
    data = json.loads(manifest.read_text())
    data["files"]["enclosure.step"]["size"] = "unknown"
    manifest.write_text(json.dumps(data))
    node = _node(unlocked, "references/enclosure.step")
    assert node["absent"] is True and node["bytes"] == 0
    # Nor does a manifest that is a link out of the project.
    manifest.unlink()
    manifest.symlink_to("/etc/hostname")
    r = unlocked.get("/api/projects/mine/tree")
    assert r.status_code == 200 and _node(unlocked, "references/enclosure.step") is None
