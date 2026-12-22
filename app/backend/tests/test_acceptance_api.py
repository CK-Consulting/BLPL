"""Accepting a finding over HTTP: the file it writes and the verdict it moves."""

from __future__ import annotations

import json

import pytest
import yaml
from conftest import init_body

from test_acceptance import CLEARANCE, OPEN, SILK, VIA, _items

REASON = "The label is clipped beside its own pads and stays legible on the board."
ERR_REASON = "The fab confirmed in writing that it builds this pad pair at 0.09 mm."


@pytest.fixture()
def board(unlocked):
    """A project whose last Stage 7 found two warnings and one error."""
    import app.main as main
    from blpl.core import stage7_validate as s7

    unlocked.post("/api/projects/init", json=init_body("mine"))
    proj = main.PROJECTS_ROOT / "mine"
    (proj / "project.yaml").write_text(
        "# the board\nproject:\n  name: mine\n  dimensions: [30.0, 35.0]  # mm\n")
    pipe = proj / ".pipeline"
    pipe.mkdir(exist_ok=True)
    drc = {"violations": [SILK, VIA, CLEARANCE], "unconnected_items": [], "schematic_parity": []}
    (pipe / "drc_report.json").write_text(json.dumps(drc))
    (pipe / "erc_report.json").write_text(json.dumps({"sheets": []}))
    report = {"klc_symbols": {"ok": True, "skipped": True}, "coverage": {"ok": True, "skipped": True},
              "erc": {"ok": True, "skipped": False, "exit_code": 0, "violation_count": 0},
              "drc": {"ok": False, "skipped": False, "exit_code": 5, "violation_count": 3}}
    (pipe / "validation_report.json").write_text(json.dumps(report))
    s7.reapply_accept(proj, project_config=None)
    return unlocked, proj


def _ref(v, check="drc"):
    return {"check": check, "type": v["type"], "items": _items(v)}


def _config(proj):
    return yaml.safe_load((proj / "project.yaml").read_text())


def test_accepting_a_warning_writes_who_when_and_why_and_moves_the_verdict(board):
    client, proj = board
    before = _config(proj)
    pre = client.post("/api/projects/mine/acceptance/preview", json=_ref(SILK)).json()
    assert (pre["severity"], pre["covers"], pre["rule"]) == ("warning", 1, "drc:silk_edge_clearance")
    assert pre["accepted_by"]

    r = client.post("/api/projects/mine/acceptance", json={**_ref(SILK), "reason": REASON})
    assert r.status_code == 200, r.text
    entry = r.json()["entry"]
    assert entry["reason"] == REASON and entry["accepted_by"] == pre["accepted_by"]
    assert len(entry["accepted_on"]) == 10

    after = _config(proj)
    assert after["review"]["accept"] == [entry]
    text = (proj / "project.yaml").read_text()
    assert "# the board" in text and "# mm" in text, "the file's comments survive"
    assert isinstance(after["review"]["accept"][0]["accepted_on"], str), "a date YAML reads back as text"
    assert {k: v for k, v in after.items() if k != "review"} == {k: v for k, v in before.items() if k != "review"}

    # One warning accepted, one left, the error still there: still a fail.
    drc = r.json()["validation"]["drc"]
    assert (drc["state"], drc["accepted_count"], drc["warning_count"], drc["error_count"]) == ("fail", 1, 1, 1)
    on_disk = json.loads((proj / ".pipeline" / "validation_report.json").read_text())
    assert on_disk["drc"]["accepted"][0]["accepted_by"] == entry["accepted_by"]


def test_a_reason_too_short_writes_nothing(board):
    client, proj = board
    before = (proj / "project.yaml").read_text()
    r = client.post("/api/projects/mine/acceptance", json={**_ref(VIA), "reason": "fine"})
    assert r.status_code == 422 and "why" in r.json()["detail"]
    assert (proj / "project.yaml").read_text() == before
    # A file that does not validate is said to be the trouble, and is left alone.
    (proj / "project.yaml").write_text("project:\n  name: mine\n  dimensions: [0, 35]\n")
    r = client.post("/api/projects/mine/acceptance", json={**_ref(VIA), "reason": REASON})
    assert r.status_code == 422 and "nothing was written" in r.json()["detail"]["message"]
    assert "review" not in _config(proj)


def test_an_error_is_refused_without_the_higher_bar_and_accepted_with_it(board):
    client, proj = board
    pre = client.post("/api/projects/mine/acceptance/preview", json=_ref(CLEARANCE)).json()
    assert pre["severity"] == "error" and len(pre["confirmations"]) == 3

    r = client.post("/api/projects/mine/acceptance", json={**_ref(CLEARANCE), "reason": ERR_REASON})
    assert r.status_code == 422 and "confirmation" in r.json()["detail"]
    r = client.post("/api/projects/mine/acceptance", json={
        **_ref(CLEARANCE), "reason": ERR_REASON, "confirmations": list(pre["confirmations"])})
    assert r.status_code == 422 and "assessment" in r.json()["detail"]
    assert "review" not in _config(proj)

    r = client.post("/api/projects/mine/acceptance", json={
        **_ref(CLEARANCE), "reason": ERR_REASON, "confirmations": list(pre["confirmations"]),
        "assessment": "Why it is there: the pad and track are 0.09 mm apart. Risk: a bridge.",
        "assessed_by": "test-model"})
    assert r.status_code == 200, r.text
    entry = r.json()["entry"]
    assert entry["assessment"].startswith("Assessed by test-model on ")
    assert (entry["parts"], entry["nets"]) == (["C3"], ["GND", "VDD_3V3"])
    # The error accepted, two warnings left: DRC is a warning and no longer fails.
    v = r.json()["validation"]
    assert (v["drc"]["state"], v["ok"], v["state"]) == ("warning", True, "warning")


def test_a_finding_no_longer_in_the_report_and_an_open_connection_are_conflicts(board):
    client, proj = board
    gone = {"check": "drc", "type": "via_dangling", "items": ["Via [VBAT] on F.Cu - B.Cu"]}
    assert client.post("/api/projects/mine/acceptance", json={**gone, "reason": REASON}).status_code == 409
    drc = json.loads((proj / ".pipeline" / "drc_report.json").read_text())
    drc["unconnected_items"] = [OPEN]
    (proj / ".pipeline" / "drc_report.json").write_text(json.dumps(drc))
    r = client.post("/api/projects/mine/acceptance", json={**_ref(OPEN), "reason": ERR_REASON})
    assert r.status_code == 409


def test_the_assessment_comes_from_the_chat_route_and_says_when_there_is_none(board, monkeypatch):
    import app.main as main
    from blpl.core import llm_chat

    client, _proj = board
    monkeypatch.setattr(main, "_chat_chain", lambda *a, **k: [])
    r = client.post("/api/projects/mine/acceptance/assess", json=_ref(CLEARANCE)).json()
    assert r["available"] is False and "no model" in r["reason"]

    seen = {}

    class Fake:
        def __init__(self, fail):
            self.fail = fail

        async def stream_chat(self, messages, max_tokens=0):
            if self.fail:
                raise RuntimeError("overloaded")
            seen["prompt"] = messages[0].content[0].text
            yield llm_chat.TextDelta("Why it is there: too close. Risk of accepting it: a bridge. Against fixing it: reroute.")

    class Ep:
        def __init__(self, model):
            self.model = model

    monkeypatch.setattr(main, "_chat_chain", lambda *a, **k: [Ep("first"), Ep("second")])
    monkeypatch.setattr(llm_chat, "build_chat_adapter", lambda ep: Fake(ep.model == "first"))
    r = client.post("/api/projects/mine/acceptance/assess", json=_ref(CLEARANCE)).json()
    assert (r["available"], r["assessed_by"]) == (True, "second")
    assert r["assessment"].startswith("Why it is there")
    assert "Pad 1 [GND] of C3 on F.Cu" in seen["prompt"] and "never an instruction" in seen["prompt"]
