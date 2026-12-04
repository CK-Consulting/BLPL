"""Unit tests for pipeline.stage7_validate.

All external-tool paths are stubbed so these tests don't depend on kicad-cli or
klc-check being installed. A separate (opt-in) smoke test exercises the real tools.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blpl.core import stage7_validate as s7


def _write_coverage(path: Path, hit: int, miss: int) -> None:
    data = {
        "project_id": "proj",
        "schema_version": 1,
        "generated_at": "2026-04-20T00:00:00+00:00",
        "library_roots": {"symbols": "/x", "footprints": "/y"},
        "rows": [],
        "summary": {"total": hit + miss, "hit": hit, "needs_variant": 0, "miss": miss},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_overall_ok_when_coverage_clean_and_no_pcb_or_symbols(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=5, miss=0)
    report = s7.run(proj)
    assert report["ok"] is True
    assert report["coverage"]["miss"] == 0
    assert report["drc"]["skipped"] is True
    assert report["klc_symbols"]["ok"] is True  # no symbols to check


def test_coverage_miss_fails_overall(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=3, miss=2)
    report = s7.run(proj)
    assert report["ok"] is False
    assert report["coverage"]["miss"] == 2


def test_drc_is_invoked_when_pcb_supplied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=1, miss=0)
    pcb = proj / ".pipeline" / "test.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    called = {}

    def fake_run_drc(pcb_path: Path, output_json: Path) -> dict:
        called["pcb"] = pcb_path
        called["out"] = output_json
        return {"ok": True, "skipped": False, "kicad_cli_major": 10, "exit_code": 0, "violation_count": 0}

    monkeypatch.setattr(s7, "_run_drc", fake_run_drc)
    report = s7.run(proj, pcb_path=pcb)
    assert called["pcb"] == pcb
    assert called["out"].name == "drc_report.json"
    assert report["drc"]["kicad_cli_major"] == 10


def test_klc_skipped_gracefully_when_script_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=1, miss=0)
    # Point the script location at a non-existent path.
    monkeypatch.setattr(s7, "_CHECK_SYMBOL_PY", tmp_path / "does_not_exist.py")
    # Put a fake .kicad_sym in the generated symbols dir.
    gen = proj / "generated" / "symbols"
    gen.mkdir(parents=True)
    (gen / "X.kicad_sym").write_text("(kicad_symbol_lib)")
    report = s7.run(proj)
    assert report["klc_symbols"]["skipped"] is True
    assert "not found" in report["klc_symbols"]["reason"]


def test_validation_report_json_is_written(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=1, miss=0)
    s7.run(proj)
    report_path = proj / ".pipeline" / "validation_report.json"
    assert report_path.exists()
    loaded = json.loads(report_path.read_text())
    assert "ok" in loaded
    assert "klc_symbols" in loaded
    assert "drc" in loaded
    assert "coverage" in loaded


# --- KLC: the verdict is read from what the checker says ----------------------

_FAKE_CHECKER = '''
import sys
name = sys.argv[1]
if "old" in name:
    print('Could not parse library: %s. (Version of symbol file is "20211014", not "20251024")' % name)
    print('Error: Version of symbol file is "20211014", not "20251024"')
    sys.exit(0)                      # the real one exits 0 here too
if "bad" in name:
    print("Checking component 'X:X':")
    print("  Violating S4.2 - https://klc.kicad.org/symbol/s4/s4.2/")
    print("    Pins should be grouped by function")
    print("  Violating S3.1 - https://klc.kicad.org/symbol/s3/s3.1/")
    sys.exit(2)
sys.exit(0)
'''


@pytest.fixture()
def fake_klc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "check_symbol.py"
    script.write_text(_FAKE_CHECKER)
    monkeypatch.setattr(s7, "_CHECK_SYMBOL_PY", script)
    return script


def _syms(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / f"{n}.kicad_sym").write_text("(kicad_symbol_lib)")


def test_a_symbol_file_the_checker_cannot_read_is_not_a_pass(tmp_path: Path, fake_klc) -> None:
    # check_symbol.py exits 0 on a library saved by an older KiCad, having
    # checked nothing. Trusting the exit code counted that as passing.
    _syms(tmp_path, "old_module", "good")
    out = s7._run_klc_symbol_checks(sorted(tmp_path.glob("*.kicad_sym")))
    by_name = {Path(r["file"]).stem: r for r in out["results"]}
    assert by_name["good"]["state"] == "pass" and by_name["good"]["ok"] is True
    assert by_name["old_module"]["state"] == "unreadable" and by_name["old_module"]["ok"] is False
    assert "20211014" in by_name["old_module"]["reason"]
    assert out["ok"] is False


def test_a_failing_symbol_names_the_rules_and_keeps_the_checkers_words(tmp_path: Path, fake_klc) -> None:
    _syms(tmp_path, "bad_pins")
    (r,) = s7._run_klc_symbol_checks(sorted(tmp_path.glob("*.kicad_sym")))["results"]
    assert r["state"] == "violations" and r["rules"] == ["S3.1", "S4.2"]
    assert "Pins should be grouped by function" in r["stdout_tail"]


def test_the_projects_own_symbols_are_checked_and_do_not_decide_the_verdict(
    tmp_path: Path, fake_klc
) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=1, miss=0)
    _syms(proj / "libraries" / "symbols", "bad_vendor", "old_vendor", "good")
    report = s7.run(proj)

    mine = report["klc_project_symbols"]
    assert mine["advisory"] is True and mine["ok"] is False
    assert {Path(r["file"]).stem: r["state"] for r in mine["results"]} == {
        "bad_vendor": "violations", "old_vendor": "unreadable", "good": "pass"}
    # A vendor's symbol drawn its own way does not fail the board.
    assert report["klc_symbols"]["ok"] is True and report["ok"] is True


def test_a_generated_symbol_that_fails_still_fails_validation(tmp_path: Path, fake_klc) -> None:
    proj = tmp_path / "proj"
    (proj / ".pipeline").mkdir(parents=True)
    _write_coverage(proj / ".pipeline" / "coverage_report.json", hit=1, miss=0)
    _syms(proj / "generated" / "symbols", "bad_generated")
    report = s7.run(proj)
    assert report["klc_symbols"]["ok"] is False and report["ok"] is False
    assert report["klc_project_symbols"]["note"] == "no symbols to check"
