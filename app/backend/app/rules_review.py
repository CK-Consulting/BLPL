"""A project's design rules review, as the Reports tab shows it.

The review is a file in the project, design-notes/rules-review.json, written by
a reviewer (see the rules-review skill and blpl.core.design_rules). This turns
its text into what a page needs: the rows, the rule titles they refer to, the
counts, and what is wrong with the file as a record. Pure, so it is tested
without a project.

Three states, never merged: no file ("missing"), a file that cannot be used
("invalid", with why), and a review ("ok"). A broken file shown as "no review
yet" would hide a review someone wrote.
"""
from __future__ import annotations

import json
from typing import Any

from blpl.core import design_rules, schema


def build(text: str | None) -> dict[str, Any]:
    """``text`` is the file's content, or None when the project has none."""
    base: dict[str, Any] = {"path": design_rules.PATH, "rules": design_rules.catalogue()}
    if text is None:
        return {**base, "state": "missing"}
    try:
        review = json.loads(text)
        schema.validate("rules_review", review)
    except Exception as e:  # not JSON, or not this shape
        first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        return {**base, "state": "invalid", "error": first}
    return {
        **base,
        "state": "ok",
        "review": review,
        "summary": design_rules.summarise(review),
        "problems": design_rules.problems(review),
    }
