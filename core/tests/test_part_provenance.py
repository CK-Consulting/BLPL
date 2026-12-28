"""A library symbol's pins carry a record of where each one came from."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from blpl.core import part_provenance as pp
from blpl.core.cli import main as cli_main

# (number, name, electrical type) — what a symbol says about a pin.
PINS = [("1", "VDD", "power_in"), ("2", "GND", "power_in"), ("3", "OUT", "output")]


def _pin(number: str, name: str, etype: str) -> str:
    return f'(pin {etype} line (at 0 0 0) (length 2.54) (name "{name}") (number "{number}"))'


def _symbol_text(name: str, units: dict[int, list[tuple[str, str, str]]], extends: str | None = None) -> str:
    if extends:
        return f'(symbol "{name}" (extends "{extends}") (property "Reference" "U" (at 0 0 0)))'
    subs = "".join(
        f'(symbol "{name}_{unit}_1" {" ".join(_pin(*p) for p in pins)})' for unit, pins in units.items()
    )
    return f'(symbol "{name}" (property "Reference" "U" (at 0 0 0)) {subs})'


def _symbol(root: Path, name: str = "U1", pins=PINS, *, lib: str = "Lib", units=None, extends=None) -> None:
    d = root / f"{lib}.kicad_symdir"
    d.mkdir(parents=True, exist_ok=True)
    body = _symbol_text(name, units or {1: list(pins)}, extends)
    (d / f"{name}.kicad_sym").write_text(f"(kicad_symbol_lib (version 20241209) {body})", encoding="utf-8")


def _entry(name: str, etype: str, **more) -> dict:
    return {"name": name, "type": etype, "status": "unknown", "source": None, **more}


def _body(name: str = "U1", pins=PINS, *, lib: str = "Lib", **more) -> dict:
    return {
        "schema": "part_provenance.v1",
        "part": f"{lib}:{name}",
        "kind": "symbol",
        "pins": {n: _entry(nm, t) for n, nm, t in pins},
        **more,
    }


def _record(root: Path, body: dict | str, name: str = "U1", *, lib: str = "Lib") -> Path:
    d = root / f"{lib}.provenance"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{name}.symbol.yaml"
    path.write_text(body if isinstance(body, str) else yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    return path


def _codes(report: dict) -> list[tuple[str, str | None]]:
    return [(f["code"], f.get("pin")) for part in report["parts"] for f in part["findings"]]


DOC = {"title": "U1 data sheet", "revision": "B", "sha256": "0" * 64, "page_count": "12"}


def test_a_record_that_agrees_with_its_symbol_passes_and_is_counted(tmp_path):
    _symbol(tmp_path)
    body = _body(documents={"datasheet": DOC})
    body["pins"]["1"].update(status="claimed", source={"document": "datasheet", "page": "4"})
    body["pins"]["2"].update(
        status="reviewed", source={"document": "datasheet", "page": "4", "section": "Table 2"},
        by="A. Reviewer", date="2026-01-02",
    )
    _record(tmp_path, body)

    report = pp.check_root(tmp_path)

    assert report["ok"] is True
    (part,) = report["parts"]
    assert part["part"] == "Lib:U1"
    assert part["record"] == "Lib.provenance/U1.symbol.yaml"
    assert part["pins"] == 3
    assert part["status"] == {"reviewed": 1, "claimed": 1, "unknown": 1, "unrecorded": 0}
    assert report["summary"]["status"] == part["status"]


def test_a_symbol_pin_the_record_leaves_out_is_a_finding(tmp_path):
    _symbol(tmp_path)
    body = _body()
    del body["pins"]["3"]
    _record(tmp_path, body)

    report = pp.check_root(tmp_path)

    assert report["ok"] is False
    assert _codes(report) == [("pin_not_recorded", "3")]


def test_a_recorded_pin_the_symbol_no_longer_has_is_a_finding(tmp_path):
    _symbol(tmp_path, pins=PINS[:2])
    _record(tmp_path, _body())

    assert _codes(pp.check_root(tmp_path)) == [("pin_not_in_symbol", "3")]


def test_editing_a_pin_without_its_record_is_caught(tmp_path):
    """The case this exists for: a pin retyped in the library, the record left
    saying what the data sheet was once read as saying."""
    _symbol(tmp_path, pins=[("1", "VDD", "power_in"), ("2", "VSS", "passive"), ("3", "OUT", "output")])
    _record(tmp_path, _body())

    report = pp.check_root(tmp_path)

    assert _codes(report) == [("name_differs", "2"), ("type_differs", "2")]
    message = report["parts"][0]["findings"][0]["message"]
    assert "GND" in message and "VSS" in message


def test_pins_on_every_unit_must_be_recorded(tmp_path):
    _symbol(tmp_path, units={1: PINS[:2], 2: PINS[2:]})
    body = _body(pins=PINS[:2])
    _record(tmp_path, body)

    assert _codes(pp.check_root(tmp_path)) == [("pin_not_recorded", "3")]


def test_a_derived_symbol_is_checked_against_its_parents_pins(tmp_path):
    _symbol(tmp_path, "BASE")
    _symbol(tmp_path, "U1", extends="BASE")
    _record(tmp_path, _body("BASE"), "BASE")
    body = _body("U1")
    body["pins"]["3"]["name"] = "Q"
    _record(tmp_path, body, "U1")

    report = pp.check_root(tmp_path)

    assert [p["pins"] for p in report["parts"]] == [3, 3]
    assert _codes(report) == [("name_differs", "3")]


def test_a_source_must_name_a_document_the_record_defines(tmp_path):
    _symbol(tmp_path)
    body = _body(documents={"datasheet": DOC})
    body["pins"]["1"].update(status="claimed", source={"document": "manual", "page": "2"})
    _record(tmp_path, body)

    assert _codes(pp.check_root(tmp_path)) == [("unknown_document", "1")]


def test_status_and_source_must_say_the_same_thing(tmp_path):
    _symbol(tmp_path)
    body = _body(documents={"datasheet": DOC})
    body["pins"]["1"].update(status="claimed")  # claims a source, gives none
    body["pins"]["2"].update(source={"document": "datasheet"})  # gives one, says unknown
    _record(tmp_path, body)

    assert _codes(pp.check_root(tmp_path)) == [("status_source_mismatch", "1"), ("status_source_mismatch", "2")]


def test_a_reviewed_pin_needs_a_page_a_reviewer_a_date_and_a_pinned_document(tmp_path):
    _symbol(tmp_path)
    body = _body(documents={"datasheet": DOC, "web": {"title": "product page", "url": "https://example.com/u1"}})
    body["pins"]["1"].update(status="reviewed", source={"document": "datasheet"}, by="A. Reviewer", date="2026-01-02")
    body["pins"]["2"].update(status="reviewed", source={"document": "datasheet", "page": "4"})
    body["pins"]["3"].update(status="reviewed", source={"document": "web", "page": "1"}, by="A. Reviewer", date="2026-01-02")
    _record(tmp_path, body)

    report = pp.check_root(tmp_path)

    assert _codes(report) == [
        ("page_required", "1"),
        ("review_unsigned", "2"),
        ("document_not_pinned", "3"),
    ]
    # A review that does not stand is not counted as one: the summary must not
    # say three pins are reviewed in the same breath as saying none of them is.
    assert report["summary"]["status"] == {"reviewed": 0, "claimed": 0, "unknown": 3, "unrecorded": 0}


def test_a_page_beyond_the_end_of_the_document_is_a_finding(tmp_path):
    _symbol(tmp_path)
    body = _body(documents={"datasheet": DOC})
    body["pins"]["1"].update(status="claimed", source={"document": "datasheet", "page": "13"})
    _record(tmp_path, body)

    assert _codes(pp.check_root(tmp_path)) == [("page_out_of_range", "1")]


def test_a_kept_document_must_exist_and_match_its_recorded_hash(tmp_path):
    _symbol(tmp_path)
    kept = tmp_path / "Lib.source" / "U1"
    kept.mkdir(parents=True)
    (kept / "u1.pdf").write_bytes(b"%PDF-1.7 the data sheet")
    good = hashlib.sha256(b"%PDF-1.7 the data sheet").hexdigest()

    def run(doc: dict) -> list:
        _record(tmp_path, _body(documents={"datasheet": {"title": "U1 data sheet", **doc}}))
        return [f["code"] for p in pp.check_root(tmp_path)["parts"] for f in p["findings"]]

    assert run({"sha256": good, "kept": "Lib.source/U1/u1.pdf"}) == []
    assert run({"sha256": "1" * 64, "kept": "Lib.source/U1/u1.pdf"}) == ["kept_differs"]
    assert run({"sha256": good, "kept": "Lib.source/U1/gone.pdf"}) == ["kept_missing"]
    assert run({"kept": "Lib.source/U1/u1.pdf"}) == ["document_not_pinned"]


def test_a_kept_path_cannot_leave_the_library_root(tmp_path):
    root = tmp_path / "root"
    _symbol(root)
    (tmp_path / "outside.pdf").write_bytes(b"x")
    doc = {"title": "U1 data sheet", "sha256": hashlib.sha256(b"x").hexdigest(), "kept": "../outside.pdf"}
    _record(root, _body(documents={"datasheet": doc}))

    assert [c for c, _ in _codes(pp.check_root(root))] == ["kept_outside_root"]


def test_a_record_filed_under_the_wrong_part_is_a_finding(tmp_path):
    _symbol(tmp_path)
    _record(tmp_path, _body("U2"))

    assert [c for c, _ in _codes(pp.check_root(tmp_path))] == ["wrong_part"]


def test_a_symbol_without_a_record_is_counted_and_fails_only_when_records_are_required(tmp_path):
    _symbol(tmp_path)

    report = pp.check_root(tmp_path)
    assert report["ok"] is True
    assert report["parts"][0]["record"] is None
    assert report["summary"]["status"]["unrecorded"] == 3
    assert report["summary"]["with_record"] == 0

    strict = pp.check_root(tmp_path, require_records=True)
    assert strict["ok"] is False
    assert _codes(strict) == [("no_record", None)]


def test_a_record_with_no_symbol_behind_it_is_a_finding(tmp_path):
    _symbol(tmp_path)
    _record(tmp_path, _body())
    _record(tmp_path, _body("GONE"), "GONE")
    (tmp_path / "Lib.provenance" / "notes.yaml").write_text("x: 1\n", encoding="utf-8")

    report = pp.check_root(tmp_path)

    assert report["ok"] is False
    assert sorted((p["part"], f["code"]) for p in report["parts"] for f in p["findings"]) == [
        ("Lib.provenance/GONE.symbol.yaml", "orphan_record"),
        ("Lib.provenance/notes.yaml", "unrecognised_record"),
    ]


def test_symbols_in_a_flat_library_file_are_checked_too(tmp_path):
    lib = tmp_path / "Flat.kicad_sym"
    lib.write_text(
        f"(kicad_symbol_lib (version 20241209) {_symbol_text('U1', {1: PINS})} {_symbol_text('U2', {1: PINS[:1]})})",
        encoding="utf-8",
    )
    body = _body("U2", PINS[:1], lib="Flat")
    body["pins"]["1"]["type"] = "passive"
    _record(tmp_path, body, "U2", lib="Flat")

    report = pp.check_root(tmp_path)

    assert [(p["part"], p["pins"], p["record"] is not None) for p in report["parts"]] == [
        ("Flat:U1", 3, False),
        ("Flat:U2", 1, True),
    ]
    assert _codes(report) == [("type_differs", "1")]


def test_a_flat_library_is_parsed_once_however_many_symbols_it_holds(tmp_path, monkeypatch):
    """Each symbol used to re-read and re-parse the whole file, and a derived
    one parsed it again for its parent, so a check grew with the square of the
    library: 1,000 one-pin symbols took 46 seconds (Codex, PR #222)."""
    from blpl.emitter import sexpr

    names = [f"U{i}" for i in range(1, 7)]
    body = " ".join(_symbol_text(n, {1: PINS}) for n in names) + " " + _symbol_text("D1", {}, extends="U1")
    (tmp_path / "Flat.kicad_sym").write_text(f"(kicad_symbol_lib (version 20241209) {body})", encoding="utf-8")
    parsed: list[int] = []
    real = sexpr.parse
    monkeypatch.setattr(sexpr, "parse", lambda text: parsed.append(len(text)) or real(text))

    report = pp.check_root(tmp_path)

    assert [(p["part"], p["pins"]) for p in report["parts"]] == [(f"Flat:{n}", 3) for n in [*names, "D1"]]
    assert len(parsed) == 1


def test_a_record_that_cannot_be_read_is_one_finding_not_a_crash(tmp_path):
    _symbol(tmp_path)
    _symbol(tmp_path, "U2")
    _record(tmp_path, "pins: [unclosed\n")
    bad = _body("U2")
    bad["pins"]["1"]["status"] = "certain"
    bad["extra"] = "field"
    _record(tmp_path, bad, "U2")

    report = pp.check_root(tmp_path)

    assert _codes(report) == [("unreadable_record", None), ("unreadable_record", None)]
    assert "certain" in report["parts"][1]["findings"][0]["message"]
    assert report["summary"]["status"]["unrecorded"] == 6


def test_a_pin_written_twice_is_refused_rather_than_the_second_winning(tmp_path):
    """YAML keeps the last of two equal keys and says nothing. Two entries for
    one pin are two claims, and silently dropping one hides a disagreement."""
    _symbol(tmp_path, pins=PINS[:1])
    _record(
        tmp_path,
        "schema: part_provenance.v1\n"
        "part: Lib:U1\n"
        "kind: symbol\n"
        "pins:\n"
        "  1: {name: VDD, type: power_in, status: unknown, source: null}\n"
        "  1: {name: VCC, type: power_in, status: unknown, source: null}\n",
    )

    report = pp.check_root(tmp_path)

    assert _codes(report) == [("unreadable_record", None)]
    assert "twice" in report["parts"][0]["findings"][0]["message"]


def test_a_symbol_that_cannot_be_read_is_one_finding_whatever_its_record_says(tmp_path):
    _symbol(tmp_path)
    _record(tmp_path, _body())
    (tmp_path / "Lib.kicad_symdir" / "U1.kicad_sym").write_text('(kicad_symbol_lib (symbol "U1"', encoding="utf-8")

    report = pp.check_root(tmp_path)

    assert _codes(report) == [("unreadable_symbol", None)]
    assert report["parts"][0]["record"] == "Lib.provenance/U1.symbol.yaml"


def test_values_are_read_as_written_not_as_yaml_guesses_them(tmp_path):
    """YAML would read ``1.10`` as the number 1.1, a bare date as a date object
    and ``1:`` as an integer key. A record that changes a revision on the way
    in is worse than no record."""
    _symbol(tmp_path)
    _record(
        tmp_path,
        "schema: part_provenance.v1\n"
        "part: Lib:U1\n"
        "kind: symbol\n"
        "documents:\n"
        "  datasheet: {title: U1 data sheet, revision: 1.10, date: 2026-01-02, page_count: 12, sha256: " + "0" * 64 + "}\n"
        "pins:\n"
        "  1: {name: VDD, type: power_in, status: claimed, source: {document: datasheet, page: 4}}\n"
        "  2: {name: GND, type: power_in, status: unknown, source: null}\n"
        "  3: {name: OUT, type: output, status: unknown, source: ~}\n",
    )

    record = pp.load_record(tmp_path / "Lib.provenance" / "U1.symbol.yaml")

    assert record["documents"]["datasheet"]["revision"] == "1.10"
    assert record["documents"]["datasheet"]["date"] == "2026-01-02"
    assert sorted(record["pins"]) == ["1", "2", "3"]
    assert record["pins"]["2"]["source"] is None and record["pins"]["3"]["source"] is None
    assert pp.check_root(tmp_path)["ok"] is True


def test_the_command_prints_the_coverage_and_fails_on_a_finding(tmp_path, capsys):
    _symbol(tmp_path)
    _record(tmp_path, _body())
    assert cli_main(["part-provenance", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "1 symbol, 1 with a record" in out
    assert "3 pins" in out and "3 unknown" in out

    _symbol(tmp_path, pins=PINS[:2])
    assert cli_main(["part-provenance", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "Lib:U1" in out and "pin 3" in out and "pin_not_in_symbol" in out

    assert cli_main(["part-provenance", str(tmp_path), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report[0]["ok"] is False and report[0]["summary"]["findings"] == 1


def test_the_command_can_require_a_record_for_every_symbol(tmp_path, capsys):
    _symbol(tmp_path)
    assert cli_main(["part-provenance", str(tmp_path)]) == 0
    assert cli_main(["part-provenance", str(tmp_path), "--require-records"]) == 1
    assert "no_record" in capsys.readouterr().out
