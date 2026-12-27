"""Which run each part of the Reports tab is from, and what it has not seen."""

from __future__ import annotations

from app import outputs, report_runs

# Three moments, as file times and as the stamps a manifest carries.
T1, T2, T3 = 1_800_000_000.0, 1_800_003_600.0, 1_800_007_200.0
S1, S2, S3 = (outputs.stamp(t) for t in (T1, T2, T3))


# The board Stage 6 generates and the router rewrites. A run built the board
# only if it wrote this: a report from a building stage is not the board.
BOARD = "p_2027-01-15_080000Z.kicad_pcb"


def _f(path: str, mtime: float, size: int = 10) -> dict:
    return {"path": path, "size": size, "modified": outputs.stamp(mtime)}


def _man(run_id: str, started: str, *steps: tuple[str, list[dict]], command: str = "run") -> dict:
    return {"run_id": run_id, "source": "app", "command": command, "board": None,
            "started": started, "ended": started, "exit_code": 0,
            "steps": [{"step": name, "board": None, "exit_code": 0, "files": files}
                      for name, files in steps]}


def _full(run_id: str, started: str, t: float) -> dict:
    """A whole pipeline run: it builds the board, checks it and reviews it."""
    return _man(run_id, started,
                ("stage6", [_f(BOARD, t)]),
                ("stage7", [_f("validation_report.json", t)]),
                ("stage8", [_f("review_report.json", t)]))


def _disk(**files: float) -> dict[str, tuple[int, float]]:
    return {name.replace("__", "."): (10, t) for name, t in files.items()}


def test_a_report_is_named_by_the_run_that_left_it_and_by_the_run_lists_own_time() -> None:
    """The time shown is the one in the run list, so the two can be matched by
    eye: the worker's clock and the command's differ by a second or two."""
    out = report_runs.build(
        _disk(emitter_report__json=T1, validation_report__json=T1, review_report__json=T1),
        [_full("7", S1, T1)], boards=[],
        app_runs={"7": {"kind": "pipeline stage0→stage8", "status": "done",
                        "started_at": "2027-01-15T08:00:02+00:00"}})
    assert out["built"] == {"run_id": "7", "started": "2027-01-15T08:00:02+00:00",
                            "kind": "pipeline stage0→stage8", "status": "done", "source": "app"}
    for part in ("checks", "review"):
        assert out[part]["present"] and out[part]["run"]["run_id"] == "7"
        assert out[part]["behind"] is None
    # A run from a shell has no row in the app: its own start and command stand.
    cli = report_runs.build(_disk(validation_report__json=T1), [_full("cli-1", S1, T1)], boards=[])
    assert cli["checks"]["run"]["started"] == S1 and cli["checks"]["run"]["kind"] == "run"


def test_a_report_older_than_the_board_says_which_run_rebuilt_it() -> None:
    """The board was regenerated and the checks were not run again: the DRC
    on screen is of a board that no longer exists."""
    rebuilt = _man("8", S2, ("stage6", [_f(BOARD, T2)]))
    out = report_runs.build(
        _disk(emitter_report__json=T2, validation_report__json=T1, review_report__json=T1),
        [rebuilt, _full("7", S1, T1)], boards=[])
    assert out["built"]["run_id"] == "8"
    assert out["checks"]["run"]["run_id"] == "7" and out["checks"]["behind"]["run_id"] == "8"
    assert out["review"]["behind"]["run_id"] == "8"


def test_a_run_that_only_wrote_a_building_stages_report_rebuilt_nothing() -> None:
    """With no router installed the routing step writes its report and leaves
    the board alone. That run did not rebuild the board, and the checks from
    the run before it are still about the board as it is."""
    first = _full("7", S1, T1)
    skipped = _man("8", S2, ("stage6a", [_f("autoroute_report.json", T2)]))
    out = report_runs.build(
        _disk(validation_report__json=T1, review_report__json=T1, autoroute_report__json=T2),
        [skipped, first], boards=[])
    assert out["built"]["run_id"] == "7"
    assert out["checks"]["behind"] is None and out["review"]["behind"] is None


def test_checking_a_board_again_does_not_make_its_review_stale() -> None:
    """Only a run that built the board changes what a review is about."""
    again = _man("8", S2, ("stage7", [_f("validation_report.json", T2)]), command="stage7")
    out = report_runs.build(
        _disk(emitter_report__json=T1, validation_report__json=T2, review_report__json=T1),
        [again, _full("7", S1, T1)], boards=[])
    assert out["built"]["run_id"] == "7"
    assert out["checks"]["run"]["run_id"] == "8" and out["checks"]["behind"] is None
    assert out["review"]["run"]["run_id"] == "7" and out["review"]["behind"] is None


def test_a_file_no_run_accounts_for_is_dated_by_itself_and_not_given_a_run() -> None:
    """Written before manifests, or rewritten outside a run. Naming the last
    run that wrote a file of that name would claim a file it did not leave."""
    built = _man("8", S2, ("stage6", [_f(BOARD, T2)]))
    out = report_runs.build(
        _disk(emitter_report__json=T2, validation_report__json=T1, review_report__json=T3),
        [built], boards=[])
    assert out["checks"] == {"present": True, "modified": S1, "run": None,
                             "behind": out["built"]}
    assert out["review"]["run"] is None and out["review"]["behind"] is None
    assert report_runs.build({}, [], boards=[])["checks"] == {
        "present": False, "modified": None, "run": None, "behind": None}


def test_the_panel_names_its_own_run_and_the_run_whose_reports_it_read() -> None:
    panel = _man("9", S2, ("review-panel", [_f("review_panel.json", T2)]), command="review-panel")
    disk = _disk(emitter_report__json=T1, validation_report__json=T1, review_report__json=T1,
                 review_panel__json=T2)
    report = {"generated_at": S2, "evidence": ["nets.json", "review_report.json"]}
    out = report_runs.build(disk, [panel, _full("7", S1, T1)], boards=[], panel=report)
    assert out["panel"]["run"]["run_id"] == "9" and out["panel"]["read"]["run_id"] == "7"
    assert out["panel"]["behind"] is None

    # A later run redid the review: the panel has not seen it.
    later = _full("10", S3, T3)
    disk.update(_disk(emitter_report__json=T3, validation_report__json=T3, review_report__json=T3))
    out = report_runs.build(disk, [later, panel, _full("7", S1, T1)], boards=[], panel=report)
    assert out["panel"]["read"]["run_id"] == "7" and out["panel"]["behind"]["run_id"] == "10"
    # The pipeline's own reports are from that later run, and are not behind.
    assert out["review"]["run"]["run_id"] == "10" and out["review"]["behind"] is None


def test_a_panel_that_sat_before_a_report_existed_is_behind_once_it_does() -> None:
    """A panel run before Stage 7 lists no validation report: it was told
    there was none and judged without it. When Stage 7 then writes one, the
    panel's findings are the ones made without it, and the tab has to say so.
    Checking freshness only against what the panel had read missed exactly
    the input it never had (Codex, PR #185)."""
    built = _man("7", S1, ("stage6", [_f(BOARD, T1)]), ("stage4", [_f("nets.json", T1)]))
    panel = _man("p", S2, ("review-panel", [_f("review_panel.json", T2)]), command="review-panel")
    disk = _disk(nets__json=T1, review_panel__json=T2)
    report = {"generated_at": S2, "evidence": ["nets.json"]}
    before = report_runs.build(disk, [panel, built], boards=[], panel=report)["panel"]
    assert before["run"]["run_id"] == "p" and before["read"]["run_id"] == "7"
    assert before["behind"] is None

    checked = _man("8", S3, ("stage7", [_f("validation_report.json", T3)]))
    disk.update(_disk(validation_report__json=T3))
    after = report_runs.build(disk, [checked, panel, built], boards=[], panel=report)["panel"]
    assert after["behind"]["run_id"] == "8"
    # What it read has not changed: still the run that left nets.json.
    assert after["read"]["run_id"] == "7"


def test_a_panel_report_from_before_panel_runs_were_recorded_is_placed_by_its_own_time() -> None:
    disk = _disk(emitter_report__json=T1, validation_report__json=T1, review_report__json=T1,
                 review_panel__json=T2)
    out = report_runs.build(disk, [_full("7", S1, T1)], boards=[], panel={"generated_at": S2})
    assert out["panel"]["run"] is None and out["panel"]["generated_at"] == S2
    assert out["panel"]["read"]["run_id"] == "7" and out["panel"]["behind"] is None
    # With no report to read a time from, the file's own time is what is left.
    out = report_runs.build(disk, [_full("7", S1, T1), _full("10", S3, T3)], boards=[])
    assert out["panel"]["modified"] == S2 and out["panel"]["behind"]["run_id"] == "10"
    assert report_runs.build({}, [], boards=[])["panel"]["present"] is False


def test_the_panels_rule_answers_name_their_run_and_the_run_whose_reports_they_read() -> None:
    """A panel run also asks its reviewers the design rules, and writes their
    answers beside its review. They are about the board the reports they were
    shown describe, and say so the way the review does."""
    panel = _man("9", S2, ("review-panel", [_f("review_panel.json", T2), _f("rules_panel.json", T2)]),
                 command="review-panel")
    disk = _disk(emitter_report__json=T1, validation_report__json=T1, review_report__json=T1,
                 review_panel__json=T2, rules_panel__json=T2)
    answers = {"generated_at": S2, "shown": {"artifacts": ["review_report.json"]}}
    out = report_runs.build(disk, [panel, _full("7", S1, T1)], boards=[], rules_panel=answers)
    part = out["rules_panel"]
    assert part["present"] and part["generated_at"] == S2
    assert part["run"]["run_id"] == "9" and part["read"]["run_id"] == "7"
    assert part["behind"] is None

    # The board was rebuilt and reviewed again: the answers are about the one before.
    disk.update(_disk(emitter_report__json=T3, validation_report__json=T3, review_report__json=T3))
    out = report_runs.build(disk, [_full("10", S3, T3), panel, _full("7", S1, T1)], boards=[],
                            rules_panel=answers)
    assert out["rules_panel"]["read"]["run_id"] == "7"
    assert out["rules_panel"]["behind"]["run_id"] == "10"
    assert report_runs.build({}, [], boards=[])["rules_panel"]["present"] is False


def test_rule_answers_are_behind_a_run_that_wrote_what_they_are_answered_from() -> None:
    """The rules are answered from the parts, the nets, the library gaps, the
    checks and the review. A later run that writes one of those makes the
    answers stale, including one the reviewers were told was missing. A run
    that wrote something the rules are not answered from does not: the
    review's evidence has files the rules do not use."""
    built = _man("7", S1, ("stage6", [_f(BOARD, T1)]), ("stage8", [_f("review_report.json", T1)]))
    panel = _man("p", S2, ("review-panel", [_f("rules_panel.json", T2)]), command="review-panel")
    disk = _disk(review_report__json=T1, rules_panel__json=T2)
    answers = {"generated_at": S2,
               "shown": {"artifacts": ["review_report.json"], "missing": ["nets.json"]}}

    def behind(later: dict) -> dict | None:
        return report_runs.build(disk, [later, panel, built], boards=[],
                                 rules_panel=answers)["rules_panel"]["behind"]

    assert behind(_man("8", S3, ("stage3", [_f("coverage_report.json", T3)]))) is None
    assert behind(_man("8", S3, ("stage4", [_f("nets.json", T3)])))["run_id"] == "8"


def test_rule_answers_nobody_can_read_are_still_placed_by_their_own_time() -> None:
    disk = _disk(emitter_report__json=T1, validation_report__json=T1, review_report__json=T1,
                 rules_panel__json=T2)
    out = report_runs.build(disk, [_full("7", S1, T1), _full("10", S3, T3)], boards=[])
    assert out["rules_panel"]["modified"] == S2 and out["rules_panel"]["generated_at"] is None
    assert out["rules_panel"]["read"]["run_id"] == "7"
    assert out["rules_panel"]["behind"]["run_id"] == "10"


def test_a_rules_review_that_names_its_run_is_behind_when_another_run_built_the_board() -> None:
    runs = [_full("8", S2, T2), _full("7", S1, T1)]
    disk = _disk(emitter_report__json=T2)
    same = report_runs.build(disk, runs, boards=[], rules={"run": {"run_id": "8", "started": S2}})
    assert same["rules"]["run"]["run_id"] == "8" and same["rules"]["behind"] is None
    assert not same["rules"]["uncertain"]
    older = report_runs.build(disk, runs, boards=[], rules={"run": {"run_id": "7"}})
    assert older["rules"]["run"]["started"] == S1 and older["rules"]["behind"]["run_id"] == "8"
    # Only the newest manifests are kept. A run that is no longer among them
    # is still the run the review names, shown as the review wrote it.
    gone = report_runs.build(disk, runs, boards=[],
                             rules={"run": {"run_id": "3", "started": "2026-01-01T00:00:00Z"}})
    assert gone["rules"]["run"] == {"run_id": "3", "started": "2026-01-01T00:00:00Z",
                                    "kind": None, "status": None, "source": None}
    assert gone["rules"]["behind"]["run_id"] == "8"


def test_a_rules_review_with_no_run_is_placed_by_when_it_was_written() -> None:
    runs = [_full("8", S2, T2)]
    disk = _disk(emitter_report__json=T2)
    day = S2[:10]

    def rules(reviewed_at):
        review = {} if reviewed_at is None else {"reviewed_at": reviewed_at}
        return report_runs.build(disk, runs, boards=[], rules=review)["rules"]

    assert rules("2020-01-01")["behind"]["run_id"] == "8"
    assert rules("2999-01-01") == {"present": True, "reviewed_at": "2999-01-01", "run": None,
                                   "behind": None, "uncertain": False}
    # A date with no time cannot be placed against a run of the same day, and
    # is not given the benefit of the doubt.
    same_day = rules(day)
    assert same_day["behind"] is None and same_day["uncertain"]
    # A time settles it, whatever offset it is written in.
    assert rules(outputs.stamp(T2 - 60))["behind"]["run_id"] == "8"
    assert rules(outputs.stamp(T2 + 60))["behind"] is None
    assert rules(outputs.stamp(T2 + 60).replace("Z", "+00:00"))["behind"] is None
    assert rules("last Tuesday")["uncertain"] and rules(None)["uncertain"]
    # No board has been built: there is nothing to be behind.
    none = report_runs.build({}, [], boards=[], rules={"reviewed_at": "2020-01-01"})["rules"]
    assert none["behind"] is None and not none["uncertain"]
    assert report_runs.build({}, [], boards=[])["rules"]["present"] is False
    assert report_runs.build({}, [], boards=[], rules="not a review")["rules"]["present"] is False


def test_on_a_project_with_several_boards_each_board_has_its_own_runs() -> None:
    core = _man("7", S1, ("stage6", [_f("p_core_2027-01-15_080000Z.kicad_pcb", T1)]),
                ("stage7", [_f("validation_report.core.json", T1)]))
    ant = _man("8", S2, ("stage6", [_f("p_sb-ant_2027-01-15_090000Z.kicad_pcb", T2)]),
               ("stage7", [_f("validation_report.sb-ant.json", T2)]))
    disk = {"emitter_report.core.json": (10, T1), "validation_report.core.json": (10, T1),
            "emitter_report.sb-ant.json": (10, T2), "validation_report.sb-ant.json": (10, T2)}
    boards = ["core", "sb-ant"]
    a = report_runs.build(disk, [ant, core], boards=boards, board="core")
    assert a["built"]["run_id"] == "7" and a["checks"]["run"]["run_id"] == "7"
    # The other board being built later is not this board being rebuilt.
    assert a["checks"]["behind"] is None
    b = report_runs.build(disk, [ant, core], boards=boards, board="sb-ant")
    assert b["built"]["run_id"] == "8" and b["checks"]["run"]["run_id"] == "8"
