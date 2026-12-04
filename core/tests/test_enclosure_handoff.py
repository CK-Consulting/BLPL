"""What an enclosure has to respect about a board, as one small file."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from blpl.core import enclosure_handoff as eh
from blpl.emitter import sexpr

q = sexpr.quote


def _hdm() -> dict:
    def part(value, fp, x, y, rot=0.0, side="top", **extra):
        return {"value": value, "footprint": fp,
                "placement": {"x": x, "y": y, "rot": rot, "side": side}, **extra}

    return {
        "project": {"name": "tag", "dimensions": [60, 40], "stackup": {"thickness": 1.0}},
        "board_geometry": {
            "outline": {"polygon": [[0, 0], [60, 0], [60, 40], [0, 40]]},
            "features": [
                {"kind": "keepout", "name": "U1 antenna area, no copper", "anchor": "U1",
                 "polygon": [[10, 0], [20, 0], [20, 6], [10, 6]],
                 "layers": ["*.Cu"], "forbid": ["tracks", "vias", "copperpour"]},
            ],
        },
        "components": {
            "U1": part("BM20BC", "v:Fanstel_BM20BC", 15, 12, 90, mpn="BM20BC"),
            "J_USB": part("USB-C", "Connector_USB:USB_C", 58, 20, 270),
            "H1": part("MountingHole_3.2mm", "MountingHole:MountingHole_3.2mm_M3", 4, 4,
                       assembly="footprint_only"),
            "ANT_LR": part("2450AT18", "RF_Antenna:Johanson", 30, 2),
            "BT_POS": part("206", "v:KEYSTONE_206", 50, 35, 180, mpn="206"),
            "SW1": part("Reset", "Button_Switch_SMD:SW", 40, 38, side="bottom"),
            "TP1": part("TP_VBAT", "TestPoint:TestPoint_Pad_1.5x1.5mm", 8, 30, side="bottom"),
            "R1": part("10k", "Resistor_SMD:R_0402", 22, 22),
            "C99": {"value": "100n", "footprint": "Capacitor_SMD:C_0402"},      # not placed
        },
    }


def _pcb(tmp_path: Path) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(sexpr.dump_top(["kicad_pcb", ["version", "20240108"],
        ["footprint", q("MountingHole:MountingHole_3.2mm_M3"), ["property", q("Reference"), q("H1")],
         ["pad", q(""), "np_thru_hole", "circle", ["at", "0", "0"], ["size", "3.2", "3.2"],
          ["drill", "3.2"]]],
        ["footprint", q("Connector_USB:USB_C"), ["property", q("Reference"), q("J_USB")],
         ["pad", q("S1"), "thru_hole", "oval", ["drill", "oval", "0.6", "1.7"]],
         ["pad", q("A1"), "smd", "rect"]],
    ]))
    return pcb


def test_each_thing_an_enclosure_cares_about_is_named_for_what_it_is(tmp_path: Path) -> None:
    mech = eh.build(_hdm(), board="core", pcb_path=_pcb(tmp_path),
                    models={"parts": [{"ref": "U1", "state": "no_model"},
                                      {"ref": "J_USB", "state": "ok"}]})
    refs = lambda key: [p["ref"] for p in mech[key]]  # noqa: E731
    assert refs("mounting_holes") == ["H1"] and mech["mounting_holes"][0]["hole_diameter"] == 3.2
    assert refs("connectors") == ["J_USB"] and refs("antennas") == ["ANT_LR"]
    assert refs("battery_contacts") == ["BT_POS"] and refs("switches") == ["SW1"]
    assert refs("test_points") == ["TP1"]
    # Every placed part is listed once; one with no position is not.
    assert [p["ref"] for p in mech["parts"]] == sorted(
        ["U1", "J_USB", "H1", "ANT_LR", "BT_POS", "SW1", "TP1", "R1"])

    usb = mech["connectors"][0]
    assert (usb["x"], usb["y"], usb["rotation"], usb["side"]) == (58.0, 20.0, 270.0, "top")
    assert usb["rotation_on_board"] == 270.0
    # A bottom-side part is flipped: the board has it at 180 - rot.
    tp = mech["test_points"][0]
    assert (tp["side"], tp["rotation"], tp["rotation_on_board"]) == ("bottom", 0.0, 180.0)
    assert "180 - rotation" in mech["coordinates"]["rotation"]
    # Whether its body is in the STEP, so nothing is cleared around nothing.
    assert usb["in_step"] is True
    assert next(p for p in mech["parts"] if p["ref"] == "U1")["in_step"] is False
    assert "in_step" not in next(p for p in mech["parts"] if p["ref"] == "R1")

    assert mech["board"] == {"thickness": 1.0, "outline": [[0, 0], [60, 0], [60, 40], [0, 40]],
                             "bounding_box": {"x": [0, 60], "y": [0, 40]}, "cutouts": []}
    (keepout,) = mech["keepouts"]
    assert keepout["around"] == "U1" and "copperpour" in keepout["forbids"]
    # The one thing that will be got wrong if it is not said.
    assert "(x, -y)" in mech["coordinates"]["in_the_step_file"]
    assert mech["units"] == "mm" and mech["board"] is not None and mech["project"] == "tag"


def test_the_zip_holds_the_step_the_description_and_how_they_line_up(tmp_path: Path) -> None:
    mech = eh.build(_hdm(), models={"parts": [{"ref": "U1", "state": "missing_file"}]})
    step = tmp_path / "board_3d.step"
    step.write_text("ISO-10303-21;")
    out = eh.bundle(mech, step, tmp_path / "out" / "handoff.zip")
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["READ-ME.txt", "board.step", "mech.json"]
        readme = z.read("READ-ME.txt").decode()
        assert json.loads(z.read("mech.json"))["schema_version"] == 1
    assert "(x, -y)" in readme and "NOT in the STEP" in readme and "U1" in readme

    # Without a STEP it still stands alone, and says so.
    out = eh.bundle(mech, None, tmp_path / "out" / "no-step.zip")
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["READ-ME.txt", "mech.json"]
        assert "No STEP file" in z.read("READ-ME.txt").decode()


def test_stage8_writes_both_files_and_says_what_is_in_them(tmp_path: Path) -> None:
    from blpl.core import stage8_review

    block = stage8_review.handoff_block(
        _hdm(), "core", _pcb(tmp_path), tmp_path / "board_3d.core.step",
        tmp_path / "models_report.core.json", tmp_path / "mech.core.json",
        tmp_path / "enclosure_handoff.core.zip")
    assert block["mech"] == "mech.core.json" and block["zip"] == "enclosure_handoff.core.zip"
    assert block["counts"] == {"mounting_holes": 1, "connectors": 1, "antennas": 1,
                               "keepouts": 1, "parts": 8}
    assert json.loads((tmp_path / "mech.core.json").read_text())["board"]["thickness"] == 1.0

    empty = stage8_review.handoff_block({}, None, None, tmp_path / "x.step", tmp_path / "x.json",
                                        tmp_path / "m.json", tmp_path / "h.zip")
    assert empty["skipped"] is True and "stage5" in empty["reason"]


def test_the_step_is_exported_from_the_designs_own_origin(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    from blpl.core import board_models

    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        Path(cmd[cmd.index("--output") + 1]).write_text("ISO-10303-21;")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(board_models.shutil, "which", lambda _: "/usr/bin/kicad-cli")
    monkeypatch.setattr(board_models.subprocess, "run", run)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(sexpr.dump_top(["kicad_pcb", ["version", "20240108"]]))
    board_models.export_step(pcb, tmp_path / "b.step", origin=(12.5, 12.5))
    assert "--user-origin=12.5x12.5mm" in calls[0]
    board_models.export_step(pcb, tmp_path / "b.step")
    assert not [a for a in calls[1] if a.startswith("--user-origin")]


def test_a_step_left_by_an_earlier_run_is_not_bundled_when_this_export_failed(tmp_path: Path) -> None:
    from blpl.core import stage8_review

    stale = tmp_path / "board_3d.step"
    stale.write_text("ISO-10303-21; an older board")
    report = tmp_path / "models_report.json"
    report.write_text(json.dumps({"parts": [], "export": {"ok": False, "reason": "kicad-cli exited 1"}}))
    block = stage8_review.handoff_block(_hdm(), None, _pcb(tmp_path), stale, report,
                                        tmp_path / "mech.json", tmp_path / "h.zip")
    with zipfile.ZipFile(tmp_path / block["zip"]) as z:
        assert sorted(z.namelist()) == ["READ-ME.txt", "mech.json"]

    report.write_text(json.dumps({"parts": [], "export": {"ok": True}}))
    stage8_review.handoff_block(_hdm(), None, _pcb(tmp_path), stale, report,
                                tmp_path / "mech.json", tmp_path / "h.zip")
    with zipfile.ZipFile(tmp_path / "h.zip") as z:
        assert "board.step" in z.namelist()


def test_a_failed_export_removes_the_file_an_earlier_run_left(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    from blpl.core import board_models

    monkeypatch.setattr(board_models.shutil, "which", lambda _: "/usr/bin/kicad-cli")
    monkeypatch.setattr(board_models.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom"))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(sexpr.dump_top(["kicad_pcb", ["version", "20240108"]]))
    out = tmp_path / "board_3d.step"
    out.write_text("ISO-10303-21; an older board")
    assert board_models.export_step(pcb, out)["ok"] is False
    assert not out.exists()
