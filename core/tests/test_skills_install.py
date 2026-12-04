"""`blpl skills` — installing the Claude Code skill set into a project.

Unit tests drive skills_install against a fabricated kicad-happy tree so they
don't couple to the submodule's contents; one discovery test uses the real
submodule and skips when it isn't checked out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from blpl.core import skills_install


@pytest.fixture
def fake_source(tmp_path: Path) -> Path:
    """A minimal kicad-happy-shaped tree: skills/<name>/SKILL.md + extras."""
    base = tmp_path / "kicad-happy"
    for name in ("kicad", "emc", "digikey"):
        d = base / "skills" / name
        (d / "scripts").mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\n---\nguidance\n")
        (d / "scripts" / "tool.py").write_text("print('hi')\n")
    # A directory without SKILL.md must not be offered as a skill.
    (base / "skills" / "not-a-skill").mkdir()
    return base


def test_available_lists_package_and_source_skills(fake_source) -> None:
    avail = skills_install.available(fake_source)
    assert "hardware-design" in avail  # ships inside the blpl package
    assert {"kicad", "emc", "digikey"} <= set(avail)
    assert "not-a-skill" not in avail


def test_install_copies_skill_with_provenance_marker(tmp_path, fake_source) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    result = skills_install.install(proj, ["kicad", "hardware-design"], source=fake_source)
    assert sorted(result.installed) == ["hardware-design", "kicad"]

    dest = proj / ".claude" / "skills" / "kicad"
    assert (dest / "SKILL.md").exists()
    assert (dest / "scripts" / "tool.py").exists()  # the whole tree travels
    assert (dest / ".blpl-installed").exists()      # provenance marker


def test_install_refuses_to_clobber_without_force(tmp_path, fake_source) -> None:
    """A project may carry a hand-edited copy; overwriting it silently would be
    quiet data loss. Untouched without --force, replaced with it."""
    proj = tmp_path / "proj"
    hand_edited = proj / ".claude" / "skills" / "kicad"
    hand_edited.mkdir(parents=True)
    (hand_edited / "SKILL.md").write_text("my local tweaks\n")

    result = skills_install.install(proj, ["kicad"], source=fake_source)
    assert result.skipped == ["kicad"] and not result.installed
    assert (hand_edited / "SKILL.md").read_text() == "my local tweaks\n"

    result = skills_install.install(proj, ["kicad"], source=fake_source, force=True)
    assert result.refreshed == ["kicad"]
    assert "guidance" in (hand_edited / "SKILL.md").read_text()


def test_unknown_skills_are_reported_not_ignored(tmp_path, fake_source) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    result = skills_install.install(proj, ["kicad", "nonesuch"], source=fake_source)
    assert result.unknown == ["nonesuch"]
    assert result.installed == ["kicad"]


def test_installed_reports_marker_state(tmp_path, fake_source) -> None:
    proj = tmp_path / "proj"
    skills_install.install(proj, ["kicad"], source=fake_source)
    # A skill someone put there by hand, no marker.
    hand = proj / ".claude" / "skills" / "own-skill"
    hand.mkdir(parents=True)
    (hand / "SKILL.md").write_text("mine\n")

    state = skills_install.installed(proj)
    assert state == {"kicad": True, "own-skill": False}


def test_default_set_is_review_oriented(fake_source) -> None:
    """Sourcing/fab skills activate on broad vocabulary; they stay opt-in."""
    assert "hardware-design" in skills_install.DEFAULT_SET
    assert "kicad" in skills_install.DEFAULT_SET
    assert "digikey" not in skills_install.DEFAULT_SET


def test_real_submodule_discovery() -> None:
    repo_kh = Path(__file__).resolve().parents[1] / "kicad-happy"
    if not (repo_kh / "skills" / "kicad" / "SKILL.md").exists():
        pytest.skip("kicad-happy submodule not checked out")
    avail = skills_install.available()
    assert "kicad" in avail and "emc" in avail


# --- the packaged design and review rules ---------------------------------

_PACKAGED = Path(skills_install.__file__).resolve().parent.parent / "skills"


def _skill(name: str) -> str:
    return (_PACKAGED / name / "SKILL.md").read_text(encoding="utf-8")


def test_every_packaged_skill_is_offered_and_installed_by_default() -> None:
    """A skill directory added to the package and left out of a list of names
    was offered to the app's chat agent (which lists the directory) and to
    nobody running `blpl skills install`."""
    on_disk = {d.name for d in _PACKAGED.iterdir() if (d / "SKILL.md").exists()}
    assert "enclosure-design" in on_disk
    assert on_disk <= set(skills_install.available(source=Path("/nonexistent")))
    assert on_disk <= set(skills_install.DEFAULT_SET)


def test_packaged_skills_name_themselves_as_their_directory() -> None:
    for d in _PACKAGED.iterdir():
        if (d / "SKILL.md").exists():
            head = (d / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
            assert f"name: {d.name}\n" in head and "description: " in head, d.name


def test_the_21_rules_each_have_a_home() -> None:
    """One phrase per rule of the source list, in the skill that carries it.
    The list was mapped onto four skills; a later edit that drops a rule from
    one of them should fail here, not go unnoticed."""
    homes = {
        "protection-circuits": [
            "Schottky",                      # 9 input protection
            "metal a person",                # 13 ESD beyond connectors
            "thermistor input",              # 2 charger and protection
            "Defined state at reset",        # 3 floating gate
            "Mains",                         # 1 AC-to-DC
            "Readout protection",            # 16
            "signed, recoverable update",    # 10
            "No password shared",            # 5
            "never from\n  an interrupt",    # 20 watchdog
        ],
        "hardware-design": [
            "pre-certified module, not a bare chip",   # 6
            "sleep-current budget",                    # 18
            "DC-bias curve",                           # 11
            "Test points are part of the design",      # 19
            "No star ground",                          # 14
            "connectors go on one edge",               # 21
        ],
        "routed-board-review": [
            "Look at the ground layer alone",          # 7
            "Stitching vias",                          # 17
            "Antenna keep-out",                        # 8
            "Test points",                             # 19
        ],
        "enclosure-design": [
            "fewest separate plastic pieces",          # 4
            "undercut",                                # 12
            "snap fit tuned on a 3D printer",          # 15
            "Connector positions",                     # 21
            "screws and standoffs",                    # 8
        ],
    }
    for name, phrases in homes.items():
        text = _skill(name)
        assert "Predictable Designs" in text, name
        for phrase in phrases:
            assert phrase in text, (name, phrase)
    for name in ("protection-circuits", "routed-board-review", "enclosure-design"):
        assert "ACKNOWLEDGMENTS.md" in _skill(name)


def test_review_rule_ids_the_skills_cite_exist() -> None:
    """A skill that sends a reviewer to look for VS-001 is wrong in a quiet way
    if no analyzer reports VS-001: the finding is never there, and that reads
    as a clean board."""
    import re

    core = Path(skills_install.__file__).resolve().parents[2]
    kh = core / "kicad-happy" / "skills"
    if not (kh / "emc" / "scripts").is_dir():
        pytest.skip("kicad-happy submodule not checked out")
    sources = "".join(
        p.read_text(encoding="utf-8", errors="replace")
        for root in (kh, core / "blpl" / "core")
        for p in root.rglob("*.py")
    )
    for name in ("hardware-design", "routed-board-review", "enclosure-design",
                 "protection-circuits"):
        for rule in sorted(set(re.findall(r"\b[A-Z]{2}-\d{3}\b", _skill(name)))):
            assert f'"{rule}"' in sources or f"'{rule}'" in sources, (name, rule)
