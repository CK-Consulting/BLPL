"""The design rules review file: what counts as a usable record of one."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blpl.core import cli, design_rules, skills_install


def _review(**over):
    rows = [
        {"id": r.id, "board": None, "blocking": r.blocking, "status": "not_applicable",
         "finding": "Does not apply.", "proof": [], "action": "", "components": []}
        for r in design_rules.RULES
    ]
    data = {"project": "p", "commit": "abc1234", "boards": ["single"], "rules": rows}
    data.update(over)
    return data


def _write(project: Path, data) -> None:
    path = project / design_rules.PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def _row(review, rid):
    return next(r for r in review["rules"] if r["id"] == rid)


def test_a_project_with_no_review_has_none(tmp_path):
    assert design_rules.load(tmp_path) is None


def test_a_review_that_cannot_be_read_is_an_error_not_an_absent_review(tmp_path):
    _write(tmp_path, "{not json")
    with pytest.raises(ValueError, match="could not be read"):
        design_rules.load(tmp_path)


def test_a_file_of_another_shape_is_refused(tmp_path):
    _write(tmp_path, {"project": "p", "boards": ["single"], "rules": [{"id": "P6", "status": "fine", "finding": "x"}]})
    with pytest.raises(ValueError, match="not a rules review"):
        design_rules.load(tmp_path)


def test_a_complete_review_has_no_problems(tmp_path):
    _write(tmp_path, _review())
    assert design_rules.problems(design_rules.load(tmp_path)) == []


def test_a_rule_left_out_is_reported():
    review = _review()
    review["rules"] = [r for r in review["rules"] if r["id"] != "P5"]
    assert design_rules.problems(review) == ["P5: no row for the board."]


def test_a_pass_needs_its_proof():
    review = _review()
    _row(review, "P7").update(status="pass", proof=[])
    assert any("P7: says pass with no proof" in p for p in design_rules.problems(review))
    _row(review, "P7")["proof"] = ["board.md:91"]
    assert design_rules.problems(review) == []


def test_a_proof_of_blank_strings_is_no_proof():
    review = _review()
    _row(review, "P7").update(status="pass", proof=["", "   "])
    assert any("P7" in p and "no proof" in p for p in design_rules.problems(review))
    _row(review, "P7")["proof"] = ["", "board.md:12"]
    assert design_rules.problems(review) == []


def test_a_rule_judged_for_the_project_and_again_for_a_board_is_reported():
    review = _review(boards=["core", "sb-ant"])
    review["rules"].append({"id": "P5", "board": "core", "status": "gap",
                            "finding": "No fuse.", "action": "Add F1."})
    found = design_rules.problems(review)
    assert len(found) == 1 and "P5" in found[0] and "whole project" in found[0] and "core" in found[0]


def test_a_gap_needs_an_action():
    review = _review()
    _row(review, "P6").update(status="gap", action=" ")
    assert any("P6: a gap with no action" in p for p in design_rules.problems(review))


def test_an_unknown_rule_a_repeated_row_and_a_wrong_blocking_mark_are_reported():
    review = _review()
    review["rules"].append({"id": "Z9", "status": "gap", "finding": "x", "action": "y"})
    review["rules"].append(dict(_row(review, "P1")))
    _row(review, "P5")["blocking"] = False
    found = design_rules.problems(review)
    assert "Z9: not a rule this version of BLPL knows." in found
    assert "P1: 2 rows. One row per rule per board." in found
    assert "P5: marked not blocking, but the rule is blocking." in found


def test_on_several_boards_a_rule_needs_every_board_or_one_row_for_the_project():
    review = _review(boards=["core", "sb-ant"])
    row = _row(review, "P3")
    row["board"] = "core"
    assert design_rules.problems(review) == ["P3: no row for sb-ant."]
    review["rules"].append({**row, "board": "sb-ant"})
    assert design_rules.problems(review) == []
    review["rules"].append({**row, "board": "sb-lora"})
    assert any("board 'sb-lora', which the review does not list" in p for p in design_rules.problems(review))


def test_the_summary_names_the_blocking_rules_still_open():
    review = _review(boards=["core", "sb-ant"])
    _row(review, "P5").update(status="gap", action="Add a fuse.", board="core")
    review["rules"].append({**_row(review, "P5"), "board": "sb-ant", "status": "pass", "proof": ["sb-ant.md:4"]})
    _row(review, "P2").update(status="not_recorded")
    _row(review, "P6").update(status="gap", action="Add a TVS.")   # open, but not blocking
    s = design_rules.summarise(review)
    assert s["blocking_open"] == [
        {"id": "P5", "board": "core", "status": "gap"},
        {"id": "P2", "board": None, "status": "not_recorded"},
    ]
    assert s["counts"]["gap"] == 2 and s["counts"]["pass"] == 1 and s["rows"] == len(review["rules"])


def test_exactly_four_rules_block_and_ids_are_unique():
    assert [r.id for r in design_rules.RULES if r.blocking] == ["P5", "P2", "P-RESET", "P-MAINS"]
    assert len(design_rules.BY_ID) == len(design_rules.RULES)
    assert design_rules.catalogue()[0] == {
        "id": "P7", "title": "Reverse polarity on every power input",
        "skill": "protection-circuits", "blocking": False}


def test_the_skill_that_writes_the_file_names_every_rule_and_is_installed_by_default():
    text = (skills_install._PACKAGE_SKILLS / "rules-review" / "SKILL.md").read_text()
    for rule in design_rules.RULES:
        assert f"`{rule.id}`" in text, rule.id
    assert design_rules.PATH in text
    assert "rules-review" in skills_install.DEFAULT_SET


def test_the_command_passes_a_good_review_and_fails_a_bad_or_missing_one(tmp_path, capsys):
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 1
    assert "no design-notes/rules-review.json" in capsys.readouterr().out

    review = _review()
    _row(review, "P-RESET").update(status="gap", action="Add a pull-down on GNSS_EN.")
    _write(tmp_path, review)
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "27 rows at commit abc1234: 1 gap, 26 not applicable" in out
    assert "blocking and open: P-RESET (gap)" in out

    _row(review, "P7").update(status="pass", proof=[])
    _write(tmp_path, review)
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 1
    assert "P7: says pass with no proof" in capsys.readouterr().out


def _built(project: Path, run_id: str, started: str) -> None:
    d = project / ".pipeline" / "runs"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{run_id}.json").write_text(json.dumps({
        "run_id": run_id, "started": started, "command": "run", "source": "app",
        "steps": [{"step": "stage6", "files": [{"path": "p_2026-12-24_160100Z.kicad_pcb"}]}]}))


def test_a_review_may_name_the_run_whose_board_it_read(tmp_path):
    review = _review(reviewed_at="2026-12-25T07:20:00Z",
                     run={"run_id": "run_a", "started": "2026-12-25T05:13:12Z"})
    _write(tmp_path, review)
    assert design_rules.load(tmp_path)["run"]["run_id"] == "run_a"
    # A run with no id names nothing.
    _write(tmp_path, _review(run={"started": "2026-12-25T05:13:12Z"}))
    with pytest.raises(ValueError):
        design_rules.load(tmp_path)


def test_the_check_says_which_run_to_record_and_when_the_board_was_rebuilt(tmp_path, capsys):
    """A reviewer cannot write down a run it was never shown, and a review of
    an older board must not check out in silence. Neither is a fault in the
    record, so the command still passes."""
    _write(tmp_path, _review())
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 0
    assert "no run has built a board here yet" in capsys.readouterr().out

    _built(tmp_path, "run_a", "2026-12-24T16:00:12Z")
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "does not say which run's board it read" in out
    assert '"run": {"run_id": "run_a", "started": "2026-12-24T16:00:12Z"}' in out

    _write(tmp_path, _review(run={"run_id": "run_a", "started": "2026-12-24T16:00:12Z"}))
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "reviewed the board from run run_a, started 2026-12-24T16:00:12Z" in out
    assert "rebuilt" not in out

    _built(tmp_path, "run_b", "2026-12-25T05:13:12Z")
    assert cli.main(["rules", "check", "--project-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "the board has been rebuilt since, by run run_b, started 2026-12-25T05:13:12Z" in out
