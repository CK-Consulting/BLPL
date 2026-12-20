"""The latest emitted board, copied to fixed names that git tracks."""

from __future__ import annotations

import json
import os

from blpl.core import publish

BASE = "ear-tag_2026-10-16_124325Z"


def _emit(d, base=BASE, pcb="(kicad_pcb (version 20240108))\n"):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{base}.kicad_pcb").write_text(pcb)
    (d / f"{base}.kicad_sch").write_text('(kicad_sch (instances (project "ear-tag")))\n')
    (d / f"{base}.kicad_pro").write_text(json.dumps({
        "meta": {"filename": f"{base}.kicad_pro", "version": 1},
        "sheets": [["uuid-1", "Root"]],
        "schematic": {"top_level_sheets": [{"filename": f"{base}.kicad_sch", "name": base}]},
        # A string that merely contains the stem is not a file name.
        "text_variables": {"NOTE": f"from {base}"},
    }))


def test_the_project_name_is_the_stem_without_board_or_stamp():
    assert publish.project_name(BASE, None) == "ear-tag"
    assert publish.project_name("ph_core_2026-10-16_124325Z", "core") == "ph"
    # A project whose name ends like a board it is not about keeps its name.
    assert publish.project_name("my_core_2026-10-16_124325Z", None) == "my_core"


def test_publishes_one_fixed_name_per_kind(tmp_path):
    _emit(tmp_path / "pipe")
    out = publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag")
    assert sorted(p.name for p in out.values()) == [
        "ear-tag.kicad_pcb", "ear-tag.kicad_pro", "ear-tag.kicad_sch", "libs"]
    # Board and schematic byte for byte.
    assert out["pcb"].read_bytes() == (tmp_path / "pipe" / f"{BASE}.kicad_pcb").read_bytes()
    assert out["sch"].read_bytes() == (tmp_path / "pipe" / f"{BASE}.kicad_sch").read_bytes()


def test_the_project_file_names_its_new_files_and_nothing_else_changes(tmp_path):
    _emit(tmp_path / "pipe")
    out = publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag")
    pro = json.loads(out["pro"].read_text())
    assert pro["meta"]["filename"] == "ear-tag.kicad_pro"
    assert pro["schematic"]["top_level_sheets"] == [{"filename": "ear-tag.kicad_sch", "name": "ear-tag"}]
    assert pro["text_variables"]["NOTE"] == f"from {BASE}"
    assert BASE not in json.dumps({k: v for k, v in pro.items() if k != "text_variables"})


def test_the_next_run_replaces_the_last(tmp_path):
    _emit(tmp_path / "pipe")
    publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag")
    later = "ear-tag_2026-10-17_000000Z"
    _emit(tmp_path / "pipe", later, pcb="(kicad_pcb (routed))\n")
    publish.publish(tmp_path / "pipe", later, tmp_path / "kicad", "ear-tag")
    assert sorted(p.name for p in (tmp_path / "kicad").iterdir()) == [
        "ear-tag.kicad_pcb", "ear-tag.kicad_pro", "ear-tag.kicad_sch",
        "fp-lib-table", "libs", "sym-lib-table"]
    assert (tmp_path / "kicad" / "ear-tag.kicad_pcb").read_text() == "(kicad_pcb (routed))\n"


def test_an_unchanged_board_is_not_rewritten(tmp_path):
    _emit(tmp_path / "pipe")
    out = publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag")
    before = out["pcb"].stat().st_mtime_ns
    publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag")
    assert out["pcb"].stat().st_mtime_ns == before


SCH_WITH_CACHE = """(kicad_sch
  (version 20260306)
  (lib_symbols
    (symbol "Device:R" (pin_names (offset 0)) (symbol "R_0_1" (rectangle (start -1 -2) (end 1 2))))
    (symbol "power:PWR_FLAG" (power) (symbol "PWR_FLAG_0_0" (pin power_out line (at 0 0 90))))
  )
)
"""


def _emit_with_libs(tmp_path):
    pipe = tmp_path / "pipe"
    _emit(pipe, pcb='(kicad_pcb (footprint "Resistor_SMD:R_0402" (layer "F.Cu")) '
                    '(footprint "Gone:Nowhere" (layer "F.Cu")))\n')
    (pipe / f"{BASE}.kicad_sch").write_text(SCH_WITH_CACHE)
    src = tmp_path / "stock" / "Resistor_SMD.pretty"
    src.mkdir(parents=True)
    (src / "R_0402.kicad_mod").write_text('(footprint "R_0402")\n')
    (src / "R_0603.kicad_mod").write_text('(footprint "R_0603")\n')
    (pipe / "fp-lib-table").write_text(
        f'(fp_lib_table (version 7) (lib (name "Resistor_SMD")(type "KiCad")(uri "{src}")(options "")(descr "")))\n')
    return pipe


def test_the_project_carries_the_symbols_it_uses_under_their_nicknames(tmp_path):
    from blpl.emitter import sexpr

    pipe = _emit_with_libs(tmp_path)
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    libs = tmp_path / "kicad" / "libs"
    device = sexpr.parse((libs / "Device.kicad_sym").read_text())
    names = [sexpr.unquote(s[1]) for s in sexpr.find_all(device, "symbol")]
    # Named bare in its library, as the cache's "Device:R" resolves to.
    assert names == ["R"]
    assert (libs / "power.kicad_sym").is_file()
    table = (tmp_path / "kicad" / "sym-lib-table").read_text()
    assert '"${KIPRJMOD}/libs/Device.kicad_sym"' in table
    # No absolute path from the machine that built it.
    assert str(tmp_path) not in table


def test_the_project_carries_only_the_footprints_it_uses_and_says_which_it_could_not(tmp_path, capsys):
    pipe = _emit_with_libs(tmp_path)
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    pretty = tmp_path / "kicad" / "libs" / "Resistor_SMD.pretty"
    assert sorted(p.name for p in pretty.iterdir()) == ["R_0402.kicad_mod"]
    assert '"${KIPRJMOD}/libs/Resistor_SMD.pretty"' in (tmp_path / "kicad" / "fp-lib-table").read_text()
    assert "Gone:Nowhere" in capsys.readouterr().out


def test_a_library_the_next_run_no_longer_uses_is_gone(tmp_path):
    pipe = _emit_with_libs(tmp_path)
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    (pipe / f"{BASE}.kicad_pcb").write_text("(kicad_pcb)\n")
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    assert not (tmp_path / "kicad" / "libs" / "Resistor_SMD.pretty").exists()
    assert (tmp_path / "kicad" / "libs" / "Device.kicad_sym").is_file()


def test_a_partial_emit_publishes_nothing(tmp_path, capsys):
    _emit(tmp_path / "pipe")
    (tmp_path / "pipe" / f"{BASE}.kicad_sch").unlink()
    assert publish.publish(tmp_path / "pipe", BASE, tmp_path / "kicad", "ear-tag") == {}
    assert not (tmp_path / "kicad").exists()
    assert "kicad_sch not emitted" in capsys.readouterr().out


def test_footprints_come_from_the_root_the_board_was_built_from(tmp_path):
    # stage6-plugin --footprints-root: the table's same-named footprint is not
    # the one on the board.
    pipe = _emit_with_libs(tmp_path)
    other = tmp_path / "override" / "Resistor_SMD.pretty"
    other.mkdir(parents=True)
    (other / "R_0402.kicad_mod").write_text('(footprint "R_0402" (override))\n')
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag", footprints_root=tmp_path / "override")
    got = (tmp_path / "kicad" / "libs" / "Resistor_SMD.pretty" / "R_0402.kicad_mod").read_text()
    assert "(override)" in got


def _reports(d, board=None, names=("review.md", "validation_report.json", "autoroute_report.json")):
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        stem, suffix = n.rsplit(".", 1)
        (d / (f"{stem}.{board}.{suffix}" if board else n)).write_text(f"{n} for {board or 'the board'}\n")


def test_the_run_reports_are_published_under_fixed_names(tmp_path):
    _reports(tmp_path / "pipe")
    # Not a report: an input to the next stage, rebuilt from the documents.
    (tmp_path / "pipe" / "hdm.yaml").write_text("components: {}\n")
    out = publish.publish_reports(tmp_path / "pipe", tmp_path / "kicad")
    assert sorted(p.name for p in out) == [
        "autoroute_report.json", "review.md", "validation_report.json"]
    assert sorted(p.name for p in (tmp_path / "kicad" / "reports").iterdir()) == [
        "autoroute_report.json", "review.md", "validation_report.json"]
    assert (tmp_path / "kicad" / "reports" / "review.md").read_text() == "review.md for the board\n"


def test_a_boards_reports_lose_the_board_qualifier_and_are_its_own(tmp_path):
    _reports(tmp_path / "pipe", board="core")
    _reports(tmp_path / "pipe", board="sensor")
    # Written once per project, without a board in its name.
    (tmp_path / "pipe" / "manual_library_work.md").write_text("draw U9\n")
    publish.publish_reports(tmp_path / "pipe", tmp_path / "core" / "kicad", board="core")
    reports = tmp_path / "core" / "kicad" / "reports"
    assert sorted(p.name for p in reports.iterdir()) == [
        "autoroute_report.json", "manual_library_work.md", "review.md", "validation_report.json"]
    assert (reports / "review.md").read_text() == "review.md for core\n"


def test_a_declared_board_does_not_take_a_report_without_its_name(tmp_path):
    _reports(tmp_path / "pipe")
    assert publish.publish_reports(tmp_path / "pipe", tmp_path / "core" / "kicad", board="core") == []
    assert not (tmp_path / "core" / "kicad" / "reports").exists()


def test_a_report_the_run_no_longer_has_leaves_the_tracked_copy(tmp_path):
    pipe, kicad = tmp_path / "pipe", tmp_path / "kicad"
    _reports(pipe)
    publish.publish_reports(pipe, kicad)
    # The board was rebuilt and not yet reviewed: the old review is about a
    # board that is gone.
    (pipe / "review.md").unlink()
    publish.publish_reports(pipe, kicad)
    assert sorted(p.name for p in (kicad / "reports").iterdir()) == [
        "autoroute_report.json", "validation_report.json"]
    for p in pipe.iterdir():
        p.unlink()
    assert publish.publish_reports(pipe, kicad) == []
    assert not (kicad / "reports").exists()


def _at(path, seconds):
    os.utime(path, ns=(seconds * 10**9, seconds * 10**9))


def test_a_report_older_than_the_board_is_not_published_beside_it(tmp_path):
    pipe, kicad = tmp_path / "pipe", tmp_path / "kicad"
    _reports(pipe)
    (pipe / "manual_library_work.md").write_text("draw U9\n")
    pcb = pipe / f"{BASE}.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    for p in pipe.iterdir():
        _at(p, 100)
    publish.publish_reports(pipe, kicad, pcb=pcb)
    assert len(list((kicad / "reports").iterdir())) == 4
    # The board is routed: it changed, and the router wrote its report after.
    _at(pcb, 200)
    _at(pipe / "autoroute_report.json", 201)
    out = publish.publish_reports(pipe, kicad, pcb=pcb)
    # The validation and review are of the board before the route. Stage 5's
    # list of library work predates any board and stays.
    assert sorted(p.name for p in out) == ["autoroute_report.json", "manual_library_work.md"]
    assert sorted(p.name for p in (kicad / "reports").iterdir()) == [
        "autoroute_report.json", "manual_library_work.md"]


def test_a_new_compile_takes_the_last_boards_reports_with_it(tmp_path):
    pipe, kicad = tmp_path / "pipe", tmp_path / "kicad"
    _reports(pipe)
    for p in pipe.iterdir():
        _at(p, 100)
    publish.publish_reports(pipe, kicad)
    later = pipe / "ear-tag_2026-10-17_000000Z.kicad_pcb"
    later.write_text("(kicad_pcb)\n")
    _at(later, 300)
    assert publish.publish_reports(pipe, kicad, pcb=later) == []
    assert not (kicad / "reports").exists()


# -- a schematic written as pages -------------------------------------------

_PAGE_2 = """(kicad_sch
  (version 20260306)
  (lib_symbols
    (symbol "Device:R" (pin_names (offset 0)) (symbol "R_0_1" (rectangle (start -1 -2) (end 1 2))))
  )
)
"""
_PAGE_3 = """(kicad_sch
  (version 20260306)
  (lib_symbols
    (symbol "Device:R" (pin_names (offset 0)) (symbol "R_0_1" (rectangle (start -1 -2) (end 1 2))))
    (symbol "Device:C" (symbol "C_0_1" (polyline (pts (xy -2 0) (xy 2 0)))))
  )
)
"""


def _emit_paged(d, base=BASE, pages=(("02", _PAGE_2), ("03", _PAGE_3))):
    """What sch.write leaves: an index naming a page file each, in a folder."""
    _emit(d, base)
    boxes = "".join(
        f'  (sheet (at 10 {n}) (size 20 5) (uuid "s-{n}")\n'
        f'    (property "Sheetname" "Page {int(n)}" (at 0 0 0))\n'
        f'    (property "Sheetfile" "{base}-sheets/{base}-p{n}.kicad_sch" (at 0 0 0)))\n'
        for n, _ in pages)
    (d / f"{base}.kicad_sch").write_text(
        '(kicad_sch\n  (version 20260306)\n  (lib_symbols\n'
        '    (symbol "power:PWR_FLAG" (power) (symbol "PWR_FLAG_0_0" (pin power_out line (at 0 0 90))))\n  )\n'
        + boxes + ")\n")
    folder = d / f"{base}-sheets"
    folder.mkdir(exist_ok=True)
    for n, text in pages:
        (folder / f"{base}-p{n}.kicad_sch").write_text(text)


def _sheetfiles(path):
    from blpl.emitter import sch

    return [p.name for p in sch.sheet_files(path)]


def test_a_paged_schematic_is_published_flat_under_the_projects_name(tmp_path):
    pipe = tmp_path / "pipe"
    _emit_paged(pipe)
    out = publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    kicad = tmp_path / "kicad"
    # Files, not a folder: the release packages take the files of kicad/.
    assert sorted(p.name for p in kicad.iterdir() if p.is_file() and p.suffix == ".kicad_sch") == [
        "ear-tag-p02.kicad_sch", "ear-tag-p03.kicad_sch", "ear-tag.kicad_sch"]
    assert not any(p.is_dir() and p.name != "libs" for p in kicad.iterdir())
    # The root names them where they now are, and nothing of the build's name is left in it.
    assert _sheetfiles(out["sch"]) == ["ear-tag-p02.kicad_sch", "ear-tag-p03.kicad_sch"]
    assert BASE not in out["sch"].read_text()
    # A page names no file, so it is the page that was written, byte for byte.
    assert (kicad / "ear-tag-p03.kicad_sch").read_bytes() == (
        pipe / f"{BASE}-sheets" / f"{BASE}-p03.kicad_sch").read_bytes()


def test_the_published_libraries_hold_the_symbols_of_every_page(tmp_path):
    from blpl.emitter import sexpr

    pipe = tmp_path / "pipe"
    _emit_paged(pipe)
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    libs = tmp_path / "kicad" / "libs"
    device = sexpr.parse((libs / "Device.kicad_sym").read_text())
    # The index caches the power flag alone; R is on both pages and is here once.
    assert sorted(sexpr.unquote(s[1]) for s in sexpr.find_all(device, "symbol")) == ["C", "R"]
    assert (libs / "power.kicad_sym").is_file()


def test_a_page_the_next_run_no_longer_has_is_gone(tmp_path):
    pipe = tmp_path / "pipe"
    _emit_paged(pipe)
    publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    kicad = tmp_path / "kicad"
    # Not a page, whatever it looks like at a glance.
    (kicad / "ear-tag-prototype.kicad_sch").write_text("(kicad_sch)\n")
    later = "ear-tag_2026-10-17_000000Z"
    _emit_paged(pipe, later, pages=(("02", _PAGE_2),))
    publish.publish(pipe, later, kicad, "ear-tag")
    assert sorted(p.name for p in kicad.glob("*.kicad_sch")) == [
        "ear-tag-p02.kicad_sch", "ear-tag-prototype.kicad_sch", "ear-tag.kicad_sch"]
    # And back to one sheet: no page stays to be opened as if it were current.
    last = "ear-tag_2026-10-18_000000Z"
    _emit(pipe, last)
    out = publish.publish(pipe, last, kicad, "ear-tag")
    assert sorted(p.name for p in kicad.glob("*.kicad_sch")) == [
        "ear-tag-prototype.kicad_sch", "ear-tag.kicad_sch"]
    assert out["sch"].read_bytes() == (pipe / f"{last}.kicad_sch").read_bytes()


def test_a_root_naming_a_page_that_is_not_there_publishes_nothing_new(tmp_path):
    import pytest

    pipe = tmp_path / "pipe"
    _emit_paged(pipe)
    (pipe / f"{BASE}-sheets" / f"{BASE}-p03.kicad_sch").unlink()
    with pytest.raises(OSError):
        publish.publish(pipe, BASE, tmp_path / "kicad", "ear-tag")
    # Not a root pointing at a page that was never copied.
    assert not (tmp_path / "kicad" / "ear-tag.kicad_sch").exists()


def test_the_boards_custom_rules_travel_with_it_and_go_when_it_has_none(tmp_path):
    """A part routed to its own clearance fails KiCad's check without the
    rules that say so, and KiCad reads them by the project's name."""
    src, dest = tmp_path / "pipeline", tmp_path / "kicad"
    _emit(src)
    (src / f"{BASE}.kicad_dru").write_text("(version 1)\n")
    out = publish.publish(src, BASE, dest, "tag")
    assert out["dru"] == dest / "tag.kicad_dru" and out["dru"].read_text() == "(version 1)\n"
    # The next board has none: last run's must not go on passing it.
    (src / f"{BASE}.kicad_dru").unlink()
    assert "dru" not in publish.publish(src, BASE, dest, "tag") and not (dest / "tag.kicad_dru").exists()
