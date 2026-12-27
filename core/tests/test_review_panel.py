"""The review panel: several models, one board, and a merge that loses nothing.

The property under test throughout is that the merge is *conservative*. A panel
exists because different models notice different things, so anything that makes
findings disappear — silent dedup, dropping singletons, one member's outage
aborting the run — destroys the reason for having one. Agreement is allowed to
rank findings and nothing else.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blpl.agent import review_panel as rp


def _finding(rule="missing-decoupling", sev="warning", summary="U1 has no decoupling capacitor",
             components=("U1",), **kw) -> dict:
    return {
        "rule_id": rule,
        "severity": sev,
        "summary": summary,
        "recommendation": kw.get("recommendation", ""),
        "components": list(components),
        "evidence": kw.get("evidence", ""),
        "confidence": kw.get("confidence", "medium"),
    }


def _panelist(name: str, findings: list[dict], *, model="m", error="") -> rp.Panelist:
    p = rp.Panelist(endpoint=name, kind="anthropic", model=model)
    p.findings = findings
    p.error = error
    return p


@pytest.fixture(autouse=True)
def _no_server_states_its_window(monkeypatch):
    """Sizing the pack asks each reviewer's server how much it can read. No
    test here has a server to ask; the ones about sizing say what theirs
    answers."""
    monkeypatch.setattr(rp.limits, "describe", lambda *a, **kw: (None, None))


# -- the evidence pack --------------------------------------------------------


def test_every_panelist_sees_the_same_pack(tmp_path: Path) -> None:
    """Not the raw project: if two models read different files, a disagreement
    tells you nothing about the board."""
    (tmp_path / "nets.json").write_text('{"nets": []}', encoding="utf-8")
    (tmp_path / "coverage_report.json").write_text('{"hit": 4}', encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["coverage_report.json", "nets.json"]
    assert '"nets"' in text and '"hit"' in text


def test_a_missing_artifact_is_named_in_the_pack_not_quietly_omitted(tmp_path: Path) -> None:
    """"No coverage report" changes how much a reviewer should trust the rest —
    a silently short pack reads as a clean board."""
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["nets.json"]
    assert "coverage_report.json" in text
    assert "unreviewed, not clean" in text


def test_a_huge_artifact_is_elided_from_the_middle(tmp_path: Path) -> None:
    """Both ends survive: a head-only truncation cuts off exactly the summary
    and findings that usually sit at the end of an artifact."""
    body = json.dumps({"nets": ["n" * 10] * 20000}, separators=(",", ":"))
    (tmp_path / "nets.json").write_text(body, encoding="utf-8")
    text, _ = rp.build_evidence(tmp_path)
    assert "elided from the middle" in text
    assert text.rstrip().endswith(body[-40:])


def test_an_artifact_that_is_a_link_is_not_read(tmp_path: Path) -> None:
    """Anyone who can write to a project can commit a link in it, and a link
    points wherever its author likes: at another project's files, on a server
    that keeps several. Read as evidence, they went to the author's own
    reviewers."""
    pipeline = tmp_path / "proj" / ".pipeline"
    pipeline.mkdir(parents=True)
    theirs = tmp_path / "theirs.json"
    theirs.write_text('{"nets": ["THEIR-NET"]}', encoding="utf-8")
    (pipeline / "nets.json").symlink_to(theirs)
    (pipeline / "bom.json").write_text("{}", encoding="utf-8")

    pack = rp.gather_evidence(pipeline)

    assert pack.included == ["bom.json"] and pack.linked == ["nets.json"]
    assert "THEIR-NET" not in pack.text
    # The reviewers are told, as they are of one that is not there.
    assert "nets.json (a link, which a panel does not read through)" in pack.text


def test_a_report_says_which_artifact_was_a_link_and_not_read(monkeypatch, tmp_path: Path) -> None:
    pipeline = tmp_path / "proj" / ".pipeline"
    pipeline.mkdir(parents=True)
    theirs = tmp_path / "theirs.json"
    theirs.write_text("{}", encoding="utf-8")
    (pipeline / "nets.json").symlink_to(theirs)
    (pipeline / "bom.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **k: _Reads())

    report = rp.run(pipeline, entries=[_HOSTED])

    assert report["evidence"] == ["bom.json"] and report["evidence_linked"] == ["nets.json"]
    assert "nets.json" in report["trust_summary"] and "a link" in report["trust_summary"]


def test_a_pipeline_folder_that_is_a_link_is_not_read_through(tmp_path: Path) -> None:
    theirs = tmp_path / "theirs" / ".pipeline"
    theirs.mkdir(parents=True)
    (theirs / "nets.json").write_text('{"nets": ["THEIR-NET"]}', encoding="utf-8")
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".pipeline").symlink_to(theirs, target_is_directory=True)

    report = rp.run(project / ".pipeline", entries=[_HOSTED])

    # Not "run the pipeline first": it has run, and that is not what is wrong.
    assert report["skipped"] and report["evidence"] == []
    assert "a link" in report["reason"] and "nets.json" in report["reason"]


def test_a_project_reached_through_a_link_is_reviewed(tmp_path: Path) -> None:
    pipeline = tmp_path / "proj" / ".pipeline"
    pipeline.mkdir(parents=True)
    (pipeline / "nets.json").write_text("{}", encoding="utf-8")
    (tmp_path / "via").symlink_to(tmp_path / "proj", target_is_directory=True)

    pack = rp.gather_evidence(tmp_path / "via" / ".pipeline")

    assert pack.included == ["nets.json"] and pack.linked == []


def test_the_panel_asks_for_files_the_pipeline_writes() -> None:
    """Three of the seven names were ones no stage writes
    (``design_artifact.json``, ``bom_resolved.json``, ``gap_report.json``). A
    panel reviewed a board without its parts list, its parsed design or its
    library gaps, was told each was missing, and said so in its findings. The
    catalogue is the pipeline's own list of what it writes."""
    from blpl.core import artifact_catalog

    for name in (*rp.EVIDENCE, *rp._STAND_INS.values()):
        assert artifact_catalog.describe(name)["known"], name


def test_the_parts_the_parsed_design_and_the_gaps_reach_the_reviewers(tmp_path: Path) -> None:
    for name in ("design_artifact.deterministic.json", "bom.json", "gaps.json"):
        (tmp_path / name).write_text(json.dumps({"is": name}), encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["design_artifact.deterministic.json", "bom.json", "gaps.json"]
    not_shown = text.split("=== design_artifact.deterministic.json ===")[0]
    for name in included:
        assert name not in not_shown


def test_a_design_read_by_a_model_stands_in_for_the_parsers(tmp_path: Path) -> None:
    """Stage 0 has two readers of the markdown and later stages take either.
    The parser's is the one shown when both are there, and never both: they
    are two readings of one document."""
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    # With neither, one design is missing, not two.
    assert "design_artifact.deterministic.json" in text
    assert "design_artifact.llm.json" not in text

    (tmp_path / "design_artifact.llm.json").write_text('{"by": "model"}', encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["design_artifact.llm.json", "nets.json"]
    assert '"model"' in text
    assert "design_artifact.deterministic.json" not in text

    (tmp_path / "design_artifact.deterministic.json").write_text('{"by": "parser"}', encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["design_artifact.deterministic.json", "nets.json"]
    assert '"parser"' in text and '"model"' not in text


def test_a_file_that_stands_in_is_in_the_list_of_what_a_panel_is_handed() -> None:
    """The app reads ``EVIDENCE`` as the files a later run makes a panel's
    report stale by rewriting. A panel that read the model's reading of the
    design looked current after a run that rewrote it, because the stand-in
    was read without being on the list (Codex, PR #201)."""
    assert set(rp._STAND_INS.values()) <= set(rp.EVIDENCE)


def test_an_artifact_goes_in_without_its_indentation(tmp_path: Path) -> None:
    """Indentation was a quarter of the pack's tokens and none of what it
    said. Measured on a real board's seven artifacts: 84,589 tokens as the
    pipeline writes them, 62,144 without the indentation."""
    nets = {"nets": [{"name": "GND", "members": ["U1.1", "C1.2"]}]}
    (tmp_path / "nets.json").write_text(json.dumps(nets, indent=2), encoding="utf-8")
    text, _ = rp.build_evidence(tmp_path)
    assert '{"nets":[{"name":"GND","members":["U1.1","C1.2"]}]}' in text


def test_an_artifact_that_is_not_json_goes_in_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "nets.json").write_text("not json {\n  at all", encoding="utf-8")
    text, included = rp.build_evidence(tmp_path)
    assert included == ["nets.json"]
    assert "not json {\n  at all" in text


def _artifact_of(size: int) -> str:
    """A compact JSON artifact of exactly ``size`` characters."""
    body = json.dumps({"rows": "r" * (size - len('{"rows":""}'))}, separators=(",", ":"))
    assert len(body) == size
    return body


def test_a_pack_too_big_is_cut_where_it_is_biggest(tmp_path: Path) -> None:
    """What has to go comes out of the large artifacts, in equal shares. A
    small one is whole: cutting every artifact by the same fraction would take
    half of a list of three gaps to save a few hundred characters."""
    (tmp_path / "nets.json").write_text(_artifact_of(1_000), encoding="utf-8")
    (tmp_path / "bom.json").write_text(_artifact_of(40_000), encoding="utf-8")
    (tmp_path / "review_report.json").write_text(_artifact_of(60_000), encoding="utf-8")

    pack = rp.gather_evidence(tmp_path, budget=41_000)

    assert len(pack.text) <= 41_000
    assert pack.included == ["bom.json", "nets.json", "review_report.json"]
    cut = {c["artifact"]: c for c in pack.cut}
    assert set(cut) == {"bom.json", "review_report.json"}
    assert cut["bom.json"]["characters"] == 40_000
    assert cut["review_report.json"]["characters"] == 60_000
    kept = {name: c["characters"] - c["left_out"] for name, c in cut.items()}
    assert abs(kept["bom.json"] - kept["review_report.json"]) <= 1
    # Nearly all of the room is used: the cut is no deeper than it has to be.
    assert sum(kept.values()) + 1_000 > 41_000 - 1_000
    assert _artifact_of(1_000) in pack.text
    assert pack.text.count("elided from the middle") == 2


def test_a_pack_that_fits_is_not_cut(tmp_path: Path) -> None:
    (tmp_path / "nets.json").write_text(_artifact_of(1_000), encoding="utf-8")
    (tmp_path / "bom.json").write_text(_artifact_of(40_000), encoding="utf-8")
    pack = rp.gather_evidence(tmp_path, budget=200_000)
    assert pack.cut == []
    assert _artifact_of(40_000) in pack.text


# -- running the panel --------------------------------------------------------


def test_one_panelist_failing_does_not_take_down_the_panel(monkeypatch, tmp_path: Path) -> None:
    """A panel less reliable than a single reviewer would defeat its purpose."""

    class Boom:
        def complete_json(self, *a, **kw):
            raise RuntimeError("connection refused")

    class Fine:
        def complete_json(self, *a, **kw):
            return {"findings": [_finding()]}

    built = iter([Boom(), Fine()])
    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **kw: next(built))
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")

    report = rp.run(
        tmp_path,
        entries=[
            {"provider": "ollama", "endpoint": "local", "model": "qwen"},
            {"provider": "anthropic", "endpoint": "claude", "model": "opus"},
        ],
    )
    assert report["summary"] == {
        "panelists": 2, "answered": 1, "failed": 1,
        "findings": 1, "agreed": 0, "single_source": 1, "errors": 0,
    }
    assert "connection refused" in report["panel"][0]["error"]
    # Agreement is out of the members that answered, and the report says so.
    assert report["findings"][0]["agreement"] == "1/1"
    assert "did not answer" in report["trust_summary"]
    # With the reason: the names alone do not say whether to retry, top up
    # credits or fix a key, and this is the line the app shows by default.
    assert "local: " in report["trust_summary"]
    assert "connection refused" in report["trust_summary"]


_BOX = {"provider": "openai-compatible", "endpoint": "local", "model": "m",
        "base_url": "http://box:8000/v1"}
_HOSTED = {"provider": "anthropic", "endpoint": "claude", "model": "opus"}


def _panel_of(monkeypatch, tmp_path, adapters, entries, **kw) -> dict:
    built = iter(adapters)
    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **k: next(built))
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")
    return rp.run(tmp_path, entries=entries, **kw)


def test_reviewers_on_different_servers_are_asked_at_once(monkeypatch, tmp_path: Path) -> None:
    """One after another, a panel took as long as its members summed, and a
    slow one held up everyone routed after it. A local model writing five
    tokens a second was routed first, and two hosted reviewers that answer in a
    minute were not asked at all for most of an hour."""
    import threading

    # Each waits for the other to have been asked. Asked in turn, the first
    # waits for a second that has not started, and gives up.
    both_asked = threading.Barrier(2, timeout=3)

    class Waits:
        def complete_json(self, *a, **kw):
            both_asked.wait()
            return {"findings": [_finding()]}

    report = _panel_of(monkeypatch, tmp_path, [Waits(), Waits()], [_BOX, _HOSTED])

    assert [m["error"] for m in report["panel"]] == ["", ""]
    assert report["summary"]["answered"] == 2


def test_the_report_so_far_is_handed_over_as_each_reviewer_lands(
    monkeypatch, tmp_path: Path,
) -> None:
    """So that whoever runs the panel can write it down then. A report made
    only when the last reviewer is done is lost with a run stopped before."""
    seen: list[dict] = []
    first, second = dict(_HOSTED, endpoint="first"), dict(_HOSTED, endpoint="second")

    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [first, second],
                       landed=seen.append)

    assert [r["waiting_on"] for r in seen] == [["second"], []]
    # Not finished with nobody left to wait on either: what two reviewers
    # found has yet to be compared.
    assert all(r["partial"] is True for r in seen)
    assert [[m["endpoint"] for m in r["panel"]] for r in seen] == [["first"], ["first", "second"]]
    assert seen[0]["summary"]["answered"] == 1
    assert "partial" not in report and "waiting_on" not in report


def test_a_report_so_far_that_cannot_be_taken_does_not_lose_the_review(
    monkeypatch, tmp_path: Path,
) -> None:
    def landed(report):
        raise OSError("no space left on device")

    said: list[str] = []
    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [_BOX, _HOSTED],
                       landed=landed, progress=said.append)

    assert report["summary"]["answered"] == 2
    assert sum("no space left on device" in line for line in said) == 2


def test_a_report_that_could_not_be_written_whole_leaves_the_one_before(
    monkeypatch, tmp_path: Path,
) -> None:
    """The report so far is rewritten under the name the app reads, each time
    a reviewer is done. Written in place, a run stopped mid-write leaves half
    a file where a report had been."""
    before = rp._envelope([_panelist("a", [_finding()])], [], ["nets.json"], "2027-01-02T03:04:05Z")
    rp.write_report(tmp_path, before)
    after = rp._envelope([_panelist("a", [_finding()]), _panelist("b", [_finding()])], [],
                         ["nets.json"], "2027-01-02T03:09:05Z", waiting_on=[])
    whole = Path.write_text

    def half(self, body, **kw):
        whole(self, body[: len(body) // 2], **kw)
        raise OSError("stopped mid-write")

    monkeypatch.setattr(Path, "write_text", half)
    with pytest.raises(OSError):
        rp.write_report(tmp_path, after, dated=False)
    monkeypatch.undo()

    assert json.loads((tmp_path / "review_panel.json").read_text(encoding="utf-8")) == before


def test_what_follows_a_review_cannot_lose_it(monkeypatch, tmp_path: Path) -> None:
    """``after`` is whatever else a reviewer is asked once it has reviewed. A
    review can be most of an hour of its reviewer's time, and is not thrown
    away for a fault in what came next."""
    seen: list = []

    def after(place, entry, panelist, adapter, say):
        seen.append((place, entry["endpoint"], panelist.endpoint, adapter is not None))
        raise RuntimeError("the next question broke")

    said: list[str] = []
    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [_BOX, _HOSTED],
                       after=after, progress=said.append)

    assert sorted(seen) == [(0, "local", "local", True), (1, "claude", "claude", True)]
    assert report["summary"]["answered"] == 2
    assert sum("the next question broke" in line for line in said) == 2


def test_reviewers_on_one_server_are_asked_one_after_the_other(monkeypatch, tmp_path: Path) -> None:
    """A server of one's own often serves a single request at a time. A second
    one sent beside the first waits in silence, and silence is what the
    adapter's patience is measured against."""
    import threading
    import time

    lock, at_once = threading.Lock(), []
    busy = [0]

    class Counts:
        def complete_json(self, *a, **kw):
            with lock:
                busy[0] += 1
                at_once.append(busy[0])
            time.sleep(0.05)
            with lock:
                busy[0] -= 1
            return {"findings": []}

    same_box = {**_BOX, "endpoint": "local-thinking", "model": "m-reasoner",
                "base_url": "http://BOX:8000/v1/"}
    report = _panel_of(monkeypatch, tmp_path, [Counts(), Counts()], [_BOX, same_box])

    assert at_once == [1, 1]
    assert report["summary"]["answered"] == 2


def test_an_address_that_cannot_be_read_does_not_stop_the_panel(monkeypatch, tmp_path: Path) -> None:
    """Sorting reviewers by server reads each base URL, and one that cannot be
    read as a URL at all (an IPv6 address with its bracket left open) raised
    there, outside anything that records a reviewer's failure: the whole panel
    ended before anyone was asked. A bad address is that reviewer's problem,
    found when it is asked, as it was before reviewers were sorted."""

    class Fine:
        def complete_json(self, *a, **kw):
            return {"findings": [_finding()]}

    class CannotConnect:
        def complete_json(self, *a, **kw):
            raise RuntimeError("Invalid IPv6 URL")

    unreadable = {**_BOX, "endpoint": "typo", "base_url": "http://[::1:8000/v1"}
    report = _panel_of(monkeypatch, tmp_path, [CannotConnect(), Fine()], [unreadable, _HOSTED])

    assert [m["endpoint"] for m in report["panel"]] == ["typo", "claude"]
    assert "Invalid IPv6 URL" in report["panel"][0]["error"]
    assert report["panel"][1]["error"] == "" and report["summary"]["answered"] == 1


def test_the_report_keeps_the_order_the_reviewers_were_routed_in(monkeypatch, tmp_path: Path) -> None:
    """Not the order they finished in, which changes from run to run."""
    import time

    class Slow:
        def complete_json(self, *a, **kw):
            time.sleep(0.1)
            return {"findings": [_finding()]}

    class Quick:
        def complete_json(self, *a, **kw):
            return {"findings": []}

    report = _panel_of(monkeypatch, tmp_path, [Slow(), Quick()], [_BOX, _HOSTED])

    assert [m["endpoint"] for m in report["panel"]] == ["local", "claude"]
    assert [m["findings"] for m in report["panel"]] == [1, 0]


def test_a_panel_says_who_it_is_asking_and_how_each_one_ended(monkeypatch, tmp_path: Path) -> None:
    """A run's log said how many reviewers there were and then nothing until
    all of them were done, so a panel waiting on a slow reviewer and a panel
    that had stopped looked the same for as long as either lasted."""

    class Fine:
        def complete_json(self, *a, **kw):
            return {"findings": [_finding(), _finding(summary="R3 is unterminated")]}

    class Boom:
        def complete_json(self, *a, **kw):
            raise RuntimeError("connection\nrefused")

    said: list[str] = []
    _panel_of(monkeypatch, tmp_path, [Fine(), Boom()], [_BOX, _HOSTED], progress=said.append)

    assert "panel: asking local (m)" in said
    assert "panel: asking claude (opus)" in said
    # Asked before it is heard from, whichever order the two finish in.
    assert said.index("panel: asking local (m)") < next(
        i for i, line in enumerate(said) if line.startswith("panel: local answered in "))
    assert any(line.startswith("panel: local answered in ") and line.endswith(": 2 finding(s)")
               for line in said)
    # The reason on the same line, and on one line.
    assert any(line.startswith("panel: claude failed after ")
               and line.endswith(": connection refused") for line in said)


@pytest.mark.parametrize(("seconds", "said"), [
    (0.4, "0s"), (42.2, "42s"), (185, "3m 05s"), (3725, "1h 02m"),
])
def test_how_long_a_reviewer_took_is_said_the_way_it_would_be_read(seconds, said) -> None:
    assert rp._took(seconds) == said


_ROUTER = {"provider": "openai-compatible", "endpoint": "router", "model": "big",
           "base_url": "https://router.example/v1"}


class _Reads:
    """A reviewer that keeps what it was shown."""

    def __init__(self) -> None:
        self.shown = ""

    def complete_json(self, system, user, schema):
        self.shown = user
        return {"findings": []}


def _windows(monkeypatch, by_base: dict) -> list[tuple]:
    """Servers that state their windows, and what each was asked with."""
    asked: list[tuple] = []

    def describe(base_url, api_key, model, headers=None):
        asked.append((base_url, api_key, model, headers))
        return by_base.get(base_url, (None, None))

    monkeypatch.setattr(rp.limits, "describe", describe)
    return asked


def test_the_pack_is_sized_to_the_smallest_window_on_the_panel(monkeypatch, tmp_path: Path) -> None:
    """With the files the pipeline really writes, a board's pack was more than
    a local model's 81,920-token window holds. The request is refused, or the
    answer is cut off part-way and thrown away, which on that model is most of
    an hour. Everyone is shown the one pack that fits the smallest window: two
    reviewers shown different amounts would disagree about what they were
    shown, not about the board."""
    _windows(monkeypatch, {_BOX["base_url"]: (32_000, None), _ROUTER["base_url"]: (1_000_000, 65_536)})
    (tmp_path / "review_report.json").write_text(_artifact_of(58_000), encoding="utf-8")
    reviewers = [_Reads(), _Reads(), _Reads()]
    said: list[str] = []

    report = _panel_of(monkeypatch, tmp_path, reviewers, [_ROUTER, _BOX, _HOSTED], progress=said.append)

    shown = {r.shown for r in reviewers}
    assert len(shown) == 1
    pack = shown.pop()
    assert len(pack) <= rp._pack_budget(32_000) < 58_000
    assert report["evidence_sized_for"] == {"endpoint": "local", "context_tokens": 32_000}
    assert [c["artifact"] for c in report["evidence_cut"]] == ["review_report.json"]
    for line in (report["trust_summary"], "\n".join(said)):
        assert "local" in line and "32,000" in line
        assert "review_report.json" in line
    # The little one is whole.
    assert '=== nets.json ===\n{}' in pack


def test_room_is_left_for_the_answer(monkeypatch) -> None:
    """A server's window is the question and the answer together. The answer
    is asked for at up to the adapter's limit, so that much is not the pack's
    to fill, and the estimate of characters to a token errs toward too few."""
    answer = rp.llm_adapter._DEFAULT_MAX_TOKENS
    assert rp._pack_budget(81_920) < (81_920 - answer) * 3
    assert rp._pack_budget(81_920) > (81_920 - answer) * 2.5
    # At 2.98 characters to a token, which is where the local server that set
    # this off was put by its own count of an earlier pack.
    assert rp._pack_budget(81_920) / 2.98 + answer < 81_920


def test_a_window_too_small_to_review_in_does_not_empty_the_pack(monkeypatch, tmp_path: Path) -> None:
    """A window smaller than the answer leaves no room at all by the sum. That
    reviewer cannot take part whatever it is sent; the others still can."""
    _windows(monkeypatch, {_BOX["base_url"]: (8_000, None)})
    (tmp_path / "review_report.json").write_text(_artifact_of(30_000), encoding="utf-8")
    reader = _Reads()

    report = _panel_of(monkeypatch, tmp_path, [_Reads(), reader], [_BOX, _HOSTED])

    assert rp._pack_budget(8_000) == rp._SMALLEST_PACK
    assert len(reader.shown) > rp._SMALLEST_PACK // 2
    assert report["evidence_sized_for"] == {"endpoint": "local", "context_tokens": 8_000}


def test_a_panel_whose_windows_nobody_states_is_not_cut_to_a_guess(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "review_report.json").write_text(_artifact_of(58_000), encoding="utf-8")
    reader = _Reads()

    report = _panel_of(monkeypatch, tmp_path, [reader, _Reads()], [_BOX, _HOSTED])

    assert _artifact_of(58_000) in reader.shown
    assert "evidence_sized_for" not in report
    assert "evidence_cut" not in report
    assert "trust_summary" not in report


def test_a_reviewer_with_room_for_all_of_it_is_not_said_to_have_cut_it(monkeypatch, tmp_path: Path) -> None:
    """An artifact is also cut for being larger than any one artifact is
    allowed to be. That is nobody's window, and the report must not name the
    panel's smallest as the reason."""
    _windows(monkeypatch, {_ROUTER["base_url"]: (1_000_000, 65_536)})
    (tmp_path / "review_report.json").write_text(_artifact_of(90_000), encoding="utf-8")

    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [_ROUTER, _HOSTED])

    assert "evidence_sized_for" not in report
    assert [c["left_out"] for c in report["evidence_cut"]] == [30_000]
    assert "router" not in report["trust_summary"]
    assert "the most one artifact is given" in report["trust_summary"]


def test_a_server_is_asked_its_window_the_way_it_is_asked_to_review(monkeypatch, tmp_path: Path) -> None:
    """Through the proxy in front of it and with its key. Asked without them,
    the answer is the proxy's sign-in page, which reads as a server that says
    nothing about itself, and the pack is then not sized for the one reviewer
    it most needed sizing for."""
    proxy = {"CF-Access-Client-Id": "abc.access", "CF-Access-Client-Secret": "s3cret-value"}
    monkeypatch.setenv("BLPL_LLM_HEADERS_SECRET__BOX", json.dumps(proxy))
    monkeypatch.setenv("BLPL_LLM_KEY__BOX", "k-123")
    asked = _windows(monkeypatch, {})
    behind = {**_BOX, "headers_env": "BLPL_LLM_HEADERS_SECRET__BOX", "key_env": "BLPL_LLM_KEY__BOX"}

    _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [behind, _HOSTED])

    # Only the one with a server of its own to ask.
    assert asked == [(_BOX["base_url"], "k-123", "m", proxy)]


def test_a_server_that_cannot_be_asked_its_window_does_not_stop_the_panel(monkeypatch, tmp_path: Path) -> None:
    def describe(*a, **kw):
        raise ValueError("Invalid IPv6 URL")

    monkeypatch.setattr(rp.limits, "describe", describe)

    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [_BOX, _HOSTED])

    assert report["summary"]["answered"] == 2
    assert "evidence_sized_for" not in report


def test_an_artifact_cut_for_its_size_is_named_in_the_report(monkeypatch, tmp_path: Path) -> None:
    """The cut was said only inside the pack, to the reviewers. Whoever reads
    the report was not told that the review was of part of an artifact."""
    (tmp_path / "review_report.json").write_text(_artifact_of(90_000), encoding="utf-8")

    report = _panel_of(monkeypatch, tmp_path, [_Reads(), _Reads()], [_BOX, _HOSTED])

    assert report["evidence_cut"] == [
        {"artifact": "review_report.json", "characters": 90_000, "left_out": 30_000}
    ]
    assert "review_report.json by 30,000 of 90,000 characters" in report["trust_summary"]
    assert "evidence_sized_for" not in report


def test_a_refused_reviewer_says_which_limit_refused_it(monkeypatch, tmp_path: Path) -> None:
    """"This request requires more credits" was read as an empty account. Which
    limit it was came back beside the message and never reached the report."""

    class Refused(Exception):
        body = {
            "code": 402,
            "metadata": {
                "reason": "weight_exceeds_budget",
                "limit_source": "openrouter_credits",
                "remedy_hint": "Lower max_tokens or the prompt size, or add credits.",
            },
        }

    class Reviewer:
        def complete_json(self, *a, **kw):
            raise Refused(
                "Error code: 402 - This request requires more credits, or fewer "
                "max_tokens. You requested up to 16384 tokens, but can only afford "
                "5333. To increase, visit https://openrouter.ai/settings/credits"
            )

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **kw: Reviewer())
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")

    report = rp.run(tmp_path, entries=[{"provider": "openai", "endpoint": "router", "model": "m"}])

    error = report["panel"][0]["error"]
    assert "limit_source=openrouter_credits" in error
    assert error.endswith("[remedy_hint: Lower max_tokens or the prompt size, or add credits.]")
    # In the one line the app shows by default too, which keeps only the start.
    assert "reason=weight_exceeds_budget" in report["trust_summary"]


def test_a_long_error_is_cut_to_one_short_line_in_the_summary() -> None:
    assert rp._brief("a\n  b") == "a b"
    cut = rp._brief("x" * 500)
    assert len(cut) == 160 and cut.endswith("…")


def test_a_panel_of_nobody_says_why_rather_than_reporting_a_clean_board() -> None:
    report = rp.run(Path("/nonexistent"), entries=[])
    assert report["skipped"] and report["findings"] == []
    assert "review_panel" in report["reason"]


def test_a_malformed_finding_is_dropped_but_a_partial_one_is_kept(monkeypatch, tmp_path) -> None:
    class Sloppy:
        def complete_json(self, *a, **kw):
            return {
                "findings": [
                    {"summary": "just a summary"},          # no rule or severity
                    {"rule_id": "x", "severity": "nonsense", "summary": "odd severity"},
                    {"rule_id": "y", "severity": "error"},  # no summary at all
                    "not even an object",
                ]
            }

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **kw: Sloppy())
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")
    report = rp.run(tmp_path, entries=[{"provider": "anthropic", "endpoint": "c", "model": "o"}])

    summaries = {f["summary"] for f in report["findings"]}
    assert summaries == {"just a summary", "odd severity"}
    # An unusable severity becomes a warning rather than being discarded or
    # silently promoted to error.
    assert all(f["severity"] in ("error", "warning", "info") for f in report["findings"])
    assert next(f for f in report["findings"] if f["summary"] == "just a summary")["rule_id"] == (
        "unclassified"
    )
    # The two that were dropped are counted, and the report says the reviewer
    # is short by them. It still answered: its other findings are here.
    assert report["panel"][0]["unread"] == 2 and not report["panel"][0]["error"]
    assert report["summary"]["answered"] == 1
    assert report["trust_summary"] == "c: 2 of 4 findings had no summary and were left out"


def _reviewer_saying(monkeypatch, tmp_path, reply) -> dict:
    """A one-member panel whose member's reply is ``reply``."""

    class Says:
        def complete_json(self, *a, **kw):
            return reply

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **kw: Says())
    (tmp_path / "nets.json").write_text("{}", encoding="utf-8")
    return rp.run(tmp_path, entries=[{"provider": "openai", "endpoint": "local", "model": "m"}])


def test_findings_nobody_could_read_are_not_a_clean_review(monkeypatch, tmp_path) -> None:
    """A local model that was never shown the schema sent two findings with
    fields of its own. Both were dropped for want of a summary, and the
    reviewer read as one that had answered and found nothing: the panel
    vouching for a board on the strength of a reply it had thrown away."""
    theirs = {
        "kind": "info", "severity": "warning", "refdes": ["U2"],
        "finding": "The MCU has no ground connection.", "evidence": "nets.json", "impact": "",
    }
    report = _reviewer_saying(monkeypatch, tmp_path, {"findings": [theirs, dict(theirs)]})

    member = report["panel"][0]
    assert member["findings"] == 0 and member["unread"] == 2
    assert "2 finding(s) came back and none could be read" in member["error"]
    assert "evidence, finding, impact, kind, refdes, severity" in member["error"]
    assert report["summary"]["answered"] == 0 and report["summary"]["failed"] == 1
    assert "1 of 1 panelists did not answer" in report["trust_summary"]


def test_a_reply_without_a_list_of_findings_is_not_a_clean_review(monkeypatch, tmp_path) -> None:
    report = _reviewer_saying(monkeypatch, tmp_path, {"issues": [_finding()], "verdict": "ok"})
    assert report["panel"][0]["error"] == "the reply had no list of findings; it had issues, verdict"
    assert report["summary"]["answered"] == 0

    report = _reviewer_saying(monkeypatch, tmp_path, [_finding()])
    assert report["panel"][0]["error"] == "the reply had no list of findings; it was a list"


def test_a_reviewer_that_found_nothing_has_still_answered(monkeypatch, tmp_path) -> None:
    """An empty list is an answer. Only a reply that could not be read is not."""
    report = _reviewer_saying(monkeypatch, tmp_path, {"findings": []})
    assert report["panel"][0] == {
        "endpoint": "local", "model_id": "local/m", "findings": 0, "unread": 0, "error": "",
    }
    assert report["summary"]["answered"] == 1 and "trust_summary" not in report


# -- the merge ----------------------------------------------------------------


def test_the_same_finding_from_two_models_becomes_one_with_both_sources() -> None:
    merged = rp.merge([
        _panelist("claude", [_finding()], model="opus"),
        _panelist("local", [_finding(summary="No decoupling cap near U1")], model="qwen"),
    ])
    assert len(merged) == 1
    assert merged[0]["sources"] == ["claude/opus", "local/qwen"]
    assert merged[0]["agreement"] == "2/2"
    assert not merged[0]["single_source"]


def test_a_finding_only_one_model_raised_survives_and_is_labelled() -> None:
    """The whole point of the panel: the one model that noticed the thing the
    others missed. Suppressing singletons would discard exactly that."""
    merged = rp.merge([
        _panelist("a", [_finding(), _finding(rule="thermal", summary="U3 will overheat",
                                             components=("U3",))]),
        _panelist("b", [_finding()]),
    ])
    thermal = next(f for f in merged if f["rule_id"] == "thermal")
    assert thermal["single_source"] and thermal["agreement"] == "1/2"


def test_findings_about_different_parts_never_merge() -> None:
    """A loose key would manufacture agreement, which is the one number in this
    report that must never be inflated."""
    merged = rp.merge([
        _panelist("a", [_finding(components=("U1",))]),
        _panelist("b", [_finding(components=("U2",))]),
    ])
    assert len(merged) == 2
    assert all(f["single_source"] for f in merged)


def test_corroborated_findings_rank_above_lonely_ones_within_a_severity() -> None:
    merged = rp.merge([
        _panelist("a", [
            _finding(rule="zzz-solo", summary="something only a saw", components=("U9",)),
            _finding(rule="aaa-shared"),
        ]),
        _panelist("b", [_finding(rule="aaa-shared")]),
    ])
    assert [f["rule_id"] for f in merged] == ["aaa-shared", "zzz-solo"]


def test_errors_sort_above_warnings_above_info() -> None:
    merged = rp.merge([
        _panelist("a", [
            _finding(rule="c", sev="info", summary="a note", components=()),
            _finding(rule="a", sev="error", summary="do not fabricate", components=()),
            _finding(rule="b", sev="warning", summary="fix next spin", components=()),
        ]),
    ])
    assert [f["severity"] for f in merged] == ["error", "warning", "info"]


def test_the_fuller_recommendation_wins_when_findings_merge() -> None:
    merged = rp.merge([
        _panelist("a", [_finding(recommendation="add a cap")]),
        _panelist("b", [_finding(recommendation="add a 100nF X7R within 2mm of pin 14")]),
    ])
    assert merged[0]["recommendation"] == "add a 100nF X7R within 2mm of pin 14"


# -- the adjudicator ----------------------------------------------------------


def test_the_adjudicator_can_fold_near_duplicates() -> None:
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="decoupling-missing")]),
            _panelist("b", [_finding(rule="no-decoupling",
                                     summary="U1 decoupling capacitor is missing entirely")]),
        ],
        adjudicator=lambda a, b: True,
    )
    assert len(merged) == 1
    assert merged[0]["sources"] == ["a/m", "b/m"]
    assert merged[0]["merged_summaries"] == ["U1 decoupling capacitor is missing entirely"]


def test_one_problem_rated_differently_by_two_reviewers_is_put_to_the_adjudicator() -> None:
    """One reviewer calls it an error and the other a warning. Only pairs of
    one severity were compared, so on one board a clearance the router had
    relaxed, reported by two reviewers in nearly the same words, stayed two
    findings raised by one reviewer each."""
    asked: list[tuple[str, str]] = []

    def same(a, b):
        asked.append((a["severity"], b["severity"]))
        return True

    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="clearance-relaxed", sev="warning",
                                     summary="the router relaxed the hole clearance to 0.15 mm")]),
            _panelist("b", [_finding(rule="unqualified-clearance", sev="error",
                                     summary="hole clearance was relaxed from 0.25 mm to 0.15 mm")]),
        ],
        adjudicator=same,
    )

    assert asked == [("warning", "error")]
    (finding,) = merged
    assert finding["sources"] == ["a/m", "b/m"] and finding["agreement"] == "2/2"
    # The finding is as severe as the reviewer that thought worst of it, and
    # says who rated it what: they agreed on the problem, not on its weight.
    assert finding["severity"] == "error"
    assert finding["rated"] == {"a/m": "warning", "b/m": "error"}


def test_a_third_reviewer_joining_a_finding_keeps_every_rating() -> None:
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="one", sev="info")]),
            _panelist("b", [_finding(rule="two", sev="warning")]),
            _panelist("c", [_finding(rule="three", sev="info")]),
        ],
        adjudicator=lambda a, b: True,
    )

    (finding,) = merged
    assert finding["severity"] == "warning"
    assert finding["rated"] == {"a/m": "info", "b/m": "warning", "c/m": "info"}


def test_reviewers_that_rated_a_finding_alike_leave_no_note_of_it() -> None:
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="decoupling-missing")]),
            _panelist("b", [_finding(rule="no-decoupling")]),
        ],
        adjudicator=lambda a, b: True,
    )

    (finding,) = merged
    assert "rated" not in finding and finding["severity"] == "warning"


def test_the_pair_alike_in_most_ways_is_compared_first() -> None:
    """In their words, in the parts they name and in what each reviewer called
    the rule. Pairs were ordered by the larger of words and parts, so two
    findings that named the same parts and had nothing else in common came
    before two that were a little alike in every way. Comparisons are capped,
    and the order decides which pairs a run that reaches the cap leaves out:
    on one board the ten pairs that were one finding were spread as far as
    82nd of 85 proposed, and by all three together were in the first 43."""
    asked: list[tuple[str, str]] = []

    def never(a, b):
        asked.append((a["rule_id"], b["rule_id"]))
        return False

    rp.merge(
        [
            _panelist("a", [_finding(rule="via-in-pad-untented",
                                     summary="vias in pads are open and will wick solder",
                                     components=("U1", "C10", "R15", "U7"))]),
            _panelist("b", [
                # The same parts and nothing else in common.
                _finding(rule="thermal-margin",
                         summary="regulator heat spreads into nearby passives",
                         components=("U1", "C10", "R15", "U7")),
                # Half the parts, some of the words, most of the rule's name.
                _finding(rule="via-in-pad-handoff",
                         summary="vias in pads need filling or solder will wick",
                         components=("U1", "C10")),
            ]),
        ],
        adjudicator=never,
    )

    assert asked == [
        ("via-in-pad-untented", "via-in-pad-handoff"),
        ("via-in-pad-untented", "thermal-margin"),
    ]


def test_the_same_two_findings_are_not_compared_twice() -> None:
    """A finding that has taken another in stands for both. A third finding
    proposed against each of the two was compared with the one that remained
    once for each: seven of 56 comparisons on one board were a question
    already answered, and each counts toward the most a run may make."""
    asked: list[tuple[str, str]] = []

    def same(a, b):
        asked.append((a["rule_id"], b["rule_id"]))
        return "thermal" in a["rule_id"] and "thermal" in b["rule_id"]

    tally: dict = {}
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="stale-pin-map", summary="U1 pin map in the BOM is stale",
                                     components=("U1", "U2"))]),
            _panelist("b", [_finding(rule="thermal-u1", summary="U1 runs hot at full load",
                                     components=("U1", "U2"))]),
            _panelist("c", [_finding(rule="u1-thermal", summary="U1 runs hot at full load today",
                                     components=("U1", "U2"))]),
        ],
        adjudicator=same, tally=tally,
    )

    assert asked == [("thermal-u1", "u1-thermal"), ("stale-pin-map", "thermal-u1")]
    assert len(merged) == 2
    assert (tally["proposed"], tally["compared"], tally["not_compared"]) == (3, 2, 0)


def test_the_adjudicator_is_shown_each_finding_whole(monkeypatch) -> None:
    """Rule, parts, summary, evidence and what to do about it. Shown the two
    summaries alone and told to answer false when unsure, a reviewer kept
    apart two findings that cited the same line of the same report and asked
    for the same fix, because their one-line summaries stressed different
    things. Twelve of fifteen such pairs on one board stayed apart."""
    from blpl.agent import dispatch

    seen: dict = {}

    class Adapter:
        def complete_json(self, system, user, schema):
            seen.update(system=system, user=json.loads(user), schema=schema)
            return {"why": "one report line, one fix", "same": True}

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", lambda *a, **kw: Adapter())
    a = _finding(rule="no-inrush-limit", summary="nothing limits inrush into the bulk capacitors",
                 components=("F1", "C1"), evidence="the BOM has no soft-start part",
                 recommendation="add a soft-start or confirm the fuse's pulse rating")
    b = _finding(rule="fuse-inrush", sev="info", summary="a fast fuse feeds 200 uF directly",
                 components=("F1", "C1", "Q1"), evidence="F1 and C1 to C3 in the BOM",
                 recommendation="check the fuse's I2t against the charging pulse")

    assert dispatch._make_adjudicator({"kind": "openai", "model": "m"})(a, b) is True

    assert seen["user"] == {
        "a": {"rule": "no-inrush-limit", "parts": ["F1", "C1"],
              "summary": "nothing limits inrush into the bulk capacitors",
              "evidence": "the BOM has no soft-start part",
              "recommendation": "add a soft-start or confirm the fuse's pulse rating"},
        "b": {"rule": "fuse-inrush", "parts": ["F1", "C1", "Q1"],
              "summary": "a fast fuse feeds 200 uF directly",
              "evidence": "F1 and C1 to C3 in the BOM",
              "recommendation": "check the fuse's I2t against the charging pulse"},
    }
    # What makes two findings one, and what does not make them two.
    question = " ".join(seen["system"].split())
    assert "one line on a list of things to fix would cover both" in question
    assert "how severe they think it is" in question
    assert "adds a detail or a further point" in question
    assert "When you cannot tell, answer false" in question
    # Every property required: a hosted API in strict mode refuses a schema
    # with an optional one before the model reads anything.
    assert sorted(seen["schema"]["required"]) == sorted(seen["schema"]["properties"]) == ["same", "why"]


def test_an_adjudicator_that_declines_leaves_both_findings() -> None:
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="decoupling-missing")]),
            _panelist("b", [_finding(rule="no-decoupling",
                                     summary="U1 decoupling capacitor is missing entirely")]),
        ],
        adjudicator=lambda a, b: False,
    )
    assert len(merged) == 2


def test_an_adjudicator_that_errors_leaves_both_findings() -> None:
    """Erring toward separate costs a reader a moment; erring toward merged
    loses a finding."""

    def broken(a, b):
        raise RuntimeError("the cheap endpoint is down")

    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="decoupling-missing")]),
            _panelist("b", [_finding(rule="no-decoupling",
                                     summary="U1 decoupling capacitor is missing entirely")]),
        ],
        adjudicator=broken,
    )
    assert len(merged) == 2


def test_the_adjudicator_is_never_asked_about_unrelated_findings() -> None:
    """It can only ever be asked to merge; it is not a filter, and it does not
    get to see — or delete — findings that share nothing."""
    asked: list[tuple[str, str]] = []

    def spy(a, b):
        asked.append((a["rule_id"], b["rule_id"]))
        return True

    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="thermal", summary="U3 will overheat under load",
                                     components=("U3",))]),
            _panelist("b", [_finding(rule="silkscreen", summary="reference designators overlap pads",
                                     components=("J2",))]),
        ],
        adjudicator=spy,
    )
    assert asked == []
    assert len(merged) == 2


def test_an_adjudicator_cannot_remove_a_finding_only_absorb_it() -> None:
    """Every source and every component from the absorbed finding is carried
    into the survivor, so a merge is a fold and never a loss."""
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="decoupling-missing", components=("U1",))]),
            _panelist("b", [_finding(rule="no-decoupling", components=("U1", "C7"),
                                     summary="U1 decoupling capacitor is missing entirely")]),
        ],
        adjudicator=lambda a, b: True,
    )
    assert merged[0]["components"] == ["C7", "U1"]
    assert len(merged[0]["sources"]) == 2


# One problem as two models word it: a rule id each of its own, and three
# words in common out of nineteen.
_RING_A = dict(rule="DFM-RING", sev="error", components=(),
               summary="Vias under the regulator have an annular ring thinner than the fabricator allows")
_RING_B = dict(rule="annular-ring-below-minimum", sev="error", components=(),
               summary="Annular ring on several vias is below the minimum the fab house accepts, "
                       "which the DRC does not catch")
# And one where the words share almost nothing and the parts are the same.
_CAP_A = dict(rule="PWR-DECOUP", components=("U2", "C7"),
              summary="C7 sits 9 mm from the regulator's input pin, too far to hold the supply "
                      "steady during a load step")
_CAP_B = dict(rule="input-capacitor-placement", components=("U2", "C7", "L1"),
              summary="U2's input capacitor is not adjacent to the device, so loop inductance is high")


def _asked() -> tuple[list, object]:
    pairs: list[tuple[str, str]] = []

    def same(a, b):
        pairs.append((a["rule_id"], b["rule_id"]))
        return True

    return pairs, same


def test_two_wordings_of_one_problem_are_put_to_the_adjudicator() -> None:
    """Two models do not write the same sentence. The bar for asking was six
    words in ten in common, which nothing two reviewers wrote about one board
    came near: the most alike of 454 pairs shared 0.24, the adjudicator was not
    asked once, and the report said no finding was corroborated when eleven
    pairs were, read side by side, the same finding."""
    pairs, same = _asked()
    merged = rp.merge(
        [_panelist("a", [_finding(**_RING_A)]), _panelist("b", [_finding(**_RING_B)])],
        adjudicator=same,
    )
    assert pairs == [("DFM-RING", "annular-ring-below-minimum")]
    assert len(merged) == 1 and merged[0]["sources"] == ["a/m", "b/m"]


def test_findings_about_the_same_parts_are_put_to_the_adjudicator_however_worded() -> None:
    assert rp._similar(_finding(**_CAP_A), _finding(**_CAP_B)) < rp._SIMILARITY
    pairs, same = _asked()
    merged = rp.merge(
        [_panelist("a", [_finding(**_CAP_A)]), _panelist("b", [_finding(**_CAP_B)])],
        adjudicator=same,
    )
    assert pairs == [("PWR-DECOUP", "input-capacitor-placement")]
    assert merged[0]["components"] == ["C7", "L1", "U2"]


def test_what_one_reviewer_listed_apart_is_not_put_together() -> None:
    """A reviewer that wrote two findings about one part did not think them
    one finding, and it is the only reviewer either has."""
    pairs, same = _asked()
    merged = rp.merge(
        [
            _panelist("a", [_finding(**_CAP_A), _finding(**{**_CAP_B, "rule": "second"})]),
            _panelist("b", [_finding(rule="silkscreen", summary="reference designators overlap pads",
                                     components=("J2",))]),
        ],
        adjudicator=same,
    )
    assert pairs == []
    assert len(merged) == 3


def _nine_each() -> list:
    """Two reviewers, nine findings each, every one of which could be any of
    the other's: 81 pairs worth asking about."""
    return [
        _panelist(who, [_finding(rule=f"{who}{i}", summary=f"net sig{i} is too long", components=())
                        for i in range(9)])
        for who in ("a", "b")
    ]


def test_the_likeliest_pairs_are_compared_and_there_is_a_most() -> None:
    """Each comparison is a question to a model, and a slow one is the last
    reviewer on a panel as easily as a quick one."""
    asked: list[float] = []

    def never(a, b):
        asked.append(rp._similar(a, b))
        return False

    tally: dict = {}
    merged = rp.merge(_nine_each(), adjudicator=never, tally=tally)

    assert len(merged) == 18
    assert len(asked) == rp._MOST_COMPARISONS < 81
    assert tally["proposed"] == 81 and tally["compared"] == rp._MOST_COMPARISONS
    assert tally["merged"] == 0 and tally["not_compared"] == 81 - rp._MOST_COMPARISONS
    # The nine that are word for word the same came first.
    assert asked[:9] == [1.0] * 9 and max(asked[9:]) < 1.0


def test_an_adjudicator_that_fails_is_not_asked_again() -> None:
    """One that is refused or down is refused or down for every pair, and one
    that does not answer takes its whole patience to say so, each time."""
    calls: list[int] = []

    def down(a, b):
        calls.append(1)
        raise RuntimeError("Error code: 402 - this request requires more credits")

    tally: dict = {}
    merged = rp.merge(_nine_each(), adjudicator=down, tally=tally)

    assert len(calls) == 1
    assert len(merged) == 18
    assert tally["compared"] == 0 and "402" in tally["stopped"]
    assert tally["not_compared"] == 81


def test_a_pair_the_other_comparisons_settled_is_not_one_left_uncompared() -> None:
    """Three reviewers with one finding between them are three pairs and two
    questions: once the first two are one finding and the third has joined
    it, the last pair is that finding and itself."""
    tally: dict = {}
    merged = rp.merge(
        [
            _panelist("a", [_finding(**_CAP_A)]),
            _panelist("b", [_finding(**_CAP_B)]),
            _panelist("c", [_finding(**{**_CAP_B, "rule": "cap-far", "components": ("C7", "U2")})]),
        ],
        adjudicator=lambda a, b: True, tally=tally,
    )
    assert len(merged) == 1 and merged[0]["agreement"] == "3/3"
    assert tally == {"proposed": 3, "compared": 2, "merged": 2, "not_compared": 0, "stopped": ""}
    assert rp._compared_said(tally) == ""


def test_wording_a_finding_had_taken_in_goes_with_it_when_it_is_taken_in() -> None:
    """The likeliest pair is compared first, so the second and third
    reviewers' findings can be one before the first's is compared with them.
    The first then took in the second's summary and left behind the third's,
    which the second was carrying: three reviewers credited, and one of their
    wordings gone from the report (Codex, PR #202)."""
    merged = rp.merge(
        [
            _panelist("a", [_finding(rule="r-a", summary="Regulator input capacitor missing",
                                     components=("U1", "C1"))]),
            _panelist("b", [_finding(rule="r-b", summary="Input decoupling absent",
                                     components=("U1",))]),
            _panelist("c", [_finding(rule="r-c", summary="Absent input decoupling",
                                     components=("U1",))]),
        ],
        adjudicator=lambda a, b: True,
    )
    assert len(merged) == 1 and merged[0]["agreement"] == "3/3"
    assert merged[0]["summary"] == "Regulator input capacitor missing"
    assert merged[0]["merged_summaries"] == ["Input decoupling absent", "Absent input decoupling"]


class _Says:
    """A reviewer with its findings already written."""

    def __init__(self, *findings: dict) -> None:
        self.findings = list(findings)

    def complete_json(self, *a, **kw):
        return {"findings": self.findings}


class _Refused:
    def complete_json(self, *a, **kw):
        raise RuntimeError("Error code: 402 - this request requires more credits")


def test_the_adjudicator_is_the_last_routed_reviewer_that_answered(monkeypatch, tmp_path: Path) -> None:
    """The last routed is the cheapest by the convention a route is ordered
    on, and was the adjudicator whatever had become of it. On the panel this
    comes from it had been refused for lack of credits, and would have been
    asked to compare what the other two found."""
    made: list[str] = []

    def adjudicator_of(entry):
        made.append(entry["endpoint"])
        return lambda a, b: True

    said: list[str] = []
    report = _panel_of(
        monkeypatch, tmp_path,
        [_Says(_finding(**_CAP_A)), _Says(_finding(**_CAP_B)), _Refused()],
        [_BOX, _ROUTER, _HOSTED],
        adjudicator_of=adjudicator_of, progress=said.append,
    )

    assert made == ["router"]
    assert report["adjudication"] == {
        "by": "router", "proposed": 1, "compared": 1, "merged": 1, "not_compared": 0,
        "stopped": "",
    }
    assert report["summary"]["agreed"] == 1
    assert "trust_summary" not in report or "compared" not in report["trust_summary"]
    assert any("comparing" in line and "router" in line and "1 pair" in line for line in said)
    assert "panel: 1 of 1 pair(s) compared were the same finding" in said


def test_a_failed_comparison_is_said_in_the_report(monkeypatch, tmp_path: Path) -> None:
    """Findings left apart because nobody could be asked read exactly like
    findings two reviewers disagree on, and "0 corroborated" like a panel
    that agreed on nothing."""
    def adjudicator_of(entry):
        def down(a, b):
            raise RuntimeError("connection refused")
        return down

    report = _panel_of(
        monkeypatch, tmp_path,
        [_Says(_finding(**_CAP_A)), _Says(_finding(**_CAP_B))], [_BOX, _HOSTED],
        adjudicator_of=adjudicator_of,
    )

    assert report["summary"]["agreed"] == 0 and report["summary"]["findings"] == 2
    assert report["adjudication"]["by"] == "claude"
    assert "connection refused" in report["adjudication"]["stopped"]
    assert "claude" in report["trust_summary"] and "connection refused" in report["trust_summary"]
    assert "may be the same" in report["trust_summary"]


def test_an_adjudicator_that_cannot_be_made_does_not_stop_the_panel(monkeypatch, tmp_path: Path) -> None:
    """It was made before anyone was asked, outside anything that would catch
    it: a reviewer whose adapter could not be built ended the panel there."""
    def adjudicator_of(entry):
        raise RuntimeError("no such provider")

    report = _panel_of(
        monkeypatch, tmp_path,
        [_Says(_finding(**_CAP_A)), _Says(_finding(**_CAP_B))], [_BOX, _HOSTED],
        adjudicator_of=adjudicator_of,
    )

    assert report["summary"]["answered"] == 2 and report["summary"]["findings"] == 2
    assert "no such provider" in report["adjudication"]["stopped"]
    assert "no such provider" in report["trust_summary"]


def test_one_reviewer_alone_has_nothing_to_compare(monkeypatch, tmp_path: Path) -> None:
    made: list[str] = []
    report = _panel_of(
        monkeypatch, tmp_path, [_Says(_finding(**_CAP_A)), _Refused()], [_BOX, _HOSTED],
        adjudicator_of=lambda entry: made.append(entry["endpoint"]),
    )
    assert made == []
    assert "adjudication" not in report


def test_pairs_left_uncompared_for_their_number_are_said(monkeypatch, tmp_path: Path) -> None:
    nine = [_finding(rule=f"r{i}", summary=f"net sig{i} is too long", components=()) for i in range(9)]
    other = [{**f, "rule_id": f"s{i}"} for i, f in enumerate(nine)]

    report = _panel_of(
        monkeypatch, tmp_path, [_Says(*nine), _Says(*other)], [_BOX, _HOSTED],
        adjudicator_of=lambda entry: (lambda a, b: False),
    )

    assert report["adjudication"]["proposed"] == 81
    assert report["adjudication"]["compared"] == rp._MOST_COMPARISONS
    assert report["adjudication"]["not_compared"] == 81 - rp._MOST_COMPARISONS
    assert f"{81 - rp._MOST_COMPARISONS} pair(s) of similar findings were not compared" in report["trust_summary"]


# -- the report ---------------------------------------------------------------


def test_the_report_is_written_under_both_a_stamped_and_a_stable_name(tmp_path) -> None:
    """The stamp keeps history; the stable name is what the UI reads, so a new
    panel run does not require the frontend to go hunting."""
    report = rp._envelope([], [], ["nets.json"], "2026-08-12T09:30:00Z")
    latest = rp.write_report(tmp_path, report)
    assert latest.name == "review_panel.json"
    assert (tmp_path / "review_panel_20260812T093000Z.json").is_file()
    assert json.loads(latest.read_text())["report"] == "review_panel"


def test_an_error_finding_makes_the_report_not_ok() -> None:
    ok = rp._envelope([_panelist("a", [])], rp.merge([_panelist("a", [_finding()])]), [], "t")
    bad = rp._envelope(
        [_panelist("a", [])],
        rp.merge([_panelist("a", [_finding(sev="error")])]),
        [], "t",
    )
    assert ok["ok"] and not bad["ok"]


def test_the_panel_entries_come_from_the_injected_chain(monkeypatch) -> None:
    monkeypatch.setenv(
        "HDM_LLM_CHAIN",
        json.dumps([
            {"provider": "anthropic", "endpoint": "claude", "model": "opus"},
            {"endpoint": "broken"},  # no kind: not a panelist
            {"provider": "ollama", "endpoint": "local", "model": "qwen"},
        ]),
    )
    assert [e["endpoint"] for e in rp.panel_entries()] == ["claude", "local"]


def test_no_chain_means_no_panel_rather_than_a_default_reviewer(monkeypatch) -> None:
    monkeypatch.delenv("HDM_LLM_CHAIN", raising=False)
    assert rp.panel_entries() == []
    monkeypatch.setenv("HDM_LLM_CHAIN", "{not json")
    assert rp.panel_entries() == []


def test_a_panel_run_is_recorded_as_a_run_with_the_report_it_wrote(tmp_path, monkeypatch) -> None:
    """The panel is started by its own command, not by `blpl`, and that
    command recorded nothing: the report was in the Reports tab with no run in
    the app's list to say it came from."""
    from blpl.agent import dispatch
    from blpl.core import run_manifest

    (tmp_path / "board.md").write_text("# T\n")
    pipeline = tmp_path / ".pipeline"
    pipeline.mkdir()
    (pipeline / "nets.json").write_text("{}")
    monkeypatch.setenv(run_manifest.RUN_ID_ENV, "run_panel1")
    monkeypatch.setattr(rp, "panel_entries", lambda: [{"endpoint": "a", "provider": "x", "model": "m"}])
    monkeypatch.setattr(
        rp, "ask_all",
        lambda entries, evidence, progress=None, after=None, landed=None: [
            _panelist("a", [_finding()])],
    )

    # Without the design rules, which a panel also answers into a file of
    # their own (test_rules_panel): this is about the review's.
    assert dispatch.main(["review-panel", "--project-dir", str(tmp_path), "--no-rules"]) == 0
    saved = json.loads((pipeline / "runs" / "run_panel1.json").read_text())
    assert saved["command"] == "review-panel" and saved["source"] == "app" and saved["exit_code"] == 0
    assert [s["step"] for s in saved["steps"]] == ["review-panel"]
    written = sorted(f["path"] for f in saved["steps"][0]["files"])
    assert "review_panel.json" in written and len(written) == 2
    # What it read is not what it wrote.
    assert "nets.json" not in written


def test_the_findings_schema_is_one_openai_strict_mode_takes() -> None:
    """Strict mode refuses a schema with an optional property, or an object
    that may hold others, before the model reads anything. The panel's schema
    is sent in strict mode, so every object in it lists all of its properties
    as required and closes itself."""
    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for value in node:
                yield from objects(value)

    found = list(objects(rp.FINDINGS_SCHEMA))
    assert len(found) == 2  # the reply, and one finding
    for obj in found:
        assert sorted(obj["required"]) == sorted(obj["properties"])
        assert obj["additionalProperties"] is False


def test_a_reviewer_behind_a_proxy_is_asked_with_its_headers(monkeypatch) -> None:
    """Each reviewer is its own endpoint, and one of them can sit behind a proxy
    the others know nothing about: its headers go to it and to nobody else."""
    import json

    proxy = {"CF-Access-Client-Id": "abc.access", "CF-Access-Client-Secret": "s3cret-value"}
    monkeypatch.setenv("BLPL_LLM_HEADERS_SECRET__BOX", json.dumps(proxy))
    asked: list[dict] = []

    class Reviewer:
        def complete_json(self, system, user, schema):
            return {"findings": []}

    def build(kind, model, **kw):
        asked.append(kw)
        return Reviewer()

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", build)

    rp.run_panelist(
        {"provider": "openai-compatible", "endpoint": "box", "model": "m",
         "base_url": "https://box.example/v1", "headers_env": "BLPL_LLM_HEADERS_SECRET__BOX"},
        "evidence",
    )
    rp.run_panelist({"provider": "openai", "endpoint": "cloud", "model": "g"}, "evidence")

    assert asked[0]["headers"] == proxy
    assert not asked[1].get("headers")


def test_a_reviewer_is_asked_for_as_much_reply_as_its_endpoint_gives(monkeypatch) -> None:
    """A reviewer that thinks before it writes spent the 16,384 tokens every
    endpoint was asked for on thinking, and its review was never begun. What
    its endpoint was said to give goes with it to the adapter, and an entry
    that says nothing is built as it was."""
    built: list[dict] = []

    class Reviewer:
        def complete_json(self, system, user, schema):
            return {"findings": []}

    def build(kind, model, **kw):
        built.append(kw)
        return Reviewer()

    monkeypatch.setattr(rp.llm_adapter, "build_adapter", build)

    rp.run_panelist(
        {"provider": "openai", "endpoint": "thinks", "model": "g", "max_output_tokens": 64_000},
        "evidence",
    )
    rp.run_panelist({"provider": "openai", "endpoint": "plain", "model": "g"}, "evidence")

    assert built[0]["max_output_tokens"] == 64_000
    assert built[1]["max_output_tokens"] is None


def test_the_adjudicator_is_asked_through_its_endpoints_limit_too(monkeypatch) -> None:
    from blpl.agent import dispatch

    built: list[dict] = []
    monkeypatch.setattr(
        rp.llm_adapter, "build_adapter", lambda kind, model, **kw: built.append(kw)
    )

    dispatch._make_adjudicator(
        {"provider": "openai", "endpoint": "thinks", "model": "g", "max_output_tokens": 64_000}
    )

    assert built[0]["max_output_tokens"] == 64_000
