"""`python -m blpl.agent.dispatch` — batch agent work as a durable run.

Long jobs (extracting a 40-part BOM's datasheets) belong in the batch lane: a
subprocess under RunManager, so they inherit durability, log replay, stop, and
boot recovery instead of dying with whatever browser tab started them. The
interactive lane in app/chat.py handles the short, approval-shaped work.

Credentials arrive the way stage subprocesses already get them — in the
environment, never on a command line — so a `ps` listing during a run shows
nothing worth stealing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from blpl.core.llm_adapter import entry_headers
from blpl.core.llm_chat import Endpoint


def _endpoint_from_env() -> Endpoint:
    """Rebuild the routed endpoint the app resolved for this task.

    The parent injects HDM_LLM_CHAIN (the same shape stages get), so the batch
    lane honours per-task routing without re-implementing the resolver.
    """
    chain = json.loads(os.environ.get("HDM_LLM_CHAIN", "[]"))
    if not chain:
        raise SystemExit("no HDM_LLM_CHAIN in the environment — nothing to run with")
    first = chain[0]
    key_env = first.get("key_env") or ""
    return Endpoint(
        name=first.get("endpoint") or first.get("provider", ""),
        kind=first.get("provider", "anthropic"),
        model=first.get("model", ""),
        api_key=os.environ.get(key_env) if key_env else None,
        base_url=first.get("base_url") or None,
        # The app names an endpoint by an id and sends its name for the log.
        id=str(first.get("id") or ""),
        headers=entry_headers(first) or (),
    )


def _cmd_datasheets(args: argparse.Namespace) -> int:
    from blpl.agent.tools.datasheets import extract_datasheet

    project = Path(args.project_dir).resolve()
    cache = project / "datasheets" / "extracted"
    endpoint = _endpoint_from_env()
    print(f"dispatch: {len(args.mpn)} part(s) via {endpoint.name} ({endpoint.model})", flush=True)

    failures = 0
    for mpn in args.mpn:
        pdf = Path(args.pdf_dir or (project / "datasheets")) / f"{mpn}.pdf"
        if not pdf.is_file():
            # Reported, never skipped silently: a part with no PDF is a gap in
            # the run, and the summary must say so.
            print(f"  {mpn}: no PDF at {pdf} — skipped", file=sys.stderr, flush=True)
            failures += 1
            continue
        run = asyncio.run(
            extract_datasheet(
                mpn, pdf, cache, endpoint,
                force=args.force,
                retry_failed=args.retry_failed,
                on_progress=lambda m: print(f"  {m}", flush=True),
            )
        )
        summary = run.to_dict()
        print(f"  {mpn}: {json.dumps(summary)}", flush=True)
        if not run.ok:
            failures += 1
    print(f"dispatch: {len(args.mpn) - failures}/{len(args.mpn)} succeeded", flush=True)
    return 1 if failures else 0


def _cmd_review_panel(args: argparse.Namespace) -> int:
    from blpl.agent import review_panel, rules_panel

    from blpl.core import project_manifest

    project = Path(args.project_dir).resolve()
    pipeline = project_manifest.pipeline_dir(project)
    man = project_manifest.discover(project)
    board = None if man.implicit else getattr(args, "board", None)
    if not man.implicit and board is None:
        names = ", ".join(b.name for b in man.boards)
        print(
            f"error: {project.name} has more than one board ({names}). Say which with --board.",
            file=sys.stderr,
        )
        return 2
    if board is not None and man.board(board) is None:
        print(f"error: no board {board!r} in {project.name}", file=sys.stderr)
        return 2
    entries = review_panel.panel_entries()
    print(
        f"panel: {len(entries)} reviewer(s): "
        + ", ".join(e.get("endpoint") or e.get("provider", "?") for e in entries),
        flush=True,
    )

    # The design rules, put to each reviewer once its review is in. Made
    # before anyone is asked, so that every reviewer is shown the documents as
    # they are now, whatever is saved while a slow one answers.
    sitting = None if args.no_rules else rules_panel.Sitting(project, entries=entries, board=board)

    def landed(so_far: dict) -> None:
        # Both files as they stand, each time a reviewer is done, under the
        # names the app reads. They were written once, when the slowest
        # reviewer had answered, and a run stopped before then left nothing of
        # the reviewers that had answered in its first minutes.
        review_panel.write_report(pipeline, so_far, board, dated=False)
        if sitting is not None:
            rules_panel.write_report(
                pipeline, sitting.report(now=so_far["generated_at"], partial=True), board,
                dated=False,
            )

    report = review_panel.run(
        pipeline, entries=entries, board=board,
        after=sitting.after if sitting else None,
        landed=landed,
        # Made by the panel, once it knows who answered: the cheapest routed
        # reviewer that did arbitrates near-duplicates. Made here, before
        # anyone was asked, it was the last routed whatever became of it, and
        # one that could not be built ended the panel before it began.
        adjudicator_of=None if args.no_adjudicator else _make_adjudicator,
        # Who is being asked and how each one ended, as it happens: a slow
        # reviewer is most of an hour in which this log otherwise says nothing.
        progress=lambda line: print(line, flush=True),
    )
    path = review_panel.write_report(pipeline, report, board)

    for member in report["panel"]:
        state = f"failed: {member['error']}" if member["error"] else f"{member['findings']} finding(s)"
        print(f"  {member['model_id']}: {state}", flush=True)
    s = report["summary"]
    print(
        f"panel: {s['findings']} finding(s) from {s['answered']}/{s['panelists']} reviewers "
        f"({s['agreed']} corroborated, {s['single_source']} single-source) → {path.name}",
        flush=True,
    )
    if report.get("trust_summary"):
        print(f"panel: {report['trust_summary']}", file=sys.stderr, flush=True)
    if sitting is not None:
        _write_rules(rules_panel, sitting, pipeline, board, report)
    # A panel that produced findings has done its job; errors in the board are
    # the report's content, not this command's failure.
    return 0 if s["answered"] else 1


def _write_rules(rules_panel, sitting, pipeline: Path, board: str | None, review: dict) -> None:
    """Write what the reviewers answered to the design rules, and say it.

    Under the review's own time, so the two files of one run pair. Written
    when the panel did not sit as well, saying why: the answers of the panel
    before this one would otherwise stand as if nothing later had been tried.
    """
    asked = sitting.report(
        reason=f"the review panel did not sit: {review.get('reason', '')}" if review["skipped"] else "",
        now=review["generated_at"],
    )
    path = rules_panel.write_report(pipeline, asked, board)
    s = asked["summary"]
    if asked["skipped"]:
        print(f"panel: design rules: not asked: {asked['reason']} → {path.name}", flush=True)
    else:
        unanswered = f", {s['unanswered']} not answered" if s["unanswered"] else ""
        print(
            f"panel: design rules: {rules_panel._counted(s['counts'])}{unanswered}, "
            f"from {s['answered']} of {s['panelists']} reviewers → {path.name}",
            flush=True,
        )
    if s["differ"]:
        print(f"panel: reviewers differ on {s['differ']} rule(s)", flush=True)
    for row in s["blocking_open"]:
        print(f"panel: blocking and open: {row['id']} ({row['status'].replace('_', ' ')})", flush=True)
    if asked["problems"]:
        # Counted here and listed in the file: there can be one for every
        # rule and reviewer, and this is a run's log.
        print(
            f"panel: {len(asked['problems'])} answer(s) do not stand as answers "
            f"(a pass that cites no place, a gap with nothing to do); see problems in {path.name}",
            flush=True,
        )
    if asked.get("trust_summary"):
        print(f"panel: {asked['trust_summary']}", file=sys.stderr, flush=True)


def _make_adjudicator(entry: dict):
    from blpl.core import llm_adapter

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["same"],
        "properties": {
            "same": {"type": "boolean"},
            "why": {"type": "string"},
        },
    }
    key_env = entry.get("key_env") or ""
    adapter = llm_adapter.build_adapter(
        entry.get("provider") or entry.get("kind"),
        entry.get("model") or None,
        api_key=os.environ.get(key_env) if key_env else None,
        base_url=entry.get("base_url") or None,
        headers=entry_headers(entry),
        max_output_tokens=llm_adapter.entry_output_limit(entry),
    )

    def adjudicate(a: dict, b: dict) -> bool:
        result = adapter.complete_json(
            "Two reviewers of the same board wrote these findings. Answer only whether they "
            "describe the SAME underlying problem, such that fixing one fixes the other. "
            "When unsure, answer false: leaving a duplicate on the report costs a reader a "
            "moment, and wrongly merging loses a finding.",
            json.dumps({"a": a["summary"], "b": b["summary"]}, indent=2),
            schema,
        )
        return bool(result.get("same"))

    return adjudicate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blpl.agent.dispatch")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("datasheets", help="Extract structured specs from cached datasheet PDFs.")
    p.add_argument("--project-dir", required=True)
    p.add_argument("--mpn", action="append", required=True, help="Repeatable.")
    p.add_argument("--pdf-dir", help="Where the PDFs are (default <project>/datasheets).")
    p.add_argument("--force", action="store_true", help="Re-extract even where results exist.")
    p.add_argument("--retry-failed", action="store_true", help="Re-run only failed tasks.")
    p.set_defaults(func=_cmd_datasheets)

    r = sub.add_parser(
        "review-panel",
        help="Review the pipeline artifacts with every endpoint routed to review_panel.",
    )
    r.add_argument("--project-dir", required=True)
    r.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. The panel reads "
            "that board's artifacts and writes that board's report."
        ),
    )
    r.add_argument(
        "--no-adjudicator",
        action="store_true",
        help="Skip the near-duplicate merge step; leaves similar findings separate.",
    )
    r.add_argument(
        "--no-rules",
        action="store_true",
        help=(
            "Do not ask the reviewers the design rules. Without this each reviewer that "
            "answers the review is also asked every rule, and the answers are written to "
            "rules_panel.json."
        ),
    )
    r.set_defaults(func=_cmd_review_panel)

    args = parser.parse_args(argv)
    # Record what this command writes under .pipeline/, as `blpl` does for a
    # stage (see blpl.core.run_manifest). A panel run left no record, so its
    # report was the one file in the Reports tab that no run accounted for: the
    # app could say when the file was written and not which run in its own
    # list had written it.
    from blpl.core import run_manifest

    proj = Path(args.project_dir)
    if not proj.is_dir():
        return args.func(args)
    with run_manifest.recording(
        proj, command=args.command, board=getattr(args, "board", None)
    ) as rec:
        rc: int | None = None
        try:
            rc = args.func(args)
            return rc
        finally:
            rec.finish(rc)


if __name__ == "__main__":
    raise SystemExit(main())
