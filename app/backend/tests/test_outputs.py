"""The pipeline's outputs grouped by run, each file with what it is."""

from __future__ import annotations


from app import outputs
from app.sandbox import runpath

T1, T2 = 1_800_000_000.0, 1_800_000_500.0


def _man(run_id: str, started: str, steps: list[dict], **kw) -> dict:
    return {"run_id": run_id, "source": "app", "command": "run", "board": None,
            "started": started, "ended": started, "exit_code": 0, "steps": steps, **kw}


def _f(path: str, size: int, mtime: float) -> dict:
    return {"path": path, "size": size, "modified": outputs.stamp(mtime)}


def test_a_file_is_current_only_in_the_run_that_wrote_it_last() -> None:
    on_disk = {"drc_report.json": (20, T2), "nets.json": (5, T1)}
    old = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage4", "board": None, "exit_code": 0, "files": [_f("nets.json", 5, T1)]},
        {"step": "stage7", "board": None, "exit_code": 0,
         "files": [_f("drc_report.json", 10, T1), _f("erc_report.json", 3, T1)]},
    ])
    new = _man("2", "2027-01-02T00:00:00Z", [
        {"step": "stage7", "board": None, "exit_code": 1, "files": [_f("drc_report.json", 20, T2)]},
    ])
    out = outputs.build(on_disk, [new, old], boards=[])

    assert [r["run_id"] for r in out["runs"]] == ["2", "1"]
    state = {(r["run_id"], f["path"]): f["state"]
             for r in out["runs"] for s in r["steps"] for f in s["files"]}
    assert state == {
        ("2", "drc_report.json"): "current",
        ("1", "drc_report.json"): "replaced",   # a later run wrote over it
        ("1", "erc_report.json"): "gone",       # no longer on disk
        ("1", "nets.json"): "current",          # nothing has touched it since
    }
    assert out["unrecorded"] == []


def test_a_rewrite_in_the_same_second_at_the_same_size_is_not_the_same_file() -> None:
    ns_old, ns_new = 1_800_000_000_100_000_000, 1_800_000_000_600_000_000
    entry = lambda ns: {"path": "validation_report.json", "size": 9,  # noqa: E731
                        "modified": outputs.stamp(ns / 1e9), "mtime_ns": ns}
    old = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage7", "board": None, "exit_code": 0, "files": [entry(ns_old)]}])
    new = _man("2", "2027-01-01T00:00:00Z", [
        {"step": "stage7", "board": None, "exit_code": 0, "files": [entry(ns_new)]}])
    out = outputs.build({"validation_report.json": (9, ns_new / 1e9)}, [new, old], boards=[])
    states = {r["run_id"]: r["steps"][0]["files"][0]["state"] for r in out["runs"]}
    assert states == {"2": "current", "1": "replaced"}


def test_every_file_says_what_it_is() -> None:
    out = outputs.build({"drc_report.core.json": (1, T1)},
                        [_man("1", "2027-01-01T00:00:00Z", [
                            {"step": "stage7", "board": "core", "exit_code": 0,
                             "files": [_f("drc_report.core.json", 1, T1)]}])],
                        boards=["core"])
    (f,) = out["runs"][0]["steps"][0]["files"]
    assert f["title"] == "DRC report" and f["stage"] == "stage7" and f["board"] == "core"
    assert f["shown_in"] == "reports" and f["what"]


def test_files_from_before_manifests_are_listed_by_stage_not_dropped() -> None:
    on_disk = {"bom.json": (1, T1), "hdm.yaml": (2, T2), "mystery.bin": (3, T1),
               "proj_2026-11-10_183920Z.kicad_pcb": (4, T1)}
    out = outputs.build(on_disk, [], boards=[])
    assert out["runs"] == []
    assert [g["stage"] for g in out["unrecorded"]] == ["stage1", "stage5", "stage6", ""]
    unknown = out["unrecorded"][-1]["files"][0]
    assert unknown["path"] == "mystery.bin" and unknown["known"] is False


def test_only_the_newest_compile_of_each_board_is_listed_when_there_is_no_run() -> None:
    names = {
        "p_core_2026-11-10_100000Z.kicad_pcb": 10, "p_core_2026-11-10_100000Z.kicad_sch": 10,
        "p_core_2026-11-11_100000Z.kicad_pcb": 20, "p_core_2026-11-11_100000Z.kicad_sch": 20,
        "p_sb-ant_2026-11-09_100000Z.kicad_pcb": 5, "emitter_report.core.json": 1,
    }
    out = outputs.build({n: (s, T1) for n, s in names.items()}, [], boards=["core", "sb-ant"])
    (group,) = out["unrecorded"]
    assert sorted(f["path"] for f in group["files"]) == [
        "emitter_report.core.json",
        "p_core_2026-11-11_100000Z.kicad_pcb", "p_core_2026-11-11_100000Z.kicad_sch",
        "p_sb-ant_2026-11-09_100000Z.kicad_pcb",      # another board's newest is its own
    ]
    assert group["older"] == {"count": 2, "bytes": 20}


def test_working_files_are_counted_not_listed() -> None:
    on_disk = {"review/spice.json": (10, T1), "review/spice_work/a.cir": (100, T1),
               "review/spice_work/a.log": (200, T1), "autoroute/x.dsn": (50, T1)}
    man = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage8", "board": None, "exit_code": 0, "files": [
            _f("review/spice.json", 10, T1), _f("review/spice_work/a.cir", 100, T1),
            _f("review/spice_work/a.log", 200, T1)]}])
    out = outputs.build(on_disk, [man], boards=[])
    (step,) = out["runs"][0]["steps"]
    assert [f["path"] for f in step["files"]] == ["review/spice.json"]
    assert step["work"] == {"count": 2, "bytes": 300}
    # The router's file was in no manifest: counted under its stage.
    (group,) = out["unrecorded"]
    assert group["stage"] == "stage6a" and group["files"] == []
    assert group["work"] == {"count": 1, "bytes": 50}
    assert group["older"] == {"count": 0, "bytes": 0}


def test_a_board_sees_its_files_and_the_projects_but_not_another_boards() -> None:
    on_disk = {"bom.core.json": (1, T1), "bom.sb-ant.json": (1, T1),
               "crossboard.json": (1, T1), "gaps.json": (1, T1)}
    man = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage1", "board": "core", "exit_code": 0, "files": [_f("bom.core.json", 1, T1)]},
        # gaps.json carries no board in its name; the step that wrote it does.
        {"step": "stage3", "board": "sb-ant", "exit_code": 0,
         "files": [_f("bom.sb-ant.json", 1, T1), _f("gaps.json", 1, T1)]},
        {"step": "crossboard", "board": None, "exit_code": 0, "files": [_f("crossboard.json", 1, T1)]},
    ])
    out = outputs.build(on_disk, [man], boards=["core", "sb-ant"], board="core")
    paths = [f["path"] for s in out["runs"][0]["steps"] for f in s["files"]]
    assert paths == ["bom.core.json", "crossboard.json"]


def test_a_file_recorded_for_another_board_does_not_come_back_as_unrecorded() -> None:
    # Codex, PR #127. gaps.json has no board in its name; the step that wrote
    # it does. Viewing core must not list sb-ant's gaps as an earlier output.
    man = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage3", "board": "sb-ant", "exit_code": 0, "files": [_f("gaps.json", 1, T1)]}])
    out = outputs.build({"gaps.json": (1, T1)}, [man], boards=["core", "sb-ant"], board="core")
    assert out == {"runs": [], "unrecorded": []}
    # Its own board still sees it, in its run.
    own = outputs.build({"gaps.json": (1, T1)}, [man], boards=["core", "sb-ant"], board="sb-ant")
    assert own["runs"][0]["steps"][0]["files"][0]["path"] == "gaps.json"


def test_an_overwritten_file_carries_the_size_it_has_on_disk_now() -> None:
    # Opening it reads today's bytes, so the viewer's size limit must be
    # judged on today's size, not the one the old run left.
    old = _man("1", "2027-01-01T00:00:00Z", [
        {"step": "stage7", "board": None, "exit_code": 0, "files": [_f("drc_report.json", 10, T1)]}])
    (row,) = outputs.build({"drc_report.json": (5_000_000, T2)}, [old], boards=[])["runs"][0]["steps"][0]["files"]
    assert (row["state"], row["size"], row["disk_size"]) == ("replaced", 10, 5_000_000)


def test_the_apps_own_record_of_a_run_is_joined_by_id() -> None:
    man = _man("77", "2027-01-01T00:00:00Z", [
        {"step": "stage1", "board": None, "exit_code": 0, "files": [_f("bom.json", 1, T1)]}])
    out = outputs.build({"bom.json": (1, T1)}, [man], boards=[],
                        app_runs={"77": {"kind": "pipeline stage0→stage8", "status": "done",
                                         "by": "a@example.com"}})
    run = out["runs"][0]
    assert (run["kind"], run["status"], run["by"]) == ("pipeline stage0→stage8", "done", "a@example.com")


def test_other_tools_folders_never_appear() -> None:
    out = outputs.build({".history/.git/index": (1, T1), "archive/old.kicad_pcb": (1, T1),
                         "runs/1.json": (1, T1), "bom.json": (1, T1)}, [], boards=[])
    assert [f["path"] for g in out["unrecorded"] for f in g["files"]] == ["bom.json"]


def test_the_run_id_reaches_a_run_in_a_workspace() -> None:
    # A workspace run gets only allowlisted variables. Without this one the
    # pipeline names the manifest for the clock, and the app cannot join it
    # to its own row for the run.
    assert runpath.run_env({"BLPL_RUN_ID": "42", "SECRET": "x"}) == {"BLPL_RUN_ID": "42"}
