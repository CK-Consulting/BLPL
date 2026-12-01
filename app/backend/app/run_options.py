"""What a pipeline run can be asked to do differently, one switch each.

`blpl run` has flags that change what its stages do, and the app's pipeline
runner passed none of them: a run from the browser was always the default run,
and re-resolving the BOM or skipping the simulations meant a shell. Each
option here is one of those flags with the words the run panel shows beside
its tick box, so the list the server accepts and the list the user is offered
are one list.

``stages`` are the stages the flag acts on. An option is offered, and accepted,
only when the range being run reaches one of them: `--full` on a stage5-to-8
run would be accepted by the CLI and do nothing, which reads as a setting
that did not work.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Option:
    id: str
    stages: tuple[str, ...]
    args: tuple[str, ...]
    label: str
    help: str
    hint: str = ""
    #: Options sharing a group exclude one another.
    group: str = ""

    def public(self) -> dict:
        return {"id": self.id, "stages": list(self.stages), "label": self.label, "help": self.help,
                "hint": self.hint, "group": self.group}


_READS_STAGE0 = ("stage0", "stage1", "stage4", "stage5")

OPTIONS: tuple[Option, ...] = (
    # The mode decides more than Stage 0: Stages 1, 4 and 5 read the model's
    # artifact whenever it is set, on a run that starts after Stage 0 as well.
    Option("stage0_llm", _READS_STAGE0, ("--stage0", "llm"),
           "Use a model's reading of the design",
           "Stage 0 also reads the markdown with the model routed to stage0, and Stages 1, 4 and 5 "
           "work from the model's reading instead of the built-in parser's.",
           "For a document the built-in parser misreads. Uses model quota, and the result can differ "
           "from run to run. A later run without this option goes back to the parser's reading.",
           group="stage0"),
    Option("stage0_both", _READS_STAGE0, ("--stage0", "both"),
           "Use a model's reading, and compare",
           "As above, and Stage 0 also reports where the model's reading and the built-in parser's disagree.",
           "A check on either reading after a large edit to the markdown. Uses model quota.",
           group="stage0"),
    Option("full", ("stage1",), ("--full",),
           "Re-resolve every part",
           "Stage 1 looks up every BOM row again instead of reusing rows whose description has not changed.",
           "This discards corrections made to the BOM by hand. Use it after a change to the part libraries, not as a habit.",),
    Option("auto_fill_gaps", ("stage3",), ("--auto-fill-gaps",),
           "Generate placeholder symbols",
           "Stage 3 draws a plain rectangular symbol for any part that has none in the libraries, when its pin count is known.",
           "Gets a first board out while the real symbols are still to be drawn. A placeholder's pins are numbered, not named: replace it before trusting ERC.",),
    Option("no_autoroute", ("stage6a",), ("--no-autoroute",),
           "Skip routing",
           "Stage 6a is skipped. The board is written unrouted, and the review treats its open nets as expected.",
           "Saves the routing time while you are still working on placement or the schematic.",),
    Option("no_emc", ("stage8",), ("--no-emc",),
           "Skip the EMC checks",
           "Stage 8 leaves out its EMC rule pass, the slowest of the review's analysers.",
           "For a quick look at the other findings. Run it before a release.",),
    Option("no_spice", ("stage8",), ("--no-spice",),
           "Skip the simulations",
           "Stage 8 does not simulate the subcircuits it detects (dividers, filters, regulators' feedback).",
           "Saves a little time. The simulations catch wrong resistor values that nothing else does.",),
    Option("no_lifecycle", ("stage8",), ("--no-lifecycle",),
           "Skip the distributor audit",
           "Stage 8 does not ask the distributors whether each part is still active and in stock.",
           "Saves the network calls when you are not about to order.",
           group="lifecycle"),
    Option("lifecycle", ("stage8",), ("--lifecycle",),
           "Force the distributor audit",
           "Stage 8 runs the distributor audit even when no distributor key is set, and reports what it could not check.",
           group="lifecycle"),
)

_BY_ID = {o.id: o for o in OPTIONS}


class BadOptions(ValueError):
    pass


def args_for(ids: list[str], stages: list[str]) -> list[str]:
    """The `blpl run` flags for these options, for a run over ``stages``.

    Refused, each with its reason: an id that is not an option, one whose
    stage the run does not reach, and two from one group.
    """
    out: list[str] = []
    groups: dict[str, str] = {}
    for oid in dict.fromkeys(ids):  # a repeat is one request, in first-seen order
        opt = _BY_ID.get(oid)
        if opt is None:
            raise BadOptions(f"unknown run option {oid!r}; known: {', '.join(_BY_ID)}")
        if not set(opt.stages) & set(stages):
            raise BadOptions(f"{oid} acts on {' and '.join(opt.stages)}, which this run does not reach")
        if opt.group:
            if opt.group in groups:
                raise BadOptions(f"{groups[opt.group]} and {oid} cannot both be set")
            groups[opt.group] = oid
        out += opt.args
    return out
