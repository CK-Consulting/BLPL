"""Tunable settings: a bad value falls back to the default instead of stopping
the service, and each start says what it started with and where from."""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import adminconfig, knobs  # noqa: E402

MiB = 1024 * 1024


def test_an_unset_or_blank_value_is_the_default():
    for env in ({}, {"BLPL_UPLOAD_MAX_MB": ""}, {"BLPL_UPLOAD_MAX_MB": "   "}):
        r = knobs.read("BLPL_UPLOAD_MAX_MB", env)
        assert (r.value, r.refused) == (100, None)


def test_a_usable_value_is_used():
    assert knobs.number("BLPL_UPLOAD_MAX_MB", {"BLPL_UPLOAD_MAX_MB": " 400 "}) == 400
    assert knobs.number("BLPL_FETCH_DEADLINE_S", {"BLPL_FETCH_DEADLINE_S": "7.5"}) == 7.5
    assert isinstance(knobs.number("BLPL_UPLOAD_MAX_MB", {}), int)


@pytest.mark.parametrize("raw, why", [
    ("lots", "not a whole number"), ("2.5", "not a whole number"),
    ("0", "below"), ("-3", "below"), ("501", "above"),
])
def test_an_unusable_value_is_the_default_with_the_reason_kept(raw, why):
    """It used to be int(os.environ[...]) at import: a typo stopped the service."""
    r = knobs.read("BLPL_UPLOAD_MAX_MB", {"BLPL_UPLOAD_MAX_MB": raw})
    assert r.value == 100 and r.raw == raw and why in r.refused


def test_a_budget_given_in_the_wrong_unit_does_not_refuse_every_attachment():
    """256, meant as megabytes: as bytes it would start cleanly and then turn
    away any attachment at all."""
    r = knobs.read("BLPL_ATTACHMENT_BUDGET_BYTES", {"BLPL_ATTACHMENT_BUDGET_BYTES": "256"})
    assert r.value == 16 * MiB and "below" in r.refused


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf"])
def test_a_number_that_is_not_finite_is_refused(raw):
    assert knobs.read("BLPL_FETCH_DEADLINE_S", {"BLPL_FETCH_DEADLINE_S": raw}).value == 120


def test_every_tunable_default_is_inside_its_own_range_and_is_the_one_shown():
    for k in knobs.KNOBS.values():
        assert k.lowest <= k.default <= k.highest, k.name
        assert adminconfig.BY_NAME[k.name].default == knobs.show(k.default), k.name
        live = adminconfig.BY_NAME[k.name].live
        if live:
            assert live == (k.lowest, k.highest), k.name


def test_the_workspace_idle_time_survives_an_empty_or_bad_value(tmp_path):
    from app.sandbox import jobs

    base = {"BLPL_SANDBOX_HOST_PROJECTS": "/srv/blpl/projects"}
    for raw in ("", "soon", "0"):
        cfg = jobs.WorkspaceRunConfig.from_env({**base, "BLPL_SANDBOX_IDLE_S": raw})
        assert cfg.idle_after_s == 3600.0
    assert jobs.WorkspaceRunConfig.from_env({**base, "BLPL_SANDBOX_IDLE_S": "900"}).idle_after_s == 900.0


def _rows(env):
    return {r["name"]: r for r in adminconfig.effective(env)}


def test_a_default_the_compose_file_filled_in_is_not_called_supplied():
    env = {"BLPL_UPLOAD_MAX_MB": "400", "BLPL_FETCH_MAX_MB": "50",
           "BLPL_SUPPLIED": " BLPL_UPLOAD_MAX_MB  "}
    rows = _rows(env)
    assert (rows["BLPL_UPLOAD_MAX_MB"]["value"], rows["BLPL_UPLOAD_MAX_MB"]["source"]) == ("400", "environment")
    assert (rows["BLPL_FETCH_MAX_MB"]["value"], rows["BLPL_FETCH_MAX_MB"]["source"]) == ("50", "default")
    # Started some other way, nothing says which were chosen: set is supplied.
    assert _rows({"BLPL_FETCH_MAX_MB": "50"})["BLPL_FETCH_MAX_MB"]["source"] == "environment"


def test_a_limit_an_override_file_set_outright_is_supplied():
    """An override file's environment names nothing in BLPL_SUPPLIED, so a
    limit raised there was reported as a default."""
    rows = _rows({"BLPL_UPLOAD_MAX_MB": "400", "BLPL_FETCH_MAX_MB": "50", "BLPL_SUPPLIED": ""})
    assert rows["BLPL_UPLOAD_MAX_MB"]["source"] == "environment"
    assert rows["BLPL_FETCH_MAX_MB"]["source"] == "default"


def test_a_refused_value_is_not_shown_as_the_one_in_force():
    row = _rows({"BLPL_ATTACHMENT_BUDGET_BYTES": "256",
                 "BLPL_SUPPLIED": "BLPL_ATTACHMENT_BUDGET_BYTES"})["BLPL_ATTACHMENT_BUDGET_BYTES"]
    assert (row["value"], row["source"], row["deployment_value"]) == ("16777216", "default", "16777216")
    assert row["refused"].startswith("256: below")


def test_the_start_report_names_each_value_and_where_it_came_from():
    env = {"BLPL_UPLOAD_MAX_MB": "400", "BLPL_FETCH_MAX_MB": "50", "BLPL_LOG_LEVEL": "PERF",
           "BLPL_ATTACHMENT_BUDGET_BYTES": "256", "BLPL_SUPER_ADMIN": "boss@example.com",
           "BLPL_SUPPLIED": "BLPL_UPLOAD_MAX_MB BLPL_ATTACHMENT_BUDGET_BYTES BLPL_SUPER_ADMIN"}
    lines = adminconfig.start_report(env)
    text = [line for _, line in lines]
    assert "setting BLPL_UPLOAD_MAX_MB=400 (supplied)" in text
    assert "setting BLPL_FETCH_MAX_MB=50 (default)" in text
    assert "setting BLPL_LOG_LEVEL=PERF (default)" in text
    # A tunable is reported even when this service was not passed it.
    assert "setting BLPL_FETCH_MAX_PER_RUN=2 (default)" in text
    refused = [(lvl, line) for lvl, line in lines if "BLPL_ATTACHMENT_BUDGET_BYTES" in line]
    assert refused == [(logging.WARNING,
                        "setting BLPL_ATTACHMENT_BUDGET_BYTES=16777216 (default; the supplied "
                        "value was refused: 256: below the lowest allowed, 1048576)")]
    # An address is not written to a log, and a setting this service was not
    # passed is not reported as unset.
    assert "setting BLPL_SUPER_ADMIN=(set) (supplied)" in text
    assert not any("example.com" in line for line in text)
    assert not any("BLPL_PUBLIC_URL" in line for line in text)


def test_a_report_that_cannot_be_made_does_not_stop_the_start(monkeypatch, caplog):
    monkeypatch.setattr(adminconfig, "start_report", lambda: 1 / 0)
    with caplog.at_level(logging.INFO):
        adminconfig.log_start("backend")
    assert "could not report" in caplog.text


def test_the_compose_file_names_every_setting_it_takes_from_the_environment():
    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    if not compose.is_file():
        pytest.skip("the compose file is not beside the backend here")
    text = compose.read_text()
    for start, end in (("\n  backend:\n", "\n  worker:\n"), ("\n  worker:\n", "\n  frontend:\n")):
        section = text[text.index(start):text.index(end)]
        taken = {s.name for s in adminconfig.SETTINGS
                 if re.search(rf"^\s+- {s.name}=\$\{{{s.name}[:}}]", section, re.M)}
        (line,) = re.findall(r'^\s+- "BLPL_SUPPLIED=(.*)"$', section, re.M)
        assert set(re.findall(r"\$\{(\w+):\+(\w+)\}", line)) == {(n, n) for n in taken}, start
