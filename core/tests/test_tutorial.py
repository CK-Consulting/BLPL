"""The board in docs/tutorial.md has to work as the page says it does.

The tutorial's first example stopped passing `blpl doctor` when DOC-013 was
added, and nothing noticed: the page is prose, so no test read it. These read
the design and the settings out of the page and put them through the steps that
need neither a model nor KiCad.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from blpl.core import doctor, init_project

TUTORIAL = Path(__file__).resolve().parents[2] / "docs" / "tutorial.md"


def _design() -> str:
    found = re.findall(r"^````markdown\n(.*?)^````$", TUTORIAL.read_text(encoding="utf-8"), re.S | re.M)
    assert len(found) == 1, "the tutorial should hold exactly one design.md"
    return found[0]


def _yaml_blocks() -> list[str]:
    return re.findall(r"^```yaml\n(.*?)^```$", TUTORIAL.read_text(encoding="utf-8"), re.S | re.M)


def _summary(report: doctor.Report) -> str:
    return doctor.render_text(report).strip().splitlines()[-1]


def test_the_doctor_says_what_the_tutorial_says(tmp_path: Path) -> None:
    page = TUTORIAL.read_text(encoding="utf-8")
    (tmp_path / "design.md").write_text(_design(), encoding="utf-8")

    before = doctor.run(tmp_path)
    assert {f.code for f in before.findings} == {"DOC-007"}, doctor.render_text(before)
    assert _summary(before) in page

    init_project.write_config(tmp_path)
    after = doctor.run(tmp_path)
    assert not after.findings, doctor.render_text(after)
    assert _summary(after) in page


def test_the_mistakes_the_tutorial_suggests_are_caught(tmp_path: Path) -> None:
    design = _design()
    heading = "## Connector J_USB_C, USB-C receptacle"
    package = "Package_TO_SOT_SMD:SOT-23-5"
    assert heading in design and package in design
    pinout = re.search(r"^## U1 pinout\n.*?(?=^## )", design, re.S | re.M)
    assert pinout

    broken = {
        "DOC-002": design.replace(heading, "## USB-C receptacle pinout"),
        "DOC-013": design.replace(package, "SOT-23-5"),
        "DOC-011": design.replace(pinout.group(0), ""),
    }
    for code, text in broken.items():
        (tmp_path / "design.md").write_text(text, encoding="utf-8")
        assert code in {f.code for f in doctor.run(tmp_path).findings}, code


def test_init_takes_the_board_from_the_markdown_and_the_edits_fit_it(tmp_path: Path) -> None:
    (tmp_path / "design.md").write_text(_design(), encoding="utf-8")
    init_project.write_config(tmp_path)
    path = tmp_path / "project.yaml"
    text = path.read_text(encoding="utf-8")

    project = yaml.safe_load(text)["project"]
    assert project["name"] == "USBC_Tap"
    assert project["dimensions"] == [26.0, 20.0]
    assert project["stackup"]["layers"] == 2

    # Step 6 replaces one line and appends a block; both have to land in the
    # file `init` really writes.
    zones, placement = _yaml_blocks()
    assert text.count("  copper_zones: []\n") == 1
    edited = text.replace("  copper_zones: []\n", zones) + "\n" + placement
    config = yaml.safe_load(edited)
    assert config["boundaries"]["copper_zones"] == [{"net": "GND", "layer": "B.Cu", "pour": True}]
    assert config["placement"]["hints"] == {"J_USB_C": {"edge": "bottom"}, "J_OUT": {"edge": "top"}}
