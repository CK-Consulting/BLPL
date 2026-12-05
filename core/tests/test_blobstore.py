"""Large files in a bucket, addressed by their hash."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from blpl.core import blobstore as b

CFG = b.Config(endpoint="https://acct.r2.example.com", bucket="lib",
               access_key_id="AKID", secret_key="SECRET")


class _Resp:
    def __init__(self, status: int, body: bytes = b""):
        self.status, self._body = status, io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)


class FakeBucket:
    """Stands in for the HTTPS connection: a dict behind the four requests.
    Refuses a request that is unsigned or whose body does not match the hash
    it declared, as the real store does."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.calls: list[tuple[str, str]] = []
        self.corrupt = False

    def __call__(self, host, timeout=None):
        assert host == "acct.r2.example.com"
        return self

    def request(self, method, path, body=None, headers=None):
        self.calls.append((method, path))
        assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKID/")
        assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in headers["Authorization"]
        assert path.startswith("/lib/sha256/")
        if method == "PUT":
            data = body.read() if hasattr(body, "read") else body
            assert headers["Content-Length"] == str(len(data))
            assert hashlib.sha256(data).hexdigest() == headers["x-amz-content-sha256"]
            self.objects[path] = data
            self._resp = _Resp(200)
        elif method == "DELETE":
            self.objects.pop(path, None)
            self._resp = _Resp(204)
        elif path not in self.objects:
            self._resp = _Resp(404, b"<Error><Code>NoSuchKey</Code></Error>")
        else:
            data = self.objects[path]
            self._resp = _Resp(200, b"" if method == "HEAD" else (b"tampered" if self.corrupt else data))

    def getresponse(self):
        return self._resp

    def close(self):
        pass


@pytest.fixture()
def bucket(monkeypatch) -> FakeBucket:
    fake = FakeBucket()
    monkeypatch.setattr(b.http.client, "HTTPSConnection", fake)
    return fake


def test_a_file_is_stored_under_its_hash_and_only_once(tmp_path: Path, bucket: FakeBucket) -> None:
    f = tmp_path / "BM20BC.step"
    f.write_bytes(b"ISO-10303-21; a module")
    digest = hashlib.sha256(f.read_bytes()).hexdigest()

    first = b.put_file(CFG, f)
    assert first == {"sha256": digest, "size": 22, "uploaded": True}
    assert list(bucket.objects) == [f"/lib/sha256/{digest[:2]}/{digest}"]

    # The same bytes under another name: nothing is sent.
    copy = tmp_path / "renamed.stp"
    copy.write_bytes(f.read_bytes())
    assert b.put_file(CFG, copy)["uploaded"] is False
    assert [m for m, _ in bucket.calls].count("PUT") == 1


def test_what_comes_back_is_checked_against_what_was_asked_for(tmp_path: Path, bucket: FakeBucket) -> None:
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.7 datasheet")
    digest = b.put_file(CFG, f)["sha256"]

    out = b.fetch(CFG, digest, tmp_path / "out" / "a.pdf")
    assert out.read_bytes() == f.read_bytes()

    bucket.corrupt = True
    with pytest.raises(b.BlobError, match="different bytes"):
        b.fetch(CFG, digest, tmp_path / "bad" / "a.pdf")
    # Nothing of the wrong download is left where the file would have been.
    assert list((tmp_path / "bad").iterdir()) == []


def test_a_missing_object_says_so_and_a_bad_hash_never_reaches_the_bucket(tmp_path, bucket) -> None:
    with pytest.raises(b.BlobError, match="not in blob storage"):
        b.fetch(CFG, "0" * 64, tmp_path / "x")
    assert b.exists(CFG, "0" * 64) is False
    before = len(bucket.calls)
    for bad in ("../../etc/passwd", "ABC", "0" * 63, "g" * 64):
        with pytest.raises(b.BlobError, match="not a SHA-256"):
            b.exists(CFG, bad)
    assert len(bucket.calls) == before


def test_the_cache_serves_a_second_request_without_asking_the_bucket(tmp_path: Path, bucket) -> None:
    f = tmp_path / "m.step"
    f.write_bytes(b"model")
    digest = b.put_file(CFG, f)["sha256"]
    cache = tmp_path / "cache"

    first = b.cached(CFG, digest, cache)
    gets = [m for m, _ in bucket.calls].count("GET")
    assert b.cached(CFG, digest, cache) == first
    assert [m for m, _ in bucket.calls].count("GET") == gets

    # And a tool that needs it at a path gets a copy there.
    placed = b.materialise(CFG, digest, tmp_path / "libraries" / "3dmodels" / "m.step", cache)
    assert placed.read_bytes() == b"model"
    assert [m for m, _ in bucket.calls].count("GET") == gets


def test_delete_removes_it_and_is_quiet_about_one_already_gone(tmp_path: Path, bucket) -> None:
    f = tmp_path / "m.step"
    f.write_bytes(b"model")
    digest = b.put_file(CFG, f)["sha256"]
    b.delete(CFG, digest)
    assert b.exists(CFG, digest) is False
    b.delete(CFG, digest)


def test_a_download_link_is_signed_expires_and_names_the_file() -> None:
    digest = "ab" * 32
    url = b.presign_get(CFG, digest, expires=120, filename='BM20BC "v2".step',
                        now=datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    assert url.startswith(f"https://acct.r2.example.com/lib/sha256/ab/{digest}?")
    assert "X-Amz-Expires=120" in url and "X-Amz-Date=20270102T030405Z" in url
    assert "X-Amz-Credential=AKID%2F20270102%2Fauto%2Fs3%2Faws4_request" in url
    assert url.rsplit("X-Amz-Signature=", 1)[1] and "SECRET" not in url
    # The filename cannot break out of the header it is put in.
    assert "filename%3D%22BM20BC%20_v2_.step%22" in url
    # A different moment or object is a different signature.
    later = b.presign_get(CFG, digest, expires=120,
                          now=datetime(2027, 1, 2, 3, 4, 6, tzinfo=timezone.utc))
    assert later.rsplit("=", 1)[1] != url.rsplit("=", 1)[1]


def test_settings_are_read_by_either_name_and_a_gap_is_named() -> None:
    env = {"R2_ENDPOINT": "https://x.r2.cloudflarestorage.com", "R2_BUCKET_NAME": "lib",
           "R2_ACCESS_KEY_ID": "id", "R2_SECRET_KEY": "s", "R2_TOKEN": "unused"}
    cfg = b.Config.from_env(env)
    assert (cfg.bucket, cfg.region) == ("lib", "auto") and b.configured(env)
    # BLPL's own names win, so a deployment is not tied to one provider's.
    assert b.Config.from_env({**env, "BLPL_BLOB_BUCKET": "other"}).bucket == "other"

    with pytest.raises(b.NotConfigured, match="BLPL_BLOB_SECRET_KEY"):
        b.Config.from_env({k: v for k, v in env.items() if k != "R2_SECRET_KEY"})
    with pytest.raises(b.NotConfigured, match="https"):
        b.Config.from_env({**env, "R2_ENDPOINT": "http://x.example.com"})
    assert b.configured({}) is False


def test_an_unreachable_store_is_an_error_about_the_store(tmp_path, monkeypatch) -> None:
    class Down:
        def __init__(self, *a, **k): pass
        def request(self, *a, **k): raise OSError("connection refused")
        def close(self): pass

    monkeypatch.setattr(b.http.client, "HTTPSConnection", Down)
    with pytest.raises(b.BlobError, match="could not reach blob storage"):
        b.exists(CFG, "0" * 64)


# --- the manifest git keeps -----------------------------------------------------

from blpl.core import blob_manifest as m  # noqa: E402


def test_adding_a_file_records_it_and_takes_it_out_of_git(tmp_path: Path, bucket) -> None:
    import json

    root = tmp_path / "libraries"
    model = root / "3dmodels" / "Fanstel.3dshapes" / "BM20BC.step"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"ISO-10303-21; module")
    (root / ".gitignore").write_text("*.bak\n")

    entry = m.add(CFG, root, model, origin="vendor download")
    assert entry["path"] == "3dmodels/Fanstel.3dshapes/BM20BC.step" and entry["uploaded"] is True

    saved = json.loads((root / "blobs.json").read_text())
    assert saved["files"] == {"3dmodels/Fanstel.3dshapes/BM20BC.step": {
        "sha256": hashlib.sha256(b"ISO-10303-21; module").hexdigest(), "size": 20,
        "origin": "vendor download"}}
    ignore = (root / ".gitignore").read_text().splitlines()
    assert ignore[0] == "*.bak"                       # what was there is kept
    assert "/3dmodels/Fanstel.3dshapes/BM20BC.step" in ignore

    # A second file: the block is rewritten, not appended twice.
    other = root / "datasheets" / "a [rev B].pdf"
    other.parent.mkdir()
    other.write_bytes(b"%PDF")
    m.add(CFG, root, "datasheets/a [rev B].pdf")
    text = (root / ".gitignore").read_text()
    assert text.count("# >>> files kept in blob storage") == 1
    assert "/datasheets/a \\[rev B\\].pdf" in text      # a literal name, not a pattern


def test_pull_restores_what_is_missing_and_leaves_a_changed_file_alone(tmp_path: Path, bucket) -> None:
    root = tmp_path / "lib"
    (root / "a").mkdir(parents=True)
    (root / "a" / "one.step").write_bytes(b"one")
    (root / "a" / "two.step").write_bytes(b"two")
    m.add(CFG, root, "a/one.step")
    m.add(CFG, root, "a/two.step")

    (root / "a" / "one.step").unlink()                 # a fresh clone has neither file
    (root / "a" / "two.step").write_bytes(b"edited")   # someone's edit, not yet recorded
    assert {r["path"]: r["state"] for r in m.status(root)} == {
        "a/one.step": "missing", "a/two.step": "changed"}

    result = m.pull(CFG, root, tmp_path / "cache")
    assert result == {"fetched": ["a/one.step"], "present": [], "changed": ["a/two.step"],
                      "pointers": []}
    assert (root / "a" / "one.step").read_bytes() == b"one"
    assert (root / "a" / "two.step").read_bytes() == b"edited"
    assert m.pull(CFG, root, tmp_path / "cache")["present"] == ["a/one.step"]


def test_removing_an_entry_stops_ignoring_the_file_and_keeps_the_object(tmp_path: Path, bucket) -> None:
    root = tmp_path / "lib"
    root.mkdir()
    (root / "x.step").write_bytes(b"x")
    digest = m.add(CFG, root, "x.step")["sha256"]
    assert m.remove(root, "x.step") is True and m.remove(root, "x.step") is False
    assert m.load(root) == {}
    assert "x.step" not in (root / ".gitignore").read_text()
    assert b.exists(CFG, digest)       # another folder or an older commit may name it


@pytest.mark.parametrize("bad", ["../outside.step", "/etc/passwd", ""])
def test_a_path_outside_the_folder_is_refused(tmp_path: Path, bucket, bad: str) -> None:
    with pytest.raises(m.ManifestError):
        m.add(CFG, tmp_path, bad)


def test_a_manifest_naming_something_other_than_a_hash_is_refused(tmp_path: Path) -> None:
    (tmp_path / "blobs.json").write_text('{"files": {"a.step": {"sha256": "../../x", "size": 1}}}')
    with pytest.raises(b.BlobError, match="not a SHA-256"):
        m.load(tmp_path)
    (tmp_path / "blobs.json").write_text('{"files": {"../a.step": {"sha256": "%s", "size": 1}}}' % ("a" * 64))
    with pytest.raises(m.ManifestError):
        m.load(tmp_path)


def test_the_cli_adds_reports_and_pulls(tmp_path: Path, bucket, monkeypatch, capsys) -> None:
    from blpl.core import cli

    for k, v in {"R2_ENDPOINT": CFG.endpoint, "R2_BUCKET_NAME": CFG.bucket,
                 "R2_ACCESS_KEY_ID": CFG.access_key_id, "R2_SECRET_KEY": CFG.secret_key,
                 "BLPL_BLOB_CACHE": str(tmp_path / "cache")}.items():
        monkeypatch.setenv(k, v)
    root = tmp_path / "lib"
    root.mkdir()
    (root / "m.step").write_bytes(b"model")

    assert cli.main(["blobs", "add", "--dir", str(root), "m.step", "--origin", "vendor"]) == 0
    assert "m.step recorded (5 bytes, uploaded)" in capsys.readouterr().out
    (root / "m.step").unlink()
    assert cli.main(["blobs", "status", "--dir", str(root)]) == 0
    assert "missing  m.step" in capsys.readouterr().out
    assert cli.main(["blobs", "pull", "--dir", str(root)]) == 0
    assert (root / "m.step").read_bytes() == b"model"

    (root / "m.step").write_bytes(b"edited")
    assert cli.main(["blobs", "status", "--dir", str(root)]) == 1      # needs a person
    capsys.readouterr()
    monkeypatch.delenv("R2_SECRET_KEY")
    assert cli.main(["blobs", "pull", "--dir", str(root)]) == 1
    assert "BLPL_BLOB_SECRET_KEY" in capsys.readouterr().err


def test_a_path_that_leaves_the_folder_through_a_link_is_refused(tmp_path: Path, bucket) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "x.step").write_bytes(b"not ours")
    root = tmp_path / "lib"
    root.mkdir()
    (root / "models").symlink_to(outside, target_is_directory=True)
    with pytest.raises(m.ManifestError, match="through a link"):
        m.add(CFG, root, "models/x.step")
    assert bucket.objects == {}
    # And a manifest that names such a path is not followed either.
    (root / "blobs.json").write_text(
        '{"files": {"models/y.step": {"sha256": "%s", "size": 1}}}' % ("a" * 64))
    with pytest.raises(m.ManifestError, match="through a link"):
        m.pull(CFG, root, tmp_path / "cache")
    assert not (outside / "y.step").exists()


def test_a_copy_cut_short_leaves_nothing_where_the_file_goes(tmp_path: Path, bucket, monkeypatch) -> None:
    f = tmp_path / "m.step"
    f.write_bytes(b"model")
    digest = b.put_file(CFG, f)["sha256"]
    b.cached(CFG, digest, tmp_path / "cache")

    def cut_short(src, dst):
        Path(dst).write_bytes(b"mo")
        raise OSError("disk full")

    monkeypatch.setattr(b.shutil, "copyfile", cut_short)
    dest = tmp_path / "lib" / "m.step"
    with pytest.raises(OSError):
        b.materialise(CFG, digest, dest, tmp_path / "cache")
    assert list(dest.parent.iterdir()) == []       # no partial file, no leftover
