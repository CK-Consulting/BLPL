"""The demo's scripted assistant (app/demo_llm.py).

Its scripts read what BLPL's own tools answer, so where one depends on a field
the answer here comes from the tool and not from a copy of what it once said.
An assistant that looks for a field nobody sends does not fail; it reports that
all is well.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import demo_llm

PROJECT = Path(__file__).resolve().parents[2] / "demo" / "project"
DESIGN = (PROJECT / "room-sensor.md").read_text(encoding="utf-8")
TOOLS = {"read_project_file", "propose_file_edit", "propose_board_shape", "run_doctor",
         "check_stage0", "check_fab_readiness", "check_sourcing_gaps"}


def _say(asked: str, *results: tuple[str, str]) -> demo_llm.Reply:
    """What the assistant says to ``asked`` once tools have answered."""
    messages: list[dict] = [{"role": "system", "content": "s"}, {"role": "user", "content": asked}]
    for i, (name, content) in enumerate(results):
        messages.append({"role": "assistant", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}]})
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": content})
    return demo_llm.chat_reply(messages, TOOLS)


def _doctor(tmp_path: Path, text: str) -> str:
    """run_doctor's answer about a design, from doctor itself."""
    from blpl.core import doctor

    # All of it: doctor also checks footprint names against the project's library.
    shutil.copytree(PROJECT, tmp_path, dirs_exist_ok=True)
    (tmp_path / "room-sensor.md").write_text(text, encoding="utf-8")
    found = doctor.run(tmp_path).to_dict()["findings"]
    errors = [f for f in found if f["severity"] == "error"]
    warnings = [f for f in found if f["severity"] != "error"]
    return json.dumps({"errors": errors, "warnings": warnings,
                       "counts": {"errors": len(errors), "warnings": len(warnings)}})


def test_every_prompt_the_page_offers_is_scripted():
    source = (Path(__file__).resolve().parents[2] / "frontend/src/demo.ts").read_text(encoding="utf-8")
    offered = re.search(r"CHAT_PROMPTS = \[(.*?)\];", source, re.S).group(1)
    prompts = re.findall(r'"([^"]+)"', offered)
    assert len(prompts) == 6
    for prompt in prompts:
        text, calls = _say(prompt)
        assert text != demo_llm.CAN_DO, prompt
        assert calls, prompt
        assert f"**{prompt}**" in demo_llm.CAN_DO


def test_anything_else_is_answered_with_what_it_is_and_what_it_can_do():
    text, calls = _say("Tell me a joke")
    assert text == demo_llm.CAN_DO and "no AI model behind it" in text
    assert calls == []


def test_a_tool_the_panel_does_not_offer_is_not_called():
    messages = [{"role": "user", "content": "Add a power LED"}]
    assert demo_llm.chat_reply(messages, set()) == (demo_llm.CAN_DO, [])


def test_the_power_led_is_one_the_pipeline_reads(tmp_path):
    text, [(tool, args)] = _say("Add a power LED", ("read_project_file", DESIGN))
    assert tool == "propose_file_edit" and "D2" in text and "R6" in text
    added = set(args["new_content"].splitlines()) - set(DESIGN.splitlines())
    assert len(added) == 4 and set(DESIGN.splitlines()) <= set(args["new_content"].splitlines())

    assert json.loads(_doctor(tmp_path, args["new_content"]))["counts"]["errors"] == 0
    from blpl.core import stage0_deterministic

    artifact = stage0_deterministic.run([tmp_path / "room-sensor.md"], tmp_path / "out.json")
    assert {"D2", "R6"} <= {c["local_id"] for c in artifact["components"]}

    again, calls = _say("Add a power LED", ("read_project_file", args["new_content"]))
    assert "already has a power LED" in again and calls == []


def test_a_refused_proposal_is_not_called_a_success():
    text, _ = _say("Add a power LED", ("read_project_file", DESIGN), ("propose_file_edit", "Error: no"))
    assert "didn't go through" in text and "Error: no" in text


def test_the_corners_are_rounded_from_what_the_file_says():
    config = (PROJECT / "project.yaml").read_text(encoding="utf-8")
    _, [(tool, args)] = _say("Round the board's corners", ("read_project_file", config))
    assert tool == "propose_board_shape"
    assert args["outline"] == {"shape": "rect", "size": [32.0, 44.0], "corner_radius": 4.0}


def test_the_check_says_what_doctor_found(tmp_path):
    text, _ = _say("Check my design", ("run_doctor", _doctor(tmp_path, DESIGN)),
                   ("check_stage0", json.dumps({"components": 16, "total_pins": 61})))
    assert "0 errors" in text and "16 parts and 61 pins" in text
    assert "will merge them into one net" in text  # the finding's words, not just its code


def test_the_mistake_it_makes_is_one_doctor_catches(tmp_path):
    _, [(tool, args)] = _say("Break it and show me what catches it", ("read_project_file", DESIGN))
    assert tool == "run_doctor"
    text, _ = _say("Break it and show me what catches it", ("read_project_file", DESIGN),
                   ("run_doctor", _doctor(tmp_path, args["content"])))
    assert text.startswith("Caught") and re.search(r"`DOC-002` \w", text)


def _gate(*statuses: str) -> str:
    return json.dumps({"checks": [{"status": s, "message": f"{s} {i}"} for i, s in enumerate(statuses)]})


@pytest.mark.parametrize(("gate", "says", "never"), [
    (_gate("pass", "warn"), "warn 1", "Not yet"),
    (_gate("pass", "fail"), "Not yet", "build the package"),
    # The gate not running is not the gate passing.
    (json.dumps({"ok": False, "skipped": True, "reason": "no board"}), "couldn't check", "build the package"),
    ("not json", "couldn't check", "build the package"),
])
def test_ready_to_order_follows_the_gate(gate, says, never):
    text, _ = _say("Is it ready to order?", ("check_fab_readiness", gate),
                   ("check_sourcing_gaps", json.dumps({"stats": {"with_mpn": 12, "without_mpn": 0}})))
    assert says in text and never not in text


# --- the wire ------------------------------------------------------------


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("BLPL_DEMO_WORD_DELAY", "0")
    return TestClient(demo_llm.app)


def _post(client, **body):
    return client.post("/v1/chat/completions", json=body)


def test_a_streamed_answer_is_the_same_as_a_whole_one(client):
    ask = {"messages": [{"role": "user", "content": "hello"}],
           "tools": [{"type": "function", "function": {"name": n}} for n in TOOLS]}
    whole = _post(client, **ask).json()["choices"][0]["message"]["content"]
    lines = _post(client, **ask, stream=True).text.split("\n\n")
    assert lines[-2] == "data: [DONE]"
    chunks = [json.loads(line[6:]) for line in lines[:-2]]
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"]) == whole


def test_no_opinion_without_tools(client):
    """The accept-a-finding dialog would file the answer as a model's judgement."""
    r = _post(client, messages=[{"role": "user", "content": "Assess this error"}])
    assert r.json()["choices"][0]["message"]["content"] == ""


def test_stage1_gets_what_the_design_says_and_doubt_about_the_rest(client):
    prompt = ("components:\n"
              "  local_id=U1 desc='Sensor' part_hint=PTS810 SJM 250 package_hint=Lib:Foot pin_count_hint=8\n"
              "  local_id=R9 desc='A resistor' package_hint=0603\n")
    r = _post(client, messages=[{"role": "user", "content": prompt}],
              response_format={"type": "json_schema"})
    u1, r9 = json.loads(r.json()["choices"][0]["message"]["content"])["rows"]
    assert (u1["mpn"], u1["footprint_hint"], u1["pin_count"], u1["confidence"]) == (
        "PTS810 SJM 250", "Lib:Foot", 8, 1.0)
    assert r9["symbol_hint"] == "Device:R" and r9["footprint_hint"] == "Resistor_SMD:R_0603_1608Metric"
    assert r9["confidence"] < 0.5 and r9["notes"]


@pytest.mark.parametrize("body", [b"not json", b"[]"])
def test_nonsense_is_refused(client, body):
    assert client.post("/v1/chat/completions", content=body).status_code == 400
