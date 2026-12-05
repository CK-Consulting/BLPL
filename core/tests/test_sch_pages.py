"""A schematic too large for one page is written as pages.

The sheet used to grow with the design: one board of 161 parts came out as a
single drawing well over a metre wide, legible only by zooming and impossible
to print. These pin down what replaced it — an A4 index and a page per group
of blocks, as KiCad hierarchical sheets — and the three things that must not
move with it: a design that fits one page is written exactly as it was, every
pin is still on the net the design gives it, and whatever looks for "the
schematic" still finds the file that is all of it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from blpl.core import cli, schematic_pdf, stage6_compile_kicad as s6
from blpl.emitter import sch, sch_layout, sexpr

_SYMBOLS_ROOT = Path(__file__).resolve().parent.parent / "kicad-symbols"


def _hdm(n_ics: int) -> dict:
    """``n_ics`` connectors, each with a decoupling capacitor and a pull-up of
    its own, on shared rails and a shared bus. One fits a page; a dozen do not."""
    comps, nets = {}, {}

    def part(ref, lib, pins, near=None):
        comps[ref] = {"value": ref, "footprint": "", "lib_symbol": lib,
                      "placement": {"x": 10.0, "y": 10.0, "rot": 0.0, "side": "top"}}
        if near:
            comps[ref]["near"] = near
        for pin, net in pins.items():
            nets.setdefault(net, {"class": "Default", "pads": []})["pads"].append([ref, pin])

    for i in range(1, n_ics + 1):
        part(f"U{i}", "Connector_Generic:Conn_01x06",
             {"1": "VDD_3V3", "2": "GND", "3": "SDA", "4": "SCL", "5": f"IRQ{i}", "6": "GND"})
        part(f"C{i}", "Device:C", {"1": "VDD_3V3", "2": "GND"}, near=f"U{i}")
        part(f"R{i}", "Device:R", {"1": f"IRQ{i}", "2": "VDD_3V3"}, near=f"U{i}")
    return {"project": {"name": "T", "dimensions": [50, 50]}, "components": comps, "nets": nets}


def _symbols(node) -> list[sexpr.Node]:
    return [s for s in sexpr.find_all(node, "symbol") if sexpr.find(s, "lib_id")]


def _ref(symbol) -> str:
    return next(sexpr.unquote(p[2]) for p in sexpr.find_all(symbol, "property")
                if sexpr.unquote(p[1]) == "Reference")


def _paper(node) -> str:
    return sexpr.unquote(sexpr.find(node, "paper")[1])


# ---------------------------------------------------------------- one page


def test_a_design_that_fits_one_page_is_written_as_it_always_was(tmp_path):
    hdm = _hdm(1)
    flat = sch.emit(hdm, symbols_root=_SYMBOLS_ROOT)
    sheets = sch.build_sheets(hdm, symbols_root=_SYMBOLS_ROOT)
    assert [name for name, _ in sheets] == [""]
    assert sexpr.dump_top(sheets[0][1]) == flat

    root = sch.write(hdm, tmp_path / "t.kicad_sch", symbols_root=_SYMBOLS_ROOT)
    # Byte for byte, and nothing else beside it.
    assert root.read_bytes() == flat.encode("utf-8")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["t.kicad_sch"]
    assert sch.sheet_files(root) == []
    assert not sexpr.find_all(sexpr.parse(flat), "sheet")


def test_emit_is_one_sheet_whatever_the_size():
    # emit() and build() are the whole design as one node, which the tests of
    # the drawing itself and the importer's round trip read. Only write() pages.
    hdm = _hdm(12)
    node = sexpr.parse(sch.emit(hdm, symbols_root=_SYMBOLS_ROOT))
    assert not sexpr.find_all(node, "sheet")
    assert {r for r in map(_ref, _symbols(node)) if not r.startswith("#")} == set(hdm["components"])


# ------------------------------------------------------------------- pages


def test_a_design_too_large_for_a_page_is_an_index_and_pages():
    hdm = _hdm(12)
    sheets = sch.build_sheets(hdm, symbols_root=_SYMBOLS_ROOT)
    (_, root), pages = sheets[0], sheets[1:]
    assert len(pages) >= 2
    assert [name for name, _ in pages] == [f"p{n:02d}.kicad_sch" for n in range(2, len(pages) + 2)]

    # The index holds the sheets and the power flags, and no part.
    assert _paper(root) == "A4"
    assert all(_ref(s).startswith("#") for s in _symbols(root))
    boxes = sexpr.find_all(root, "sheet")
    files = [sexpr.unquote(p[2]) for b in boxes for p in sexpr.find_all(b, "property")
             if sexpr.unquote(p[1]) == "Sheetfile"]
    assert files == [name for name, _ in pages]
    # KiCad numbers pages from what the root says of each sheet.
    numbers = [sexpr.unquote(sexpr.find(sexpr.find(sexpr.find(sexpr.find(b, "instances"), "project"),
                                                   "path"), "page")[1]) for b in boxes]
    assert numbers == [str(n) for n in range(2, len(pages) + 2)]
    # Only the root says which sheet is the top one.
    assert sexpr.find(root, "sheet_instances") is not None
    assert all(sexpr.find(node, "sheet_instances") is None for _, node in pages)

    # Every part is on exactly one page, and every page is A4.
    placed = [_ref(s) for _, node in pages for s in _symbols(node)]
    real = [r for r in placed if not r.startswith("#")]
    assert sorted(real) == sorted(hdm["components"])
    assert {_paper(node) for _, node in pages} == {"A4"}


def test_a_block_stays_whole_and_its_parts_stay_with_it():
    hdm = _hdm(12)
    pages = sch.build_sheets(hdm, symbols_root=_SYMBOLS_ROOT)[1:]
    where = {_ref(s): name for name, node in pages for s in _symbols(node)}
    for i in range(1, 13):
        assert where[f"C{i}"] == where[f"U{i}"] == where[f"R{i}"]


def test_power_symbols_are_numbered_across_pages_not_per_page():
    # Two #PWR01 on two pages are one reference twice, which KiCad's ERC
    # reports and its annotation then renumbers behind the pipeline's back.
    sheets = sch.build_sheets(_hdm(12), symbols_root=_SYMBOLS_ROOT)
    hidden = [_ref(s) for _, node in sheets for s in _symbols(node) if _ref(s).startswith("#")]
    assert len(hidden) == len(set(hidden))


def test_a_symbol_on_a_page_is_in_that_pages_own_cache():
    # A file's lib_symbols is all KiCad has to draw it with: a symbol cached
    # on another page is a box with a question mark on this one.
    for _, node in sch.build_sheets(_hdm(12), symbols_root=_SYMBOLS_ROOT):
        cached = {sexpr.unquote(s[1]) for s in sexpr.find_all(sexpr.find(node, "lib_symbols"), "symbol")}
        used = {sexpr.unquote(sexpr.find(s, "lib_id")[1]) for s in _symbols(node)}
        assert used <= cached
        assert cached == used  # and nothing it does not use


def test_a_part_instance_is_addressed_through_its_sheet():
    sheets = sch.build_sheets(_hdm(12), symbols_root=_SYMBOLS_ROOT)
    root = sheets[0][1]
    root_uuid = sexpr.unquote(sexpr.find(root, "uuid")[1])
    boxes = {sexpr.unquote(p[2]): sexpr.unquote(sexpr.find(b, "uuid")[1])
             for b in sexpr.find_all(root, "sheet") for p in sexpr.find_all(b, "property")
             if sexpr.unquote(p[1]) == "Sheetfile"}
    for name, node in sheets[1:]:
        for s in _symbols(node):
            path = sexpr.find(sexpr.find(sexpr.find(s, "instances"), "project"), "path")
            assert sexpr.unquote(path[1]) == f"/{root_uuid}/{boxes[name]}"
    for s in _symbols(root):
        path = sexpr.find(sexpr.find(sexpr.find(s, "instances"), "project"), "path")
        assert sexpr.unquote(path[1]) == f"/{root_uuid}"


def test_the_same_design_is_the_same_files():
    a = sch.build_sheets(_hdm(12), symbols_root=_SYMBOLS_ROOT)
    b = sch.build_sheets(_hdm(12), symbols_root=_SYMBOLS_ROOT)
    assert [(n, sexpr.dump_top(x)) for n, x in a] == [(n, sexpr.dump_top(x)) for n, x in b]


def _pack(sizes, page=(200.0, 150.0)):
    """Run the page packer over empty blocks of the given sizes."""
    blocks = [sch_layout.Block(title=f"B{i}", anchor=f"B{i}") for i in range(len(sizes))]
    measured = [(b, [], (0.0, 0.0, w, h), {}) for b, (w, h) in zip(blocks, sizes)]
    sch_layout._paged(measured, sizes, (10.0, 10.0), page, 2.54, 5.08)
    return blocks


def test_blocks_fill_a_page_in_rows_then_start_the_next():
    blocks = _pack([(80.0, 60.0)] * 6)
    # Two to a row, two rows to a page; in order, so an edit moves what
    # follows it and nothing before.
    assert [b.page for b in blocks] == [0, 0, 0, 0, 1, 1]
    for b in blocks:
        assert 10.0 <= b.x0 < b.x1 <= 10.0 + 200.0 and 10.0 <= b.y0 < b.y1 <= 10.0 + 150.0
    for i, a in enumerate(blocks):
        for b in blocks[i + 1:]:
            if a.page == b.page:
                assert a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0


def test_a_block_larger_than_a_page_has_a_page_to_itself():
    # It cannot be made to fit, and it is not split: its page is the smallest
    # standard sheet that holds it, and nothing shares it.
    blocks = _pack([(40.0, 30.0), (400.0, 30.0), (40.0, 30.0), (40.0, 30.0)])
    assert [b.page for b in blocks] == [0, 1, 2, 2]
    blocks = _pack([(400.0, 30.0), (40.0, 30.0), (40.0, 300.0)])
    assert [b.page for b in blocks] == [0, 1, 2]


# ------------------------------------------------------------------- files


def test_pages_are_written_in_a_folder_beside_the_root(tmp_path):
    root = sch.write(_hdm(12), tmp_path / "p_2026-01-01_000000Z.kicad_sch", symbols_root=_SYMBOLS_ROOT)
    assert root == tmp_path / "p_2026-01-01_000000Z.kicad_sch"
    folder = sch.sheets_dir(root)
    assert folder == tmp_path / "p_2026-01-01_000000Z-sheets"
    pages = sch.sheet_files(root)
    assert pages and all(p.is_file() and p.parent == folder for p in pages)
    assert [p.name for p in pages] == [f"p_2026-01-01_000000Z-p{n:02d}.kicad_sch"
                                       for n in range(2, len(pages) + 2)]
    assert sorted(folder.iterdir()) == sorted(pages)


def test_the_newest_schematic_is_the_root_never_a_page(tmp_path):
    # Stage 7, Stage 8, the router and the BOM check all take the last
    # *.kicad_sch by name. A page taken for the board would be checked alone:
    # an ERC with a fraction of the violations, reported as the board's.
    sch.write(_hdm(12), tmp_path / "p_core_2026-01-01_000000Z.kicad_sch", symbols_root=_SYMBOLS_ROOT)
    root = sch.write(_hdm(12), tmp_path / "p_core_2026-01-02_000000Z.kicad_sch", symbols_root=_SYMBOLS_ROOT)
    assert cli._newest_emitted(tmp_path, ".kicad_sch", "core") == root
    assert cli._newest_emitted(tmp_path, ".kicad_sch", None) == root
    # And by path, for a caller that searches folders too.
    assert sorted(tmp_path.rglob("*.kicad_sch"), reverse=True)[0] == root
    assert sorted((p.name for p in tmp_path.rglob("*.kicad_sch")), reverse=True)[0] == root.name


def test_writing_again_leaves_no_page_of_the_last_write(tmp_path):
    out = tmp_path / "t.kicad_sch"
    sch.write(_hdm(30), out, symbols_root=_SYMBOLS_ROOT)
    many = len(list(sch.sheets_dir(out).iterdir()))
    sch.write(_hdm(12), out, symbols_root=_SYMBOLS_ROOT)
    fewer = sch.sheet_files(out)
    assert len(fewer) < many
    assert sorted(sch.sheets_dir(out).iterdir()) == sorted(fewer)
    # Down to a design of one page, the folder goes with them.
    sch.write(_hdm(1), out, symbols_root=_SYMBOLS_ROOT)
    assert not sch.sheets_dir(out).exists()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_kicad_reads_the_pages_as_one_design(tmp_path):
    hdm = _hdm(12)
    root = sch.write(hdm, tmp_path / "t.kicad_sch", symbols_root=_SYMBOLS_ROOT)
    (tmp_path / "t.kicad_pro").write_text("{}")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(tmp_path / "n.xml"), str(root)], check=True, capture_output=True)
    import xml.etree.ElementTree as ET

    tree = ET.parse(tmp_path / "n.xml").getroot()
    got = {(n.get("ref"), n.get("pin")): net.get("name")
           for net in tree.iter("net") for n in net.iter("node")}
    want = {(r, str(p)): name for name, net in hdm["nets"].items() for r, p in net["pads"]}
    # Bare names: a net named for the sheet it is on ("/Page 2/SDA") would be
    # a different net on every page.
    assert {k: got.get(k) for k in want} == want
    assert sorted(c.get("ref") for c in tree.iter("comp")) == sorted(hdm["components"])

    # ERC runs on the root and reports every page.
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(tmp_path / "erc.json"), str(root)], check=True, capture_output=True)
    report = json.loads((tmp_path / "erc.json").read_text())
    assert len(report["sheets"]) == 1 + len(sch.sheet_files(root))
    kinds = {v["type"] for s in report["sheets"] for v in s["violations"]}
    assert not kinds & {"duplicate_reference", "pin_not_connected", "unannotated", "label_dangling"}


# --------------------------------------------------------------------- PDF


def _fake_cli(tmp_path, monkeypatch, body: str) -> None:
    exe = tmp_path / "bin" / "kicad-cli"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n" + body)
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(exe.parent))


def test_the_pdf_is_named_for_its_board():
    assert schematic_pdf.pdf_name() == "schematic.pdf"
    assert schematic_pdf.pdf_name("sb-ant") == "schematic.sb-ant.pdf"


def test_without_kicad_the_pdf_is_skipped_and_the_last_one_does_not_stay(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    out = tmp_path / "schematic.pdf"
    out.write_bytes(b"%PDF last run")
    r = schematic_pdf.export(tmp_path / "t.kicad_sch", out)
    assert r["skipped"] and not r["ok"] and "kicad-cli" in r["reason"]
    assert not out.exists()


def test_a_failed_export_says_why_and_leaves_no_pdf(tmp_path, monkeypatch):
    # Whether it left half a file or none: neither is this schematic.
    _fake_cli(tmp_path, monkeypatch, 'echo partial > "$5"\necho "Failed to load schematic" >&2\nexit 3\n')
    out = tmp_path / "schematic.pdf"
    out.write_bytes(b"%PDF last run")
    r = schematic_pdf.export(tmp_path / "t.kicad_sch", out)
    assert not r["ok"] and not r["skipped"] and r["pdf"] is None
    assert "Failed to load schematic" in r["reason"]
    assert not out.exists()


def test_a_success_exit_with_no_file_is_not_a_pdf(tmp_path, monkeypatch):
    _fake_cli(tmp_path, monkeypatch, "exit 0\n")
    out = tmp_path / "schematic.pdf"
    out.write_bytes(b"%PDF last run")
    r = schematic_pdf.export(tmp_path / "t.kicad_sch", out)
    assert not r["ok"] and not r["skipped"] and r["reason"]
    assert not out.exists()


def test_a_relative_output_folder_still_gets_its_pdf(tmp_path, monkeypatch):
    """The command runs from the schematic's folder, so a path relative to
    where the pipeline was started pointed at out/out/."""
    # The fake fails unless the schematic it is handed exists from where it runs.
    _fake_cli(tmp_path, monkeypatch, 'test -f "$6" || exit 4\nprintf "%%PDF-1.7" > "$5"\n')
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "t.kicad_sch").write_text("(kicad_sch)")
    monkeypatch.chdir(tmp_path)
    r = schematic_pdf.export(Path("out/t.kicad_sch"), Path("out/schematic.pdf"))
    assert r["ok"], r
    assert (tmp_path / "out" / "schematic.pdf").is_file()
    assert not (tmp_path / "out" / "out").exists()


def test_the_export_is_asked_of_the_root_and_reported(tmp_path, monkeypatch):
    _fake_cli(tmp_path, monkeypatch, 'echo "$@" > "$5.args"\nprintf "%%PDF-1.7" > "$5"\n')
    out = tmp_path / "schematic.core.pdf"
    r = schematic_pdf.export(tmp_path / "t.kicad_sch", out)
    assert r == {"ok": True, "skipped": False, "pdf": str(out), "bytes": 8, "reason": ""}
    assert (tmp_path / "schematic.core.pdf.args").read_text().split() == [
        "sch", "export", "pdf", "--output", str(out), str(tmp_path / "t.kicad_sch")]


def _stage6_hdm(n_ics: int) -> dict:
    hdm = _hdm(n_ics)
    hdm["project"] = {"name": "Paged", "board_id": "P-1", "dimensions": [50, 40],
                      "stackup": {"layers": 2, "thickness": 1.6, "finish": "HASL"}}
    hdm["net_classes"] = {"Default": {"trace_width": 0.2, "clearance": 0.15, "via_dia": 0.6, "via_drill": 0.3}}
    hdm["boundaries"] = {"board_outline": {"type": "rect", "start": [0, 0], "end": [50, 40],
                                           "layer": "Edge.Cuts", "width": 0.1}}
    for ref, comp in hdm["components"].items():
        comp["footprint"] = ("Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical" if ref.startswith("U")
                             else "Capacitor_SMD:C_0603_1608Metric" if ref.startswith("C")
                             else "Resistor_SMD:R_0603_1608Metric")
    return hdm


def test_stage6_records_the_pages_and_how_the_pdf_went(tmp_path, monkeypatch):
    _fake_cli(tmp_path, monkeypatch, 'echo "no such sheet" >&2\nexit 1\n')
    hdm_path = tmp_path / "hdm.yaml"
    hdm_path.write_text(yaml.safe_dump(_stage6_hdm(12)))
    out = tmp_path / "out"
    out.mkdir()
    (out / "schematic.core.pdf").write_bytes(b"%PDF last run")
    r = s6.run(hdm_path, out, stamp="2026-04-20_120000Z", board="core")
    # The compile stands; the PDF is absent and the report says why.
    assert r["sch"].is_file() and "pdf" not in r
    assert not (out / "schematic.core.pdf").exists()
    report = json.loads((out / "emitter_report.core.json").read_text())["schematic"]
    assert report["root"] == "Paged_core_2026-04-20_120000Z.kicad_sch"
    assert report["pages"] and all(
        p.startswith("Paged_core_2026-04-20_120000Z-sheets/Paged_core_2026-04-20_120000Z-p") for p in report["pages"])
    assert [out / p for p in report["pages"]] == sch.sheet_files(r["sch"])
    assert report["pdf"]["ok"] is False and "no such sheet" in report["pdf"]["reason"]

    _fake_cli_again = tmp_path / "bin" / "kicad-cli"
    _fake_cli_again.write_text('#!/bin/sh\nprintf "%%PDF-1.7" > "$5"\n')
    r = s6.run(hdm_path, out, stamp="2026-04-20_120000Z", board="core")
    assert r["pdf"] == out / "schematic.core.pdf" and r["pdf"].is_file()
    report = json.loads((out / "emitter_report.core.json").read_text())["schematic"]
    assert report["pdf"] == {"ok": True, "skipped": False, "pdf": "schematic.core.pdf", "bytes": 8, "reason": ""}

    # Not asked for is not kept from last time either.
    r = s6.run(hdm_path, out, stamp="2026-04-20_120000Z", board="core", pdf=False)
    assert "pdf" not in r and not (out / "schematic.core.pdf").exists()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_pdf_has_a_page_for_the_index_and_one_for_each_sheet(tmp_path):
    hdm_path = tmp_path / "hdm.yaml"
    hdm_path.write_text(yaml.safe_dump(_stage6_hdm(12)))
    r = s6.run(hdm_path, tmp_path / "out", stamp="2026-04-20_120000Z")
    data = r["pdf"].read_bytes()
    assert r["pdf"].name == "schematic.pdf" and data.startswith(b"%PDF")
    # Page objects, not the page tree: "/Type /Page" not followed by "s".
    import re

    assert len(re.findall(rb"/Type\s*/Page(?![s\w])", data)) == 1 + len(sch.sheet_files(r["sch"]))
