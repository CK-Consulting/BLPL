"""A save through the form changes the values and nothing else.

project.yaml is hand-written as often as not, and its comments are where the
reasons live. Every save used to dump the file afresh from its parsed values,
so one field changed in the board panel deleted every comment in the file.
"""

from __future__ import annotations

import copy

import pytest

pytest.importorskip("ruamel.yaml")
import yaml

from app import board_config

TEXT = """\
# Pet collar, rev 0.
project:
  name: collar
  dimensions: [58.5, 25]   # from the enclosure drawing
  stackup:
    layers: 6
net_classes:
  # Via 0.5/0.3: a 0.6 mm via clears the BGA's pads by only 0.14 mm.
  Default: {trace_width: 0.2, clearance: 0.15, via_dia: 0.5, via_drill: 0.3}
routing:
  retry:
    # First, because it is the one that closes this board.
    - {mps_reverse_rounds: true, max_ripup: 6}
    - {mps_reverse_rounds: true, heuristic_weight: 1.9}
"""


def _config() -> dict:
    return yaml.safe_load(TEXT)


def test_an_unchanged_config_is_written_back_byte_for_byte():
    assert board_config.render(_config(), onto=TEXT) == TEXT


def test_a_changed_value_keeps_every_comment():
    config = _config()
    config["project"]["stackup"]["layers"] = 4
    out = board_config.render(config, onto=TEXT)
    assert yaml.safe_load(out) == config
    for comment in ("# Pet collar, rev 0.", "# from the enclosure drawing",
                    "# Via 0.5/0.3", "# First, because it is the one"):
        assert comment in out
    assert "layers: 4" in out


def test_an_entry_added_to_a_list_keeps_the_comments_on_the_rest():
    config = _config()
    config["routing"]["retry"].append({"ordering": "inside_out"})
    out = board_config.render(config, onto=TEXT)
    assert yaml.safe_load(out) == config
    assert "# First, because it is the one" in out


def test_a_key_removed_and_a_key_added():
    config = _config()
    del config["routing"]
    config["placement"] = {"edge_margin": 0.5}
    out = board_config.render(config, onto=TEXT)
    assert yaml.safe_load(out) == config
    assert "# Via 0.5/0.3" in out and "retry" not in out


def test_what_is_written_is_always_what_was_validated():
    """Whatever the edit, the text parses to exactly the config given."""
    base = _config()
    edits = []
    c = copy.deepcopy(base); c["net_classes"]["Default"] = {"trace_width": 0.15}; edits.append(c)
    c = copy.deepcopy(base); c["routing"]["retry"] = []; edits.append(c)
    c = copy.deepcopy(base); c["routing"]["retry"].reverse(); edits.append(c)
    c = copy.deepcopy(base); c["project"]["dimensions"] = [60, 25]; edits.append(c)
    c = copy.deepcopy(base); c["net_classes"] = "oops"; edits.append(c)
    for config in edits:
        assert yaml.safe_load(board_config.render(config, onto=TEXT)) == config


def test_text_that_cannot_be_kept_falls_back_to_a_plain_dump():
    config = _config()
    for broken in ("- a\n- list\n", "key: [unclosed\n", ""):
        out = board_config.render(config, onto=broken)
        assert yaml.safe_load(out) == config
        assert out.startswith(board_config.HEADER)


def test_a_new_file_gets_the_header():
    assert board_config.render(_config()).startswith(board_config.HEADER)


def test_lists_stay_indented_the_way_the_file_indents_them():
    """A file whose dashes sit under their keys keeps them there: written the
    other way, the first save moved every list in it by two columns."""
    flush = "project:\n  name: p\n  dimensions:\n  - 30\n  - 35\nassembly:\n  dnp:\n  - R1\n  - R2\n"
    config = yaml.safe_load(flush)
    config["assembly"]["dnp"].append("R3")
    assert board_config.render(config, onto=flush) == flush + "  - R3\n"
    indented = flush.replace("\n  - ", "\n    - ")
    config = yaml.safe_load(indented)
    config["assembly"]["dnp"].append("R3")
    assert board_config.render(config, onto=indented) == indented + "    - R3\n"
