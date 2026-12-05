"""The emitted schematic as the app serves it: one sheet or a root and pages,
and the PDF Stage 6 exported."""

from __future__ import annotations

import json

from conftest import init_body, sign_in

ROOT = "scratch_2026-12-05_010000Z.kicad_sch"
SHEETS = "scratch_2026-12-05_010000Z-sheets"


def _emit(client, *, pages=2, pdf=True, report=True):
    import app.main as main

    sign_in(client)
    client.post("/api/projects/init", json=init_body("scratch"))
    pipe = main.PROJECTS_ROOT / "scratch" / ".pipeline"
    (pipe / SHEETS).mkdir(parents=True, exist_ok=True)
    (pipe / ROOT).write_text("(kicad_sch root)")
    (pipe / ROOT.replace(".kicad_sch", ".kicad_pcb")).write_text("(kicad_pcb)")
    rels = []
    for n in range(2, 2 + pages):
        rel = f"{SHEETS}/scratch_2026-12-05_010000Z-p{n:02d}.kicad_sch"
        (pipe / rel).write_text(f"(kicad_sch page {n})")
        rels.append(rel)
    if pdf:
        (pipe / "schematic.pdf").write_bytes(b"%PDF-1.7 pages")
    if report:
        (pipe / "emitter_report.json").write_text(json.dumps({"schematic": {
            "root": ROOT, "pages": rels,
            "pdf": {"ok": pdf, "pdf": "schematic.pdf" if pdf else None}}}))
    return pipe


def test_a_paged_schematic_comes_with_its_pages_named_as_the_root_names_them(client) -> None:
    _emit(client)
    out = client.get("/api/projects/scratch/design?part=sch").json()
    assert [s["filename"] for s in out["sources"]] == [
        ROOT, f"{SHEETS}/scratch_2026-12-05_010000Z-p02.kicad_sch",
        f"{SHEETS}/scratch_2026-12-05_010000Z-p03.kicad_sch"]
    assert out["sources"][1]["content"] == "(kicad_sch page 2)"
    assert out["schematic"] == {"root": ROOT, "pages": 3, "pdf": "schematic.pdf"}


def test_each_part_can_be_asked_for_alone_and_both_is_still_the_default(client) -> None:
    _emit(client)
    pcb = client.get("/api/projects/scratch/design?part=pcb").json()
    assert [s["filename"] for s in pcb["sources"]] == [ROOT.replace(".kicad_sch", ".kicad_pcb")]
    assert pcb["schematic"] is None
    both = client.get("/api/projects/scratch/design").json()
    assert len(both["sources"]) == 4 and both["sources"][-1]["filename"].endswith(".kicad_pcb")
    assert client.get("/api/projects/scratch/design?part=gerber").status_code == 400


def test_a_board_compiled_before_paging_is_one_sheet_with_no_pdf(client) -> None:
    _emit(client, pages=0, pdf=False, report=False)
    out = client.get("/api/projects/scratch/design?part=sch").json()
    assert len(out["sources"]) == 1
    assert out["schematic"] == {"root": ROOT, "pages": 1, "pdf": None}
    assert client.get("/api/projects/scratch/schematic.pdf").status_code == 404


def test_a_record_about_another_emit_gives_neither_its_pages_nor_its_pdf(client) -> None:
    pipe = _emit(client)
    # A newer compile wrote a new root; the report on disk in this test still
    # describes the old one, as it would if that compile died before its report.
    newer = "scratch_2026-12-05_020000Z.kicad_sch"
    (pipe / newer).write_text("(kicad_sch newer)")
    out = client.get("/api/projects/scratch/design?part=sch").json()
    assert [s["filename"] for s in out["sources"]] == [newer]
    assert out["schematic"]["pdf"] is None
    assert client.get("/api/projects/scratch/schematic.pdf").status_code == 404


def test_a_page_path_that_leaves_the_pipeline_folder_is_not_served(client) -> None:
    pipe = _emit(client, pages=1)
    (pipe.parent / "secret.kicad_sch").write_text("(not a page)")
    (pipe / "notes.txt").write_text("not a schematic")
    rec = json.loads((pipe / "emitter_report.json").read_text())
    rec["schematic"]["pages"] += ["../secret.kicad_sch", "notes.txt", "gone.kicad_sch", 7]
    (pipe / "emitter_report.json").write_text(json.dumps(rec))
    out = client.get("/api/projects/scratch/design?part=sch").json()
    assert len(out["sources"]) == 2 and out["schematic"]["pages"] == 2


def test_the_pdf_downloads_as_a_pdf_and_only_when_the_export_worked(client) -> None:
    pipe = _emit(client)
    r = client.get("/api/projects/scratch/schematic.pdf")
    assert r.status_code == 200 and r.content == b"%PDF-1.7 pages"
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'attachment; filename="scratch-schematic.pdf"'

    # The export failed on the next compile; the old file is still on disk.
    rec = json.loads((pipe / "emitter_report.json").read_text())
    rec["schematic"]["pdf"] = {"ok": False, "pdf": None, "reason": "kicad-cli failed"}
    (pipe / "emitter_report.json").write_text(json.dumps(rec))
    assert client.get("/api/projects/scratch/schematic.pdf").status_code == 404
    assert client.get("/api/projects/scratch/design?part=sch").json()["schematic"]["pdf"] is None


def test_the_routes_need_a_signed_in_member(client) -> None:
    assert client.get("/api/projects/scratch/schematic.pdf").status_code == 401
    assert client.get("/api/projects/scratch/design?part=sch").status_code == 401
