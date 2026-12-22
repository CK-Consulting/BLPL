"""Stage 7 applies project.yaml review.accept to ERC and DRC violations.

ERC and DRC fail on any violation, warnings included, so a finding that is true
and intended failed Stage 7 on every run. The case that forced this was
ear-tag-bm20: two pin_to_pin warnings, each a PWR_FLAG the emitter adds meeting
a bidirectional pin tied to that rail on purpose (an IMU's SDO strapped to GND,
a GPIO powering a GNSS backup pin). The reports below are shaped like that one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blpl.core import stage7_validate as s7


def _pin_to_pin(ref: str, pin: str, flag: str) -> dict:
    return {
        "description": "Pins of type Bidirectional and Power output are connected",
        "items": [
            {"description": f"Symbol {ref} Pin {pin} [SDO, Bidirectional, Line]"},
            {"description": f"Symbol {flag} Pin 1 [Power output, Line]"},
        ],
        "severity": "warning",
        "type": "pin_to_pin",
    }


EAR_TAG_ERC = {"sheets": [{"path": "/", "violations": [
    _pin_to_pin("U1", "E7", "#FLG02"),
    _pin_to_pin("U6", "1", "#FLG01"),
]}]}

BOTH = [
    {"rule": "erc:pin_to_pin", "parts": ["U6"], "reason": "BMI323 SDO strapped to GND for its address."},
    {"rule": "erc:pin_to_pin", "parts": ["U1"], "reason": "nRF GPIO powers the GNSS V_BCKP pin."},
]


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    (proj / "x.kicad_sch").write_text("(kicad_sch)")
    (proj / "x.kicad_pcb").write_text("(kicad_pcb)")
    return proj


@pytest.fixture()
def fake_cli(monkeypatch):
    """kicad-cli stood in for: writes the given report and exits as it would."""
    reports: dict[str, dict] = {}

    def _runner(kind: str):
        def run(_path: Path, output_json: Path) -> dict:
            data = reports[kind]
            output_json.write_text(json.dumps(data))
            n = (s7.erc_violation_count(data) if kind == "erc" else
                 len(data.get("violations") or []) + len(data.get("unconnected_items") or []))
            return {"ok": n == 0, "skipped": False, "exit_code": 5 if n else 0,
                    "violation_count": len(data.get("violations") or []) if kind == "drc"
                    else n, "report_json": str(output_json)}
        return run

    monkeypatch.setattr(s7, "_run_erc", _runner("erc"))
    monkeypatch.setattr(s7, "_run_drc", _runner("drc"))
    reports["drc"] = {"violations": [], "unconnected_items": [], "schematic_parity": []}
    return reports


def _run(proj: Path, accept: list[dict] | None) -> dict:
    cfg = {"review": {"accept": accept}} if accept is not None else None
    return s7.run(proj, sch_path=proj / "x.kicad_sch", pcb_path=proj / "x.kicad_pcb",
                  project_config=cfg)


def test_without_accept_entries_the_warnings_still_fail(tmp_path, fake_cli):
    fake_cli["erc"] = EAR_TAG_ERC
    proj = _project(tmp_path)
    for cfg in (None, []):
        report = _run(proj, cfg)
        assert report["erc"]["ok"] is False
        assert "accepted" not in report["erc"]
        assert report["ok"] is False


def test_accepted_erc_warnings_no_longer_fail_and_stay_on_record(tmp_path, fake_cli):
    fake_cli["erc"] = EAR_TAG_ERC
    proj = _project(tmp_path)
    report = _run(proj, BOTH)

    erc = report["erc"]
    assert erc["ok"] is True
    assert erc["violation_count"] == 2, "what kicad-cli found is still what is reported"
    assert erc["accepted_count"] == 2
    reasons = {tuple(a["components"]): a["accepted_reason"] for a in erc["accepted"]}
    assert reasons == {("U1",): BOTH[1]["reason"], ("U6",): BOTH[0]["reason"]}
    assert all(a["rule_id"] == "erc:pin_to_pin" for a in erc["accepted"])
    # The violation itself is kept whole, items and all.
    assert erc["accepted"][0]["items"][1]["description"].startswith("Symbol #FLG")

    written = json.loads((proj / ".pipeline" / "validation_report.json").read_text())
    assert written["erc"]["accepted_count"] == 2
    assert written["ok"] is True


def test_an_unmatched_violation_still_fails(tmp_path, fake_cli):
    fake_cli["erc"] = EAR_TAG_ERC
    report = _run(_project(tmp_path), BOTH[:1])
    assert report["erc"]["ok"] is False
    assert report["erc"]["accepted_count"] == 1
    assert report["erc"]["accepted"][0]["components"] == ["U6"]


def test_generated_flag_refs_are_never_required(tmp_path, fake_cli):
    # #FLG numbering moves between runs: listing U6 alone has to be enough,
    # whichever flag it met this time.
    fake_cli["erc"] = {"sheets": [{"violations": [_pin_to_pin("U6", "1", "#FLG07")]}]}
    report = _run(_project(tmp_path), BOTH[:1])
    assert report["erc"]["ok"] is True


def test_parts_must_cover_every_real_part_the_violation_names(tmp_path, fake_cli):
    two_parts = {
        "description": "Pins of type Output and Output are connected",
        "items": [{"description": "Symbol U2 Pin 3 [OUT, Output, Line]"},
                  {"description": "Symbol U3 Pin 4 [OUT, Output, Line]"}],
        "severity": "error", "type": "pin_to_pin",
    }
    fake_cli["erc"] = {"sheets": [{"violations": [two_parts]}]}
    proj = _project(tmp_path)

    only_u2 = [{"rule": "erc:pin_to_pin", "parts": ["U2"], "reason": "Not enough on its own."}]
    assert _run(proj, only_u2)["erc"]["ok"] is False

    superset = [{"rule": "erc:*", "parts": ["U2", "U3", "U9"], "reason": "Open-drain in practice."}]
    assert _run(proj, superset)["erc"]["ok"] is True


def test_a_wrong_rule_or_part_covers_nothing(tmp_path, fake_cli):
    fake_cli["erc"] = EAR_TAG_ERC
    proj = _project(tmp_path)
    assert "accepted" not in _run(proj, [{"rule": "erc:pin_not_connected", "reason": "Different rule."}])["erc"]
    assert "accepted" not in _run(proj, [{"rule": "erc:pin_to_pin", "parts": ["U9"], "reason": "Other part."}])["erc"]


def test_entries_for_other_stages_never_waive_erc(tmp_path, fake_cli):
    # A bare "*" written for Stage 8 must not quietly pass the schematic.
    fake_cli["erc"] = EAR_TAG_ERC
    report = _run(_project(tmp_path), [{"rule": "*", "reason": "Stage 8 noise for now."}])
    assert report["erc"]["ok"] is False
    assert "accepted" not in report["erc"]


def test_drc_violations_match_on_footprints_and_nets(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = {"violations": [{
        "description": "Clearance violation",
        "items": [{"description": "Pad 1 [GND] of C3 on F.Cu"},
                  {"description": "Track [VDD_3V3] on F.Cu, length 1.0 mm"}],
        "severity": "error", "type": "clearance",
    }], "unconnected_items": [], "schematic_parity": []}
    proj = _project(tmp_path)

    report = _run(proj, [{"rule": "drc:clearance", "parts": ["C3"], "nets": ["GND", "VDD_3V3"],
                          "reason": "Fab confirmed the tighter clearance."}])
    assert report["drc"]["ok"] is True
    assert report["drc"]["accepted"][0]["nets"] == ["GND", "VDD_3V3"]

    report = _run(proj, [{"rule": "drc:clearance", "nets": ["GND"], "reason": "Only one of the two nets."}])
    assert report["drc"]["ok"] is False


def test_unconnected_items_are_never_waived(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = {"violations": [{
        "description": "Track has unconnected end",
        "items": [{"description": "Track [VDD_3V3] on B.Cu, length 1.4 mm"}],
        "severity": "warning", "type": "track_dangling",
    }], "unconnected_items": [{
        "description": "Missing connection between items",
        "items": [{"description": "Pad A2 [VDD_3V3] of U5 on F.Cu"}],
        "severity": "error", "type": "unconnected_items",
    }], "schematic_parity": []}
    report = _run(_project(tmp_path), [{"rule": "drc:*", "reason": "Trying to waive everything."}])

    drc = report["drc"]
    assert drc["accepted_count"] == 1, "the dangling track is waivable"
    assert all(a["type"] != "unconnected_items" for a in drc["accepted"])
    assert drc["ok"] is False, "an open connection keeps failing the check"


def test_a_failed_run_is_not_turned_into_a_pass(tmp_path, monkeypatch):
    # A report on disk beside an exit code that is not "violations found" is
    # not a pass, however many of its findings are accepted.
    proj = _project(tmp_path)
    out = proj / ".pipeline" / "erc_report.json"

    def run_erc(_p, output_json):
        output_json.write_text(json.dumps(EAR_TAG_ERC))
        return {"ok": False, "skipped": False, "exit_code": 3, "violation_count": 2}

    monkeypatch.setattr(s7, "_run_erc", run_erc)
    report = s7.run(proj, sch_path=proj / "x.kicad_sch", project_config={"review": {"accept": BOTH}})
    assert out.exists()
    assert report["erc"]["ok"] is False


# DRC has a state between pass and fail. kicad-cli exits 5 for a warning as for
# an error, and that exit code was the verdict: the pouch-cell ear tag routed
# with no connection open and its run still failed, on a silk label clipped at
# the board edge and a via that joined nothing.

_SILK = {
    "description": "Silkscreen clipped by board edge",
    "items": [{"description": "Segment on Edge.Cuts"},
              {"description": "PCB text 'NFC' on F.Silkscreen"}],
    "severity": "warning", "type": "silk_edge_clearance",
}
_VIA = {
    "description": "Via is not connected or connected on only one layer",
    "items": [{"description": "Via [GND] on F.Cu - B.Cu"}],
    "severity": "warning", "type": "via_dangling",
}
_CLEARANCE = {
    "description": "Clearance violation",
    "items": [{"description": "Pad 1 [GND] of C3 on F.Cu"},
              {"description": "Track [VDD_3V3] on F.Cu, length 1.0 mm"}],
    "severity": "error", "type": "clearance",
}


def _drc(*violations, unconnected=()):
    return {"violations": list(violations), "unconnected_items": list(unconnected), "schematic_parity": []}


def test_drc_with_only_warnings_is_a_warning_and_does_not_fail(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = _drc(_SILK, _VIA)
    report = _run(_project(tmp_path), None)

    drc = report["drc"]
    assert (drc["state"], drc["ok"]) == ("warning", True)
    assert (drc["warning_count"], drc["error_count"]) == (2, 0)
    assert drc["violation_count"] == 2, "every finding is still counted"
    assert (report["state"], report["ok"]) == ("warning", True)


def test_one_drc_error_among_the_warnings_still_fails(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = _drc(_SILK, _CLEARANCE)
    report = _run(_project(tmp_path), None)

    drc = report["drc"]
    assert (drc["state"], drc["ok"]) == ("fail", False)
    assert (drc["warning_count"], drc["error_count"]) == (1, 1)
    assert (report["state"], report["ok"]) == ("fail", False)


def test_a_severity_that_cannot_be_read_counts_as_an_error(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    for severity in (None, "", "exclusion", "Error"):
        odd = {**_SILK}
        if severity is None:
            del odd["severity"]
        else:
            odd["severity"] = severity
        fake_cli["drc"] = _drc(odd)
        drc = _run(_project(tmp_path / str(severity)), None)["drc"]
        assert (drc["state"], drc["ok"], drc["error_count"]) == ("fail", False, 1), severity


def test_an_open_connection_fails_drc_whatever_else_is_a_warning(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = _drc(_SILK, unconnected=[{
        "description": "Missing connection between items",
        "items": [{"description": "Pad A2 [VDD_3V3] of U5 on F.Cu"}],
        "severity": "error", "type": "unconnected_items"}])
    drc = _run(_project(tmp_path), None)["drc"]
    assert (drc["state"], drc["ok"]) == ("fail", False)
    assert (drc["warning_count"], drc["error_count"]) == (1, 1)


def test_accepting_the_warnings_makes_drc_pass_and_accepting_the_error_leaves_a_warning(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = _drc(_SILK, _VIA)
    report = _run(_project(tmp_path / "a"), [
        {"rule": "drc:silk_edge_clearance", "reason": "Clipped beside its pads; still legible."},
        {"rule": "drc:via_dangling", "nets": ["GND"], "reason": "Left by the router; joins nothing."}])
    assert (report["drc"]["state"], report["drc"]["accepted_count"]) == ("pass", 2)
    assert (report["state"], report["ok"]) == ("pass", True)

    fake_cli["drc"] = _drc(_SILK, _CLEARANCE)
    drc = _run(_project(tmp_path / "b"), [
        {"rule": "drc:clearance", "parts": ["C3"], "reason": "Fab confirmed the tighter clearance."}])["drc"]
    assert (drc["state"], drc["ok"]) == ("warning", True)
    assert (drc["warning_count"], drc["error_count"], drc["accepted_count"]) == (1, 0, 1)


def test_an_erc_warning_still_fails(tmp_path, fake_cli):
    # Unchanged on purpose: only DRC has the middle state.
    fake_cli["erc"] = EAR_TAG_ERC
    report = _run(_project(tmp_path), None)
    assert (report["erc"]["state"], report["erc"]["ok"]) == ("fail", False)
    assert report["erc"]["warning_count"] == 2
    assert report["state"] == "fail"


def test_a_drc_run_that_went_wrong_is_not_a_warning(tmp_path, monkeypatch):
    proj = _project(tmp_path)

    def run_drc(_p, output_json):
        output_json.write_text(json.dumps(_drc(_SILK)))
        return {"ok": False, "skipped": False, "exit_code": 3, "violation_count": 1}

    monkeypatch.setattr(s7, "_run_drc", run_drc)
    drc = s7.run(proj, pcb_path=proj / "x.kicad_pcb")["drc"]
    assert (drc["state"], drc["ok"]) == ("fail", False)


def test_who_accepted_a_finding_and_when_travel_with_it(tmp_path, fake_cli):
    fake_cli["erc"] = {"sheets": []}
    fake_cli["drc"] = _drc(_SILK, _CLEARANCE)
    drc = _run(_project(tmp_path), [
        {"rule": "drc:silk_edge_clearance", "reason": "Clipped beside its pads; still legible.",
         "accepted_by": "sam@example.com", "accepted_on": "2026-12-22"},
        {"rule": "drc:clearance", "parts": ["C3"], "reason": "Fab confirmed the tighter clearance.",
         "accepted_by": "sam@example.com", "accepted_on": "2026-12-22",
         "assessment": "0.09 mm against a 0.1 mm rule on one pad pair; the fab builds to 0.09."}])["drc"]

    by_type = {a["type"]: a for a in drc["accepted"]}
    silk, clearance = by_type["silk_edge_clearance"], by_type["clearance"]
    assert (silk["accepted_by"], silk["accepted_on"]) == ("sam@example.com", "2026-12-22")
    assert "assessment" not in silk
    assert clearance["assessment"].startswith("0.09 mm")
    assert clearance["severity"] == "error", "the record says an error was accepted"


def test_the_schema_takes_the_record_of_an_acceptance():
    from blpl.core import schema

    base = {"project": {"name": "p", "dimensions": [10, 10]}}
    entry = {"rule": "drc:clearance", "reason": "Fab confirmed the tighter clearance.",
             "accepted_by": "sam@example.com", "accepted_on": "2026-12-22", "assessment": "Weighed."}
    schema.validate("project_config", {**base, "review": {"accept": [entry]}})
    with pytest.raises(Exception):
        schema.validate("project_config", {**base, "review": {"accept": [{**entry, "accepted_on": "yesterday"}]}})


def test_the_documented_example_is_a_file_the_schema_takes():
    # YAML reads a bare 2026-12-22 as a date, and the schema wants text: the
    # example in accept.py is quoted so that copying it gives a valid file.
    import re
    import yaml
    from blpl.core import accept, schema

    block = accept.__doc__.split("what was weighed::")[1].split("The date is quoted")[0]
    review = yaml.safe_load(re.sub(r"(?m)^    ", "", block))["review"]
    assert all(isinstance(e["accepted_on"], str) for e in review["accept"])
    schema.validate("project_config", {"project": {"name": "p", "dimensions": [10, 10]}, "review": review})


def test_accepting_after_the_run_moves_the_verdict_without_running_the_checks_again(tmp_path, fake_cli):
    # The app accepts a finding by writing project.yaml. The report on disk
    # went on saying "open" until Stage 7 next ran.
    fake_cli["erc"] = EAR_TAG_ERC
    fake_cli["drc"] = _drc(_SILK, _CLEARANCE)
    proj = _project(tmp_path)
    before = _run(proj, None)
    assert (before["erc"]["state"], before["drc"]["state"], before["state"]) == ("fail", "fail", "fail")

    def never(*_a, **_k):
        raise AssertionError("the checks must not run again")

    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(s7, "_run_erc", never)
    mp.setattr(s7, "_run_drc", never)
    try:
        after = s7.reapply_accept(proj, project_config={"review": {"accept": BOTH + [
            {"rule": "drc:clearance", "parts": ["C3"], "reason": "Fab confirmed the tighter clearance.",
             "accepted_by": "sam@example.com", "accepted_on": "2026-12-22"}]}})
        assert (after["erc"]["state"], after["erc"]["accepted_count"]) == ("pass", 2)
        assert (after["drc"]["state"], after["drc"]["warning_count"], after["drc"]["accepted_count"]) == ("warning", 1, 1)
        assert after["drc"]["accepted"][0]["accepted_by"] == "sam@example.com"
        assert (after["state"], after["ok"]) == ("warning", True)
        on_disk = json.loads((proj / ".pipeline" / "validation_report.json").read_text())
        assert on_disk == after

        # Taking the entries away again puts the verdict back.
        back = s7.reapply_accept(proj, project_config=None)
        assert (back["erc"]["state"], back["drc"]["state"], back["state"]) == ("fail", "fail", "fail")
        assert "accepted" not in back["drc"] and "accepted_count" not in back["drc"]
    finally:
        mp.undo()


def test_reapplying_never_turns_a_failed_run_into_a_pass_and_needs_a_report(tmp_path, monkeypatch):
    proj = _project(tmp_path)
    assert s7.reapply_accept(proj) is None

    def run_drc(_p, output_json):
        output_json.write_text(json.dumps(_drc(_SILK)))
        return {"ok": False, "skipped": False, "exit_code": 3, "violation_count": 1}

    monkeypatch.setattr(s7, "_run_drc", run_drc)
    s7.run(proj, pcb_path=proj / "x.kicad_pcb")
    after = s7.reapply_accept(proj, project_config={"review": {"accept": [
        {"rule": "drc:*", "reason": "Trying to waive everything."}]}})
    assert (after["drc"]["state"], after["drc"]["ok"], after["ok"]) == ("fail", False, False)
