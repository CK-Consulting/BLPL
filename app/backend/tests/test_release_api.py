"""The release package over the API.

blpl.core.release, the package and the gate on it, is tested in the pipeline's
own suite (test_release.py). Split out when the pipeline and the app became
separate trees.
"""

from __future__ import annotations

import json

from blpl.core import release
from conftest import sign_in, init_body


def test_the_release_route_serves_the_package_even_when_it_was_refused(client) -> None:
    """A refused package carries a README saying so, which is more useful than a
    download that silently does not exist."""
    sign_in(client)
    client.post("/api/projects/init", json=init_body("scratch"))

    assert client.get("/api/projects/scratch/release").json() == {"exists": False}
    assert client.get("/api/projects/scratch/release/latest.zip").status_code == 404

    import app.main as main

    # PROJECTS_ROOT directly, not main._project_dir: that resolver now enforces
    # membership and needs a session and a user. This test only wants the path.
    proj = main.PROJECTS_ROOT / "scratch"
    (proj / "kicad").mkdir(exist_ok=True)  # where Stage 6 publishes the board
    (proj / "kicad" / "dev.kicad_pcb").write_text("(kicad_pcb)\n", encoding="utf-8")
    manifest = release.build(proj, now="2026-08-12_120000Z")
    assert not manifest["quotable"]

    got = client.get("/api/projects/scratch/release").json()
    assert got["exists"] and got["quotable"] is False
    zip_response = client.get("/api/projects/scratch/release/latest.zip")
    assert zip_response.status_code == 200
    assert zip_response.headers["content-type"] == "application/zip"
    # Named for the build it is, so two downloads side by side can be told apart.
    assert zip_response.headers["content-disposition"] == (
        'attachment; filename="release_2026-08-12_120000Z.zip"')


def test_earlier_packages_are_listed_and_each_can_be_downloaded(client) -> None:
    """A build never removes the one before it; only the newest had a route."""
    import io
    import zipfile

    import app.main as main

    sign_in(client)
    client.post("/api/projects/init", json=init_body("scratch"))
    assert client.get("/api/projects/scratch/releases").json() == {"releases": []}

    proj = main.PROJECTS_ROOT / "scratch"
    (proj / "kicad").mkdir(exist_ok=True)
    (proj / "kicad" / "dev.kicad_pcb").write_text("(kicad_pcb)\n", encoding="utf-8")
    release.build(proj, now="2026-08-12_120000Z")
    release.build(proj, now="2026-09-01_080000Z", lcsc=True)
    # A build that died before writing its manifest, and things that are not builds.
    (proj / "release" / "2026-09-02_000000Z").mkdir()
    (proj / "release" / "notes").mkdir()

    # A package from before options were recorded: unknown, not switched off.
    old = proj / "release" / "2026-08-12_120000Z" / "manifest.json"
    was = json.loads(old.read_text())
    del was["options"]
    old.write_text(json.dumps(was))

    rows = client.get("/api/projects/scratch/releases").json()["releases"]
    assert "options" not in rows[2]
    assert rows[1]["steps"] and all(set(x) == {"step", "ok"} for x in rows[1]["steps"])
    assert [(r["created"], r["latest"]) for r in rows] == [
        ("2026-09-02_000000Z", False), ("2026-09-01_080000Z", True), ("2026-08-12_120000Z", False)]
    assert rows[0] == {"created": "2026-09-02_000000Z", "latest": False, "unreadable": True}
    assert rows[1]["options"]["lcsc"] is True
    assert rows[2]["quotable"] is False and rows[2]["bytes"] > 0 and rows[2]["incomplete"]

    r = client.get("/api/projects/scratch/release/2026-08-12_120000Z.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == 'attachment; filename="release_2026-08-12_120000Z.zip"'
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("manifest.json"))
    assert manifest["created"] == "2026-08-12_120000Z"
    # The newest is still the newest, and a stamp is the only thing accepted.
    assert client.get("/api/projects/scratch/release/latest.zip").headers["content-disposition"].endswith(
        'release_2026-09-01_080000Z.zip"')
    for bad in ("2026-09-02_000000Z", "2025-01-01_000000Z", "notes", "..%2F..%2Fsecret"):
        assert client.get(f"/api/projects/scratch/release/{bad}.zip").status_code == 404


def test_building_a_release_from_the_app_carries_the_board_and_the_lcsc_choice(client, monkeypatch) -> None:
    """The options live on the Release tab: nobody has to run the release with
    --lcsc from a command line to get JLCPCB's part numbers looked up."""
    sign_in(client)
    client.post("/api/projects/init", json=init_body("scratch"))
    import app.main as main
    from fastapi.responses import PlainTextResponse

    seen = {}

    def fake_start(session, user, project_id, name, cmd, env):
        seen["name"], seen["cmd"] = name, cmd
        return PlainTextResponse("started")

    monkeypatch.setattr(main, "_start_run", fake_start)
    assert client.post("/api/projects/scratch/release?lcsc=true").status_code == 200
    assert "--lcsc" in seen["cmd"] and "--board" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release").status_code == 200
    assert "--lcsc" not in seen["cmd"] and "--odb" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?odb=true&lcsc=true").status_code == 200
    assert "--odb" in seen["cmd"] and "--lcsc" in seen["cmd"] and "--circuithub" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?circuithub=true").status_code == 200
    assert "--circuithub" in seen["cmd"] and "--odb" not in seen["cmd"]
    assert "--step" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?step=true").status_code == 200
    assert "--step" in seen["cmd"] and "--odb" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?gerber_zip=true").status_code == 200
    assert "--gerber-zip" in seen["cmd"] and "--seeed" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?seeed=true").status_code == 200
    assert "--seeed" in seen["cmd"] and "--gerber-zip" not in seen["cmd"]
    assert client.post("/api/projects/scratch/release?board=ghost").status_code == 400


def test_a_download_is_named_for_its_build_even_without_a_manifest(tmp_path) -> None:
    """latest.json is what says when the package was built. Without it the
    name still carries a time, from the archive itself, never none at all."""
    import os

    from app.main import release_filename

    archive = tmp_path / "latest.zip"
    archive.write_bytes(b"PK")
    os.utime(archive, (1786536000, 1786536000))  # 2026-08-12 12:00:00 UTC
    assert release_filename(archive) == "release_2026-08-12_120000Z.zip"
    (tmp_path / "latest.json").write_text('{"created": "2026-08-12_131500Z"}')
    assert release_filename(archive) == "release_2026-08-12_131500Z.zip"
    (tmp_path / "latest.json").write_text('{"created": "../../etc"}')
    assert release_filename(archive) == "release_2026-08-12_120000Z.zip"
