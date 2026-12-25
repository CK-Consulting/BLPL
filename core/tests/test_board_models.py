"""The populated board as a STEP file, and which parts have no body in it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from blpl.core import board_models
from blpl.emitter import sexpr

q = sexpr.quote


def _fp(ref: str, name: str, *, model: str | None = None, attrs: tuple[str, ...] = ("smd",)) -> list:
    node = ["footprint", q(name), ["layer", q("F.Cu")],
            ["property", q("Reference"), q(ref)], ["property", q("Value"), q("v")],
            ["attr", *attrs]]
    if model:
        node.append(["model", q(model), ["offset", ["xyz", "0", "0", "0"]]])
    return node


def _board(tmp_path: Path, *footprints: list) -> Path:
    # Built as nodes and written by the emitter's own writer: a board file is
    # never typed out by hand in this repository.
    pcb = tmp_path / "kicad" / "b.kicad_pcb"
    pcb.parent.mkdir(parents=True)
    pcb.write_text(sexpr.dump_top(["kicad_pcb", ["version", "20240108"], *footprints]))
    return pcb


@pytest.fixture()
def models(tmp_path: Path) -> Path:
    d = tmp_path / "3dmodels"
    (d / "Capacitor_SMD.3dshapes").mkdir(parents=True)
    (d / "Capacitor_SMD.3dshapes" / "C_0402.step").write_text("ISO-10303-21;")
    return d


def test_each_part_is_ok_missing_without_a_model_or_needs_none(tmp_path: Path, models: Path) -> None:
    pcb = _board(
        tmp_path,
        _fp("C1", "Capacitor_SMD:C_0402", model="${KICAD10_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402.step"),
        # A VRML name whose STEP twin exists: kicad-cli substitutes it.
        _fp("C2", "Capacitor_SMD:C_0402", model="${KICAD9_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402.wrl"),
        _fp("U3", "v:MAXM10", model="MAX-M10M-20B.stp"),                     # bare name, not there
        _fp("U1", "v:XIAO", model="${AMZPATH}/3dmodels/XIAO.step"),           # someone else's variable
        _fp("U2", "Seeed:Wio-LR2021_V1"),                                    # a part with no model
        _fp("FID1", "Fiducial:Fiducial_1mm", attrs=("smd", "exclude_from_bom")),
        _fp("H1", "MountingHole:M3", attrs=("board_only", "exclude_from_pos_files")),
        _fp("R9", "Resistor_SMD:R_0402", attrs=("smd", "dnp")),
        # Unpopulated parts that name a model, one there and one not: the
        # export leaves both out, so neither is a body or a missing one.
        _fp("R10", "Resistor_SMD:R_0402", attrs=("smd", "dnp"), model="nowhere.step"),
        _fp("C11", "Capacitor_SMD:C_0402", attrs=("smd", "dnp"),
            model="${KICAD10_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402.step"),
    )
    report = board_models.audit(pcb, models=str(models))
    state = {p["ref"]: p["state"] for p in report["parts"]}
    assert state == {
        "C1": "ok", "C2": "ok", "U3": "missing_file", "U1": "missing_file", "U2": "no_model",
        "FID1": "none_needed", "H1": "none_needed", "R9": "none_needed",
        "R10": "none_needed", "C11": "none_needed",
    }
    assert report["summary"] == {"parts": 10, "ok": 2, "missing_file": 2, "no_model": 1, "none_needed": 5}


def test_a_model_beside_the_board_resolves_by_project_variable_or_relative_path(tmp_path: Path) -> None:
    pcb = _board(tmp_path, _fp("U1", "v:BM20BC", model="${KIPRJMOD}/libs/3dmodels/BM20BC.step"),
                 _fp("BT1", "v:K206", model="206.stp"))
    assert {p["state"] for p in board_models.audit(pcb)["parts"]} == {"missing_file"}
    (pcb.parent / "libs" / "3dmodels").mkdir(parents=True)
    (pcb.parent / "libs" / "3dmodels" / "BM20BC.step").write_text("x")
    (pcb.parent / "206.stp").write_text("x")
    assert {p["state"] for p in board_models.audit(pcb)["parts"]} == {"ok"}


def _fake_cli(monkeypatch, *, stderr: str = "", rc: int = 0, write: bool = True):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if write:
            Path(cmd[cmd.index("--output") + 1]).write_text("ISO-10303-21;")
        return subprocess.CompletedProcess(cmd, rc, stdout="", stderr=stderr)

    monkeypatch.setattr(board_models.shutil, "which", lambda _: "/usr/bin/kicad-cli")
    monkeypatch.setattr(board_models.subprocess, "run", run)
    return calls


def test_the_export_reports_what_kicad_left_out_of_a_file_it_called_a_success(
    tmp_path: Path, models: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # kicad-cli exits 0 and writes the STEP without the parts it could not
    # find. Its stderr is the only record, and it outranks our own reading.
    pcb = _board(tmp_path, _fp("C1", "Capacitor_SMD:C_0402",
                               model="${KICAD10_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402.step"))
    calls = _fake_cli(monkeypatch, stderr=(
        "Could not add 3D model for C1.\nFile not found: ${KICAD10_3DMODEL_DIR}/x.step\n"
        "Could not add 3D model for BT_POS.\n"      # sometimes with no reason line
        "STEP file created.\n"))
    report = board_models.run(pcb, tmp_path / "out" / "b.step", models=str(models))
    assert report["export"]["ok"] and report["export"]["left_out"] == [
        {"ref": "C1", "model": "${KICAD10_3DMODEL_DIR}/x.step"}, {"ref": "BT_POS", "model": None}]
    assert report["parts"][0]["state"] == "missing_file"
    assert report["ok"] is False and report["summary"]["ok"] == 0
    assert f"--define-var=KICAD10_3DMODEL_DIR={models}" in calls[0]
    assert "--subst-models" in calls[0] and "--no-dnp" in calls[0]


def test_the_copper_silkscreen_and_mask_are_drawn_only_when_asked_for(
    tmp_path: Path, monkeypatch
) -> None:
    # The plain file is the enclosure's: a body with parts on it. The copper
    # options multiply the export's time and size, so they are never implied.
    pcb = _board(tmp_path)
    calls = _fake_cli(monkeypatch)
    detail = {"--include-tracks", "--include-pads", "--include-zones",
              "--include-inner-copper", "--include-silkscreen", "--include-soldermask"}
    assert board_models.export_step(pcb, tmp_path / "plain.step")["ok"]
    assert not detail & set(calls[0])
    assert board_models.export_step(pcb, tmp_path / "detailed.step", detailed=True)["ok"]
    assert detail <= set(calls[1])
    # The parts and the origin are asked for the same way in both.
    assert "--subst-models" in calls[1] and "--no-dnp" in calls[1]


def test_a_success_exit_with_no_file_is_not_an_export(tmp_path: Path, monkeypatch) -> None:
    pcb = _board(tmp_path)
    _fake_cli(monkeypatch, write=False)
    export = board_models.export_step(pcb, tmp_path / "b.step")
    assert export["ok"] is False and export["step"] is None and export["reason"]


def test_without_kicad_the_export_is_skipped_and_says_so(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(board_models.shutil, "which", lambda _: None)
    export = board_models.export_step(_board(tmp_path), tmp_path / "b.step")
    assert export["skipped"] is True and "kicad-cli" in export["reason"]


def test_the_review_carries_the_file_the_counts_and_the_parts_left_out(
    tmp_path: Path, models: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from blpl.core import stage8_review

    monkeypatch.setenv("KICAD10_3DMODEL_DIR", str(models))
    pcb = _board(
        tmp_path,
        _fp("C1", "Capacitor_SMD:C_0402", model="${KICAD10_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0402.step"),
        _fp("U2", "Seeed:Wio-LR2021_V1"),
        _fp("FID1", "Fiducial:Fiducial_1mm", attrs=("smd", "exclude_from_bom")),
    )
    _fake_cli(monkeypatch)
    block = stage8_review.models_block(pcb, tmp_path / "board_3d.step", tmp_path / "models_report.json")
    assert block["step"] == "board_3d.step" and block["ok"] is False
    assert block["summary"] == {"parts": 3, "ok": 1, "missing_file": 0, "no_model": 1, "none_needed": 1}
    assert block["without_a_body"] == [
        {"ref": "U2", "footprint": "Seeed:Wio-LR2021_V1", "state": "no_model", "model": None}]
    # The full part-by-part record is on disk beside it.
    assert len(json.loads((tmp_path / "models_report.json").read_text())["parts"]) == 3

    text = "\n".join(stage8_review._models_markdown(block))
    assert "1 of 2 parts with a body" in text and "**U2**" in text

    assert stage8_review.models_block(None, tmp_path / "x.step", tmp_path / "x.json")["skipped"] is True


# --- assigning a model to a part in project.yaml ------------------------------


def _parts(**mpn_by_ref):
    return {ref: {"footprint": "", "value": ref, "mpn": mpn} for ref, mpn in mpn_by_ref.items()}


def test_a_model_is_assigned_by_part_number_and_a_reference_wins(tmp_path: Path) -> None:
    from blpl.core import stage5_emit_yaml_hdm as s5

    lib = tmp_path / "libraries" / "3dmodels" / "Keystone.3dshapes"
    lib.mkdir(parents=True)
    (lib / "206.step").write_text("x")
    (lib / "206-flipped.step").write_text("x")
    comps = _parts(BT_POS="206", BT_NEG="206", R1="RC0402")
    s5._apply_models(comps, {"models": {
        "by_part": {"206": {"file": "libraries/3dmodels/Keystone.3dshapes/206.step", "rotate": [0, 0, 90]}},
        "by_ref": {"BT_NEG": {"file": "libraries/3dmodels/Keystone.3dshapes/206-flipped.step",
                              "offset": [0, 0, 1.6]}},
    }}, tmp_path)
    assert comps["BT_POS"]["model"] == {
        "file": "libraries/3dmodels/Keystone.3dshapes/206.step",
        "offset": [0.0, 0.0, 0.0], "rotate": [0.0, 0.0, 90.0], "scale": [1.0, 1.0, 1.0]}
    assert comps["BT_NEG"]["model"]["file"].endswith("206-flipped.step")
    assert comps["BT_NEG"]["model"]["offset"] == [0.0, 0.0, 1.6]
    assert "model" not in comps["R1"]


@pytest.mark.parametrize("models, message", [
    ({"by_ref": {"U9": {"file": "a.step"}}}, "not a part on this board"),
    ({"by_part": {"NOPE": {"file": "a.step"}}}, "no part on this board has"),
    ({"by_ref": {"U1": {"file": "libraries/3dmodels/gone.step"}}}, "not in the project"),
    ({"by_ref": {"U1": {"file": "../elsewhere/a.step"}}}, "inside the project"),
    ({"by_ref": {"U1": {"file": "/etc/a.step"}}}, "inside the project"),
])
def test_an_assignment_that_would_not_apply_is_refused_not_skipped(tmp_path, models, message) -> None:
    from blpl.core import stage5_emit_yaml_hdm as s5

    (tmp_path / "a.step").write_text("x")
    with pytest.raises(s5.InvalidProjectConfigError, match=message):
        s5._apply_models(_parts(U1="BM20BC"), {"models": models}, tmp_path)


def test_the_board_footprint_carries_the_assigned_model_in_place_of_its_own(tmp_path: Path) -> None:
    from blpl.emitter import pcb

    fp = _fp("U3", "v:MAXM10", model="MAX-M10M-20B.stp")
    pcb._set_model(fp, {"file": "libraries/3dmodels/ublox.3dshapes/MAX-M10M.step",
                        "offset": [0, 0, 0.5], "rotate": [0, 0, 180], "scale": [1, 1, 1]})
    (model,) = [c for c in fp if c[0] == "model"]
    assert sexpr.unquote(model[1]) == "${KIPRJMOD}/../libraries/3dmodels/ublox.3dshapes/MAX-M10M.step"
    assert sexpr.find(model, "offset") == ["offset", ["xyz", "0", "0", "0.5"]]
    assert sexpr.find(model, "rotate") == ["rotate", ["xyz", "0", "0", "180"]]
    # It survives the writer and reads back as one balanced node.
    back = sexpr.parse(sexpr.dump_top(["kicad_pcb", fp]))
    assert len(sexpr.find_all(back[1], "model")) == 1

    # And the audit finds it from the board's folder, in .pipeline/ or kicad/.
    lib = tmp_path / "libraries" / "3dmodels" / "ublox.3dshapes"
    lib.mkdir(parents=True)
    (lib / "MAX-M10M.step").write_text("x")
    pcb_file = tmp_path / ".pipeline" / "b.kicad_pcb"
    pcb_file.parent.mkdir()
    pcb_file.write_text(sexpr.dump_top(["kicad_pcb", ["version", "20240108"], fp]))
    assert board_models.audit(pcb_file)["parts"][0]["state"] == "ok"

    untouched = _fp("C1", "Capacitor_SMD:C_0402", model="keep.step")
    pcb._set_model(untouched, None)
    assert sexpr.unquote(sexpr.find(untouched, "model")[1]) == "keep.step"


def test_the_schema_takes_a_model_and_refuses_one_with_no_file() -> None:
    import jsonschema

    from blpl.core import schema

    def cfg(models):
        return {"project": {"name": "p", "dimensions": [10, 10]}, "models": models}

    schema.validate("project_config",
                    cfg({"by_part": {"206": {"file": "a.step", "rotate": [0, 0, 90]}}}))
    for bad in ({"by_ref": {"U1": {"offset": [0, 0, 0]}}},                    # no file
                {"by_ref": {"U1": {"file": "a.step", "offset": [0, 0]}}},      # two numbers
                {"by_name": {"U1": {"file": "a.step"}}}):                      # unknown key
        with pytest.raises(jsonschema.ValidationError):
            schema.validate("project_config", cfg(bad))
