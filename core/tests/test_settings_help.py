"""The settings help: one entry for every setting the schema declares.

A form generated from project_config.v1.json shows each setting's label, help
and hint from project_config.help.v1.json. A setting added to the schema with
no entry would appear in the app as a bare key with nothing to say what it
does, which is the state the help file exists to end.
"""

from __future__ import annotations

from blpl.core import schema


def test_every_setting_the_schema_declares_has_help():
    paths, helped = set(schema.setting_paths()), set(schema.settings_help())
    assert paths - helped == set(), "settings with no help entry"


def test_no_help_entry_outlives_its_setting():
    paths, helped = set(schema.setting_paths()), set(schema.settings_help())
    assert helped - paths == set(), "help for settings the schema no longer has"


def test_each_entry_names_the_setting_and_says_what_it_does():
    allowed = {"label", "help", "hint", "unit", "default"}
    for path, entry in schema.settings_help().items():
        assert set(entry) <= allowed, path
        assert entry["label"].strip() and len(entry["label"]) <= 40, path
        assert all(isinstance(v, str) and v.strip() for v in entry.values()), path


def test_a_definition_is_walked_once_under_its_own_name():
    """routing.search and each routing.retry entry are the same definition:
    its keys are helped once, as $krt_search.*, not once per place."""
    paths = schema.setting_paths()
    assert "$krt_search.max_ripup" in paths
    assert not [p for p in paths if p.startswith(("routing.search.", "routing.retry[]."))]
    assert "net_classes.*.trace_width" in paths
    assert "routing.fanout[].escape" in paths
    assert "routing.fanout[].pads" in paths
    # A branch of a oneOf is still the setting's own structure.
    assert "boundaries.copper_zones[].net" in paths
    assert len(paths) == len(set(paths))
