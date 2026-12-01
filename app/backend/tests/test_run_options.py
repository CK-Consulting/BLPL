"""The switches a pipeline run accepts.

The app's runner passed `blpl run` no flag but the range and the board, so
re-resolving the BOM or skipping the simulations needed a shell. The options
here are those flags; what the server accepts and what the panel offers are
the one list.
"""

from __future__ import annotations

import argparse

import pytest

from app import run_options

ALL = ["stage0", "stage1", "stage2", "stage3", "stage4",
       "stage5", "stage6", "stage6a", "stage7", "stage8"]


def test_no_option_is_the_default_run():
    assert run_options.args_for([], ALL) == []


def test_options_become_their_flags_in_the_order_asked():
    assert run_options.args_for(["no_spice", "full"], ALL) == ["--no-spice", "--full"]
    assert run_options.args_for(["stage0_both"], ALL) == ["--stage0", "both"]


def test_a_repeat_is_one_request():
    assert run_options.args_for(["full", "full"], ALL) == ["--full"]


def test_an_unknown_option_is_refused_not_dropped():
    """Dropped, the run would start as the default run under a panel that
    showed the box ticked."""
    with pytest.raises(run_options.BadOptions, match="unknown run option"):
        run_options.args_for(["fulll"], ALL)


def test_an_option_whose_stage_the_run_does_not_reach_is_refused():
    with pytest.raises(run_options.BadOptions, match="does not reach"):
        run_options.args_for(["full"], ["stage5", "stage6"])
    with pytest.raises(run_options.BadOptions, match="does not reach"):
        run_options.args_for(["no_spice"], ["stage0", "stage1"])


def test_the_stage0_mode_counts_wherever_its_artifact_is_read():
    """--stage0 llm also makes Stages 1, 4 and 5 read the model's artifact,
    so it belongs to a run that starts after Stage 0 too."""
    assert run_options.args_for(["stage0_llm"], ["stage4", "stage5"]) == ["--stage0", "llm"]
    with pytest.raises(run_options.BadOptions):
        run_options.args_for(["stage0_llm"], ["stage6", "stage7"])


def test_two_of_one_group_are_refused():
    with pytest.raises(run_options.BadOptions, match="cannot both"):
        run_options.args_for(["stage0_llm", "stage0_both"], ALL)
    with pytest.raises(run_options.BadOptions, match="cannot both"):
        run_options.args_for(["lifecycle", "no_lifecycle"], ALL)


def test_every_option_is_a_flag_blpl_run_takes(monkeypatch, tmp_path):
    """An option naming a flag `run` does not have would fail every run that
    ticked it, at argument parsing, after the run was registered."""
    from blpl.core import cli

    seen = []
    monkeypatch.setattr(cli, "_cmd_run", lambda ns: seen.append(ns) or 0)
    for opt in run_options.OPTIONS:
        assert cli.main(["run", "--project-dir", str(tmp_path), *opt.args]) == 0, opt.id
    assert len(seen) == len(run_options.OPTIONS)
    assert isinstance(seen[0], argparse.Namespace)


def test_every_option_says_what_it_does():
    ids = [o.id for o in run_options.OPTIONS]
    assert len(ids) == len(set(ids))
    for opt in run_options.OPTIONS:
        public = opt.public()
        assert public["label"] and len(public["help"]) > 20, opt.id
        assert set(public["stages"]) <= set(ALL), opt.id
