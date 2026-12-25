"""Which run wrote which files under .pipeline/, and what each file is."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from blpl.core import artifact_catalog, cli, run_manifest


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    # Two writes inside one clock tick must still read as a change.
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def test_a_step_records_what_is_new_and_what_changed_and_nothing_else(tmp_path: Path) -> None:
    pipe = tmp_path / ".pipeline"
    _write(pipe / "bom.json", "old")
    _write(pipe / "nets.json", "untouched")
    rec = run_manifest.Recorder(tmp_path, command="run", board="core", run_id="42")

    with rec.step("stage1", board="core") as entry:
        _write(pipe / "bom.json", "newer and longer")
        _write(pipe / "review.core" / "spice.json", "{}")
        entry["exit_code"] = 0
    rec.finish(0)

    saved = json.loads((pipe / "runs" / "42.json").read_text())
    assert saved["run_id"] == "42" and saved["source"] == "app" and saved["exit_code"] == 0
    (step,) = saved["steps"]
    assert step["step"] == "stage1" and step["board"] == "core" and step["exit_code"] == 0
    assert sorted(f["path"] for f in step["files"]) == ["bom.json", "review.core/spice.json"]
    assert {f["path"]: f["size"] for f in step["files"]}["bom.json"] == len("newer and longer")


def test_two_writes_in_one_second_at_one_size_are_told_apart(tmp_path: Path) -> None:
    # Codex, PR #124. The readable time is to the second; the entry also
    # carries the nanoseconds, or a later run's rewrite of a fixed-name report
    # would be indistinguishable from the file this run left.
    report = tmp_path / ".pipeline" / "validation_report.json"
    first = run_manifest.Recorder(tmp_path, command="stage7", run_id="a")
    report.parent.mkdir()
    report.write_text("same size")
    os.utime(report, ns=(1_800_000_000_100_000_000, 1_800_000_000_100_000_000))
    first.finish(0)
    second = run_manifest.Recorder(tmp_path, command="stage7", run_id="b")
    report.write_text("same size")
    os.utime(report, ns=(1_800_000_000_600_000_000, 1_800_000_000_600_000_000))
    second.finish(0)

    a, b = (json.loads(r.path.read_text())["steps"][0]["files"][0] for r in (first, second))
    assert a["modified"] == b["modified"] and a["size"] == b["size"]
    assert a["mtime_ns"] != b["mtime_ns"]
    assert b["mtime_ns"] == report.stat().st_mtime_ns


def test_files_no_step_claimed_are_filed_under_the_command(tmp_path: Path) -> None:
    rec = run_manifest.Recorder(tmp_path, command="stage7", run_id="7")
    _write(tmp_path / ".pipeline" / "drc_report.json")
    rec.finish(1)
    (step,) = json.loads(rec.path.read_text())["steps"]
    assert step["step"] == "stage7" and step["exit_code"] == 1
    assert [f["path"] for f in step["files"]] == ["drc_report.json"]


def test_a_command_that_writes_nothing_leaves_no_manifest(tmp_path: Path) -> None:
    (tmp_path / ".pipeline").mkdir()
    rec = run_manifest.Recorder(tmp_path, command="skills", run_id="9")
    with rec.step("skills"):
        pass
    rec.finish(0)
    assert not (tmp_path / ".pipeline" / "runs").exists()


def test_the_manifest_is_on_disk_after_each_step_not_only_at_the_end(tmp_path: Path) -> None:
    # The app cancels a run by killing it. The stages that finished are what
    # someone then wants to see.
    rec = run_manifest.Recorder(tmp_path, command="run", run_id="k")
    with rec.step("stage0"):
        _write(tmp_path / ".pipeline" / "design_artifact.deterministic.json")
    saved = json.loads(rec.path.read_text())
    assert [s["step"] for s in saved["steps"]] == ["stage0"]
    assert saved["ended"] is None and saved["exit_code"] is None


def test_other_tools_folders_and_the_manifests_themselves_are_not_outputs(tmp_path: Path) -> None:
    pipe = tmp_path / ".pipeline"
    rec = run_manifest.Recorder(tmp_path, command="run", run_id="h")
    with rec.step("stage6"):
        _write(pipe / ".history" / ".git" / "index")       # KiCad's local history
        _write(pipe / "archive" / "old.kicad_pcb")
        _write(pipe / "runs" / "someone-else.json", "{}")
        _write(pipe / "hdm.yaml")
    (step,) = json.loads(rec.path.read_text())["steps"]
    assert [f["path"] for f in step["files"]] == ["hdm.yaml"]


def test_the_run_id_comes_from_the_environment_and_cannot_leave_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "../../etc/passwd")
    rec = run_manifest.Recorder(tmp_path, command="run")
    assert rec.path.parent == tmp_path / ".pipeline" / "runs"
    assert "/" not in rec.run_id and ".." not in rec.run_id.split("-")
    assert rec.record["source"] == "app"

    monkeypatch.delenv(run_manifest.RUN_ID_ENV)
    shell = run_manifest.Recorder(tmp_path, command="run")
    assert shell.run_id.startswith("cli-") and shell.record["source"] == "cli"


def test_load_all_is_newest_first_and_skips_a_damaged_file(tmp_path: Path) -> None:
    d = tmp_path / ".pipeline" / "runs"
    d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps({"run_id": "a", "started": "2026-01-01T00:00:00Z", "steps": []}))
    (d / "b.json").write_text(json.dumps({"run_id": "b", "started": "2026-02-01T00:00:00Z", "steps": []}))
    (d / "broken.json").write_text("{not json")
    assert [r["run_id"] for r in run_manifest.load_all(tmp_path)] == ["b", "a"]


def _run(run_id: str, started: str, *files: str, step: str = "stage6") -> dict:
    return {"run_id": run_id, "started": started, "command": "run", "source": "app",
            "steps": [{"step": step, "files": [{"path": p} for p in files]}]}


def test_the_newest_build_is_the_newest_run_that_generated_or_routed_a_board() -> None:
    """A review is about the board some run built. Later runs that only
    checked it, reviewed it or sat a panel over it built nothing: counting them
    would call a review stale because someone re-ran the DRC."""
    board = "p_2026-03-01_000000Z.kicad_pcb"
    runs = [
        _run("panel", "2026-03-04T00:00:00Z", "review_panel.json", step="review-panel"),
        _run("checks", "2026-03-03T00:00:00Z", "validation_report.json", "review_report.json"),
        # The router rewrites the board Stage 6 generated, under the same name.
        _run("routed", "2026-03-02T00:00:00Z", "autoroute_report.json", board, step="stage6a"),
        _run("built", "2026-03-01T00:00:00Z", "emitter_report.json", board, "nets.json"),
    ]
    assert run_manifest.latest_build(runs) == {
        "run_id": "routed", "started": "2026-03-02T00:00:00Z", "command": "run", "source": "app"}
    # The order the list arrives in is not the order it is read in.
    assert run_manifest.latest_build(list(reversed(runs)))["run_id"] == "routed"
    assert run_manifest.latest_build(runs[:2]) is None
    assert run_manifest.latest_build([]) is None


def test_a_routing_step_that_was_skipped_built_nothing() -> None:
    """With no router installed Stage 6a still writes its report, saying why
    it did not route, and leaves the board as it was (Codex, PR #182). A
    report from a building stage is not the board: counting it called every
    review stale after a run that changed nothing."""
    board = "p_2026-03-01_000000Z.kicad_pcb"
    built = _run("built", "2026-03-01T00:00:00Z", "emitter_report.json", board)
    skipped = _run("skipped", "2026-03-02T00:00:00Z", "autoroute_report.json", step="stage6a")
    assert run_manifest.latest_build([skipped, built])["run_id"] == "built"
    # Nor are the router's working copies of the board the board.
    scratch = _run("scratch", "2026-03-03T00:00:00Z", "autoroute/attempt1/p.kicad_pcb", step="stage6a")
    assert artifact_catalog.describe("autoroute/attempt1/p.kicad_pcb")["work"]
    assert run_manifest.latest_build([scratch, skipped, built])["run_id"] == "built"
    assert run_manifest.latest_build([skipped]) is None


def test_the_newest_build_of_one_board_is_not_another_boards() -> None:
    runs = [
        _run("ant", "2026-03-02T00:00:00Z", "p_sb-ant_2026-03-02_000000Z.kicad_pcb"),
        _run("core", "2026-03-01T00:00:00Z", "p_core_2026-03-01_000000Z.kicad_pcb"),
    ]
    boards = ["core", "sb-ant"]
    assert run_manifest.latest_build(runs, boards=boards, board="core")["run_id"] == "core"
    assert run_manifest.latest_build(runs, boards=boards, board="sb-ant")["run_id"] == "ant"
    assert run_manifest.latest_build(runs, boards=boards)["run_id"] == "ant"


def test_only_the_newest_manifests_are_kept(tmp_path: Path) -> None:
    d = tmp_path / ".pipeline" / "runs"
    d.mkdir(parents=True)
    for i in range(5):
        p = d / f"{i}.json"
        p.write_text("{}")
        os.utime(p, (1000 + i, 1000 + i))
    run_manifest._prune(d, keep=2)
    assert sorted(p.name for p in d.iterdir()) == ["3.json", "4.json"]


def test_a_cli_stage_leaves_a_manifest_naming_what_it_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "101")
    (tmp_path / "board.md").write_text(
        "# T\n\n## BOM\n\n| Ref | MPN | Manufacturer | Package | Qty |\n|---|---|---|---|---|\n"
        "| R1 | RC0402FR-0710KL | Yageo | 0402 | 1 |\n"
    )
    cli.main(["stage0-det", "--project-dir", str(tmp_path)])
    saved = json.loads((tmp_path / ".pipeline" / "runs" / "101.json").read_text())
    assert saved["command"] == "stage0-det" and saved["ended"]
    written = [f["path"] for s in saved["steps"] for f in s["files"]]
    assert "design_artifact.deterministic.json" in written


def test_the_run_command_records_one_step_per_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "102")
    (tmp_path / "board.md").write_text(
        "# T\n\n## BOM\n\n| Ref | MPN | Manufacturer | Package | Qty |\n|---|---|---|---|---|\n"
        "| R1 | RC0402FR-0710KL | Yageo | 0402 | 1 |\n"
    )
    cli.main(["run", "--project-dir", str(tmp_path), "--to", "stage0"])
    saved = json.loads((tmp_path / ".pipeline" / "runs" / "102.json").read_text())
    assert [s["step"] for s in saved["steps"]] == ["stage0-det"]
    assert [f["path"] for f in saved["steps"][0]["files"]] == ["design_artifact.deterministic.json"]


# --- the catalogue ------------------------------------------------------------

BOARDS = ["core", "sb-ant", "ant"]

# Real names, from a single-board and a seven-board project.
KNOWN = [
    "design_artifact.deterministic.json", "design_artifact.deterministic.sb-ant.json",
    "bom.json", "bom.core.json", "coverage_report.core.json", "gaps.json", "gaps.md",
    "nets.sb-ant.json", "hdm.yaml", "hdm.core.yaml", "manual_library_work.md",
    "pathfinder-handheld_core_2026-10-24_052630Z.kicad_sch",
    "pathfinder-handheld_core_2026-10-24_052630Z.kicad_pcb",
    "pathfinder-handheld_core_2026-10-24_052630Z-sheets/pathfinder-handheld_core_2026-10-24_052630Z-p02.kicad_sch",
    "verdacor-ear-tag-bm20_2026-11-10_183920Z-sheets/verdacor-ear-tag-bm20_2026-11-10_183920Z-p11.kicad_sch",
    "schematic.pdf", "schematic.core.pdf", "schematic.sb-ant.pdf",
    "verdacor-ear-tag-bm20_2026-11-10_183920Z.kicad_pro",
    "verdacor-ear-tag-bm20_2026-11-10_183920Z.kicad_prl",
    "sym-lib-table", "fp-lib-table.core", "lib-items.core.json",
    "lib-merge/Diode_SMD.pretty/D_SOD-323.kicad_mod",
    "emitter_report.json", "autoroute_report.core.json",
    "autoroute.core/x.pre-autoroute.kicad_pcb", "autoroute/x.dsn",
    "erc_report.core.json", "drc_report.json", "open_connections.core.json",
    "validation_report.json", "review_report.core.json", "review.md", "review.core.md",
    "review/spice.json", "review.core/emc.json", "review.core/spice_work/a.cir",
    "review/capability_mode.json", "review_panel.json",
    "review_panel_2026-10-24_052630Z.core.json", "crossboard.json",
    "analysis/lifecycle_cache.json", "board_3d.step", "board_3d.core.step",
    "models_report.core.json", "mech.json", "mech.core.json", "enclosure_handoff.core.zip",
]


@pytest.mark.parametrize("name", KNOWN)
def test_every_file_the_pipeline_writes_has_a_description(name: str) -> None:
    d = artifact_catalog.describe(name, BOARDS)
    assert d["known"], name
    assert d["stage"] and d["title"] and d["what"].endswith("."), name


def test_the_board_is_taken_out_of_the_name_wherever_it_is_written() -> None:
    s = artifact_catalog.strip_board
    assert s("nets.core.json", BOARDS) == ("nets.json", "core")
    assert s("nets.json", BOARDS) == ("nets.json", None)
    assert s("fp-lib-table.core", BOARDS) == ("fp-lib-table", "core")
    assert s("review.core/spice.json", BOARDS) == ("review/spice.json", "core")
    assert s("review/spice.json", BOARDS) == ("review/spice.json", None)
    assert s("p_core_2026-10-24_052630Z.kicad_pcb", BOARDS) == ("p_2026-10-24_052630Z.kicad_pcb", "core")
    # A schematic's page has the board in its folder's name and in its own.
    assert s("p_core_2026-10-24_052630Z-sheets/p_core_2026-10-24_052630Z-p02.kicad_sch", BOARDS) == (
        "p_2026-10-24_052630Z-sheets/p_2026-10-24_052630Z-p02.kicad_sch", "core")
    assert s("schematic.sb-ant.pdf", BOARDS) == ("schematic.pdf", "sb-ant")
    # sb-ant, not a board called ant with "sb-" left in the name.
    assert s("bom.sb-ant.json", BOARDS) == ("bom.json", "sb-ant")
    # A report whose own name contains a dot is not a board qualifier.
    assert s("design_artifact.deterministic.json", BOARDS) == ("design_artifact.deterministic.json", None)


def test_an_unknown_file_is_reported_as_unknown_not_dropped() -> None:
    d = artifact_catalog.describe("something_new.core.bin", BOARDS)
    assert d == {"stage": "", "title": "", "what": "", "shown_in": "", "work": False,
                 "board": "core", "known": False}


def test_working_files_are_marked_so_a_list_can_fold_them_away() -> None:
    work = {n for n in KNOWN if artifact_catalog.describe(n, BOARDS)["work"]}
    assert "review.core/spice_work/a.cir" in work and "autoroute/x.dsn" in work
    assert "verdacor-ear-tag-bm20_2026-11-10_183920Z.kicad_prl" in work
    # The reports a person reads are not.
    assert not work & {"drc_report.json", "review/spice.json", "review.md", "hdm.yaml"}


def test_a_stage_the_catalogue_names_is_one_the_run_log_names() -> None:
    known = set(cli._STAGE_ORDER) | {"review-panel", "crossboard"}
    assert {e.stage for e in artifact_catalog.CATALOG} <= known


def test_a_schematic_page_is_described_as_a_page_and_the_root_as_the_schematic() -> None:
    page = artifact_catalog.describe(
        "p_core_2026-10-24_052630Z-sheets/p_core_2026-10-24_052630Z-p02.kicad_sch", BOARDS)
    root = artifact_catalog.describe("p_core_2026-10-24_052630Z.kicad_sch", BOARDS)
    assert (page["title"], page["board"], page["stage"]) == ("Schematic page", "core", "stage6")
    assert (root["title"], root["board"]) == ("Schematic", "core")
    pdf = artifact_catalog.describe("schematic.core.pdf", BOARDS)
    assert (pdf["title"], pdf["board"], pdf["shown_in"]) == ("Schematic (PDF)", "core", "schematic")
