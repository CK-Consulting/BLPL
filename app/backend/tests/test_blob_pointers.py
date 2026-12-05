"""Pointers to files in blob storage: issued once, resolved only for the
project they were issued to, and registered only by an administrator."""

from __future__ import annotations

import json

import pytest

from conftest import enter_admin, init_body, sign_in

SHA_A, SHA_B, SHA_GONE = "a" * 64, "b" * 64, "c" * 64
STORE = {"R2_ENDPOINT": "https://acct.r2.example.com", "R2_BUCKET_NAME": "b",
         "R2_ACCESS_KEY_ID": "id", "R2_SECRET_KEY": "secret"}


@pytest.fixture
def two_projects(client):
    sign_in(client)
    client.post("/api/projects/init", json=init_body("mine"))
    client.post("/api/projects/init", json=init_body("theirs"))
    return client


def _ids(session):
    from app.models import Project
    return {p.name: p.id for p in session.query(Project).all()}


def test_a_pointer_resolves_for_its_project_and_for_no_other(two_projects) -> None:
    from app import blob_pointers as bp
    from app.db import SessionFactory

    with SessionFactory() as s:
        ids = _ids(s)
        mine = bp.issue(s, project_id=ids["mine"], sha256=SHA_A, size=5, path="a.step",
                        source="upload", user_id=None)
        lib = bp.issue(s, project_id=None, sha256=SHA_B, size=7, path="vendor/b.step",
                       source="register", user_id=None)
        s.commit()
    assert mine.startswith("bp_") and len(mine) == 25 and mine != lib

    ask_mine, ask_theirs = bp.resolver("mine"), bp.resolver("theirs")
    assert ask_mine("project", mine) == SHA_A
    assert ask_theirs("project", mine) is None        # copied into another project
    assert ask_mine("library", mine) is None          # nor passed off as the library's
    assert ask_theirs("library", lib) == SHA_B        # the library is everyone's
    assert ask_mine("project", lib) is None
    assert ask_mine("project", "bp_" + "x" * 22) is None
    assert ask_mine("anything-else", mine) is None


def test_the_same_bytes_registered_again_keep_their_pointer_and_another_project_gets_its_own(
        two_projects) -> None:
    from app import blob_pointers as bp
    from app.db import SessionFactory
    from app.models import BlobPointer

    with SessionFactory() as s:
        ids = _ids(s)
        kw = dict(sha256=SHA_A, size=5, path="a.step", source="upload", user_id=None)
        first = bp.issue(s, project_id=ids["mine"], **kw)
        again = bp.issue(s, project_id=ids["mine"], **{**kw, "path": "moved/a.step"})
        other = bp.issue(s, project_id=ids["theirs"], **kw)
        s.commit()
        assert first == again and other != first
        assert s.query(BlobPointer).count() == 2
        # Members read their project's pointers, and never the hash.
        rows = bp.listing(s, ids["mine"])
    assert [r["pointer"] for r in rows] == [first] and rows[0]["path"] == "a.step"
    assert SHA_A not in json.dumps(rows)


def _manifest(name: str, files: dict) -> None:
    import app.main as main

    folder = main.PROJECTS_ROOT / name / "libraries"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "blobs.json").write_text(json.dumps({"schema_version": 1, "files": files}))


def _as_admin(monkeypatch, in_bucket=(SHA_A, SHA_B)):
    from blpl.core import blobstore

    monkeypatch.setenv("BLPL_ADMIN_EMAILS", "test@example.com")
    enter_admin(None)
    for k, v in STORE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(blobstore, "exists", lambda cfg, sha: sha in in_bucket)


def test_an_administrator_registers_what_the_bucket_holds_and_the_file_is_rewritten(
        two_projects, monkeypatch) -> None:
    import app.main as main

    client = two_projects
    _as_admin(monkeypatch)
    _manifest("mine", {"a.step": {"sha256": SHA_A, "size": 5, "origin": "vendor download"},
                       "gone.step": {"sha256": SHA_GONE, "size": 9}})
    r = client.post("/api/projects/mine/blob-pointers/register", json={"folder": "libraries"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["registered"] == ["a.step"] and out["not_in_bucket"] == ["gone.step"]
    assert out["manifest"] == "libraries/blobs.json"

    files = json.loads((main.PROJECTS_ROOT / "mine/libraries/blobs.json").read_text())["files"]
    # The hash is gone from the file; what it was written with is kept.
    assert set(files["a.step"]) == {"pointer", "size", "origin"} and files["a.step"]["size"] == 5
    assert files["gone.step"] == {"sha256": SHA_GONE, "size": 9}     # not in the bucket: untouched
    listed = client.get("/api/projects/mine/blob-pointers").json()["pointers"]
    assert [p["pointer"] for p in listed] == [files["a.step"]["pointer"]]
    assert listed[0]["path"] == "libraries/a.step" and listed[0]["source"] == "register"
    assert SHA_A not in json.dumps(listed)

    from app import blob_pointers as bp
    assert bp.resolver("mine")("project", files["a.step"]["pointer"]) == SHA_A
    assert bp.resolver("theirs")("project", files["a.step"]["pointer"]) is None

    # Again: nothing left to register, nothing rewritten.
    again = client.post("/api/projects/mine/blob-pointers/register", json={"folder": "libraries"}).json()
    assert again["registered"] == [] and again["committed"] is False


def test_registering_is_not_for_a_member(two_projects, monkeypatch) -> None:
    client = two_projects
    _as_admin(monkeypatch)
    monkeypatch.setenv("BLPL_ADMIN_EMAILS", "someone-else@example.com")
    _manifest("mine", {"a.step": {"sha256": SHA_A, "size": 5}})
    r = client.post("/api/projects/mine/blob-pointers/register", json={"folder": "libraries"})
    assert r.status_code == 404
    assert client.get("/api/projects/mine/blob-pointers").json() == {"pointers": []}


def test_register_refuses_a_folder_outside_the_project_and_a_file_that_is_no_manifest(
        two_projects, monkeypatch) -> None:
    import app.main as main

    client = two_projects
    _as_admin(monkeypatch)
    assert client.post("/api/projects/mine/blob-pointers/register",
                       json={"folder": "../theirs/libraries"}).status_code == 400
    assert client.post("/api/projects/mine/blob-pointers/register",
                       json={"folder": ".git"}).status_code == 400
    assert client.post("/api/projects/mine/blob-pointers/register",
                       json={"folder": "nowhere"}).status_code == 404
    _manifest("mine", {"a.step": {"sha256": "not-a-hash", "size": 5}})
    assert client.post("/api/projects/mine/blob-pointers/register",
                       json={"folder": "libraries"}).status_code == 422
    (main.PROJECTS_ROOT / "mine/libraries/blobs.json").write_text("{oops")
    assert client.post("/api/projects/mine/blob-pointers/register",
                       json={"folder": "libraries"}).status_code == 422


def test_with_no_store_there_is_nothing_to_check_a_hash_against(two_projects, monkeypatch) -> None:
    client = two_projects
    _as_admin(monkeypatch)
    for k in STORE:
        monkeypatch.delenv(k, raising=False)
    _manifest("mine", {"a.step": {"sha256": SHA_A, "size": 5}})
    r = client.post("/api/projects/mine/blob-pointers/register", json={"folder": "libraries"})
    assert r.status_code == 409 and "not configured" in r.json()["detail"]


def test_the_pointers_of_a_project_are_for_its_members(client) -> None:
    assert client.get("/api/projects/mine/blob-pointers").status_code == 401
    assert client.post("/api/projects/mine/blob-pointers/register", json={}).status_code == 401
