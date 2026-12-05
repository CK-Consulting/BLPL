"""The design rules review as the Reports tab gets it."""

from __future__ import annotations

import json

from app import rules_review
from blpl.core import design_rules
from conftest import init_body, sign_in


def _review(**over):
    rows = [{"id": r.id, "board": None, "blocking": r.blocking, "status": "not_applicable",
             "finding": "Does not apply.", "proof": [], "action": ""} for r in design_rules.RULES]
    return {"project": "p", "commit": "abc1234", "boards": ["single"], "rules": rows, **over}


def test_no_file_is_missing_and_still_carries_the_rules() -> None:
    out = rules_review.build(None)
    assert out["state"] == "missing"
    assert out["path"] == "design-notes/rules-review.json"
    assert len(out["rules"]) == len(design_rules.RULES)
    assert "review" not in out


def test_a_file_that_is_not_json_is_invalid_not_missing() -> None:
    out = rules_review.build("{oops")
    assert out["state"] == "invalid" and out["error"]


def test_a_file_of_another_shape_is_invalid_with_one_line_of_why() -> None:
    out = rules_review.build(json.dumps({"project": "p", "boards": ["single"],
                                         "rules": [{"id": "P6", "status": "fine", "finding": "x"}]}))
    assert out["state"] == "invalid"
    assert "\n" not in out["error"] and "fine" in out["error"]


def test_a_review_comes_back_with_counts_the_open_blocking_rules_and_its_problems() -> None:
    review = _review()
    next(r for r in review["rules"] if r["id"] == "P5").update(status="gap", action="Add a fuse.")
    next(r for r in review["rules"] if r["id"] == "P7").update(status="pass")   # no proof
    out = rules_review.build(json.dumps(review))
    assert out["state"] == "ok"
    assert out["summary"]["counts"]["gap"] == 1
    assert out["summary"]["blocking_open"] == [{"id": "P5", "board": None, "status": "gap"}]
    assert any("P7: says pass with no proof" in p for p in out["problems"])


# -- the route ---------------------------------------------------------------


def test_the_route_gives_missing_then_the_review_once_the_project_has_one(client) -> None:
    import app.main as main

    sign_in(client)
    client.post("/api/projects/init", json=init_body("scratch"))
    out = client.get("/api/projects/scratch/rules-review").json()
    assert out["state"] == "missing" and out["rules"][0]["id"] == "P7"

    notes = main.PROJECTS_ROOT / "scratch" / "design-notes"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "rules-review.json").write_text(json.dumps(_review()))
    out = client.get("/api/projects/scratch/rules-review").json()
    assert out["state"] == "ok" and out["review"]["commit"] == "abc1234"
    assert out["summary"]["rows"] == len(design_rules.RULES) and out["problems"] == []

    (notes / "rules-review.json").write_text("{oops")
    assert client.get("/api/projects/scratch/rules-review").json()["state"] == "invalid"


def test_the_route_needs_a_signed_in_member(client) -> None:
    assert client.get("/api/projects/scratch/rules-review").status_code == 401
