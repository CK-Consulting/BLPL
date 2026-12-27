# The workbench

The pipeline turns Markdown into a KiCad project. The workbench is everything
around that: the design conversation, the agents that look things up, the
reusable blocks, the review, and the package a board house quotes from. It exists
because the pipeline alone left the interesting work outside the app — design
chats happened in one window and files got hand-carried into project folders,
which is the kind of friction that quietly ends projects.

## Chat, and why edits are proposals

Every project has a chat panel that can read its design documents and pipeline
artifacts, look parts up, and walk a BOM line by line. It never writes a file
directly. An edit arrives as a **proposal** — a diff you accept or reject —
recorded under `.blpl/proposals/` with the SHA of the file it was based on. Any
design document in the project can be proposed, including a board's own
directory on a multi-board project (`sb-ble/sb-ble.md`); the app's own
directories (`.pipeline/`, `.blpl/`) and non-design files cannot. If
that file changed since, accepting is refused rather than merged, because the
alternative is an assistant quietly overwriting an edit you were in the middle of.

Each tool carries its own approval rule (`approval` in `app/backend/app/agent/registry.py` and `kicad_bridge.py`), and most run without asking: reads, part searches, datasheet fetches, and datasheet extraction, which spends money on a vision model. Some ask once and are then allowed for the rest of the conversation: writing assembly files, running simulations, and routing or moving footprints on a board. A few ask every time: extracting a module, bulk autorouting, changing the board outline and adding a zone. Paths are checked against the project's sandbox *before* you are asked to approve, so a refusal never depends on you noticing a bad path in a dialog.

## Endpoints and per-task routing

An **endpoint** is a place to send a model request: a kind (`anthropic`,
`openai`, `openai-compatible`, `ollama`), a model, optionally a base URL. Each
person adds their own in **Settings → AI model providers/endpoints** and routes
**tasks** to them, in fallback order, in **Settings → Task routing**. A project
can route a task somewhere else in its own settings. One person's setup might
read:

| Task | Tried first | Then |
|---|---|---|
| `chat` | `claude-main` | |
| `stage0` | `local-qwen` | `claude-main` |
| `vision` | `claude-main` | |
| `review_panel` | `claude-main` | `local-qwen` |

An endpoint is known by an id it is given when it is added. Its name is what
you call it, and nothing else: routes and keys refer to the id, so **rename**
changes the label and leaves the key and every route where they were. Names
have to differ within your own endpoints, because a list of two called `local`
cannot be read. There can be several endpoints of one kind, two accounts or
three local servers, and each has its own key, stored encrypted and never
shown again. Removing an endpoint removes its key and takes it out of every
route, the per-project ones included. A task that reads images cannot be
routed to an endpoint that cannot see; the save is refused rather than
silently extracting nothing.

The kind is the API the server speaks, not what it runs on. `ollama` is
Ollama's own API, at the root of the server (`http://host:11434`).
`openai-compatible` is the OpenAI API, whose base URL usually ends in `/v1`
(`http://host:8000/v1`), and is the kind for vLLM, llama.cpp and other local
servers; choose **no auth** for one that wants no key. When **list models** is
answered with an error because the kind or the base URL is wrong for the
server, the same server is asked at the other addresses a model list could be
at. If one of them holds a list, the message names the kind and base URL that
work, and the form for a new endpoint offers them as a button.

`review_panel` is the exception to fallback order: every entry runs.

## Modules — starting from a board that already works

A **module** is a proven block lifted off a finished board: a directory holding
its manifest, the libraries it uses (copied in, under their original names), and
its BOM. It lives in `modules/<name>/` in a project, or in `~/.blpl/modules` to be
shared between them.

The interface is the point. Extraction cuts the netlist at every net touching a
part outside the selection, and those cuts become the module's **ports** — the
contract a carrier board has to satisfy. Plan the extraction first, look at the
ports, then extract; a wrong boundary is much cheaper to fix before the directory
exists.

To use one, name it in the design document:

```markdown
## Modules

- ltc4015-charger — the charger from dev.03, unchanged
- lora-frontend
```

Stage 0 expands each module's parts into the artifact with the module name
prefixed onto every refdes (`ltc4015-charger.U1`), because two modules on one
carrier will both bring a `U1`. It brings the module's wiring too: every part's
pins, recorded at extraction in `bom.json`, go in as connections.

- A **port** keeps its name, and that is how the carrier connects to it: a net
  of the same name on the carrier joins it. Name your carrier's nets after the
  module's ports, or bridge them with a part.
- An **internal** net is prefixed (`ltc4015-charger.CHG_INT`), so two modules'
  private nets never merge.
- A pad KiCad called `unconnected-…` on the source board arrives as NC.

A module that cannot be found is a warning naming where it was looked for, never
a quietly shorter BOM, and one extracted before pins were recorded is a warning
(STAGE0-009) that its parts came in unconnected.

Extraction copies each footprint from the source board's own `fp-lib-table`
first, then the project's `libraries/footprints`, then stock; symbols likewise
from its `sym-lib-table` first. Point it at the directory holding the board,
such as a published `kicad/`. Hidden directories (`.pipeline/` and its old
emits) are never read. The manifest records the board's name (its `.kicad_pro`),
the commit it was read at, and whether that tree had uncommitted changes.

A module carries the circuit, not its layout. For an RF match or a switching
supply the layout is half the design; until placement is carried, copy it by
hand from the source board.

Symbol resolution goes: project `libraries/` → project `modules/` → shared modules
→ `generated/` → stock. A symbol you drew for this project always wins.

## The review panel

Several models reviewing the same board mostly do not find the same things, and
the union is where the value is. Every endpoint routed to `review_panel` reviews
the same evidence pack — built from the deterministic artifacts, so a
disagreement is about the board and not about who read what — and the findings
are merged with attribution.

The pack is seven of the pipeline's artifacts, where they exist: the parsed
design (the parser's reading, or a model's where there is no parser's), the
bill of materials, library coverage, library gaps, the nets, the
validation summary and the design review. One that does not exist is named to
the reviewers as missing. Each goes in without its indentation, and no more
than 60,000 characters of any one. An artifact that is a link, or a
`.pipeline/` folder that is one, is not read through: a link can point outside
the project, and what a panel reads goes to its reviewers. The reviewers are
told, and the report lists it under `evidence_linked`.

The pack is sized to the reviewer with the least room. Each reviewer's server
is asked how large its window is, and when the pack and the answer would not
both fit the smallest, the largest artifacts are cut from the middle until they
do. Every reviewer is shown that one pack. The report names the reviewer the
pack was sized for (`evidence_sized_for`) and how much of which artifact was
left out (`evidence_cut`), and the line under the reviewers says the same. To
have the whole pack reviewed, start that server with a larger window or take it
off the panel.

Agreement ranks a finding; it never suppresses one. A finding only one reviewer
raised is kept and labelled single-source, which is usually the one the others
missed. Grouping is deterministic code; only near-duplicates go to a cheap
adjudicator, which may fold two findings together or decline, and cannot delete.

A pair of findings is put to the adjudicator when the two come from different
reviewers and share a tenth of the words of their summaries or a third of the
parts they name, whatever severity each reviewer gave. The adjudicator is shown
each finding whole (rule, parts, summary, evidence and recommendation) and
asked whether one line on a list of things to fix would cover both: wording,
which evidence is cited, severity, and one finding saying more than the other
do not make them two. Reviewers that agree on a finding and rated it
differently leave it at the worst of their ratings, with each reviewer's own
under `rated`.

The adjudicator is the last routed reviewer that answered. At most 60 pairs
are compared in a run, likeliest first: the pair most alike in words, in parts
and in what each reviewer called the rule, taken together. No two findings are
compared twice, and an adjudicator that fails is not asked again. The report
records how it went under `adjudication`: who compared, and how many pairs were
proposed, compared, found the same and left uncompared. When pairs were left,
the line under the reviewers says so: two findings listed separately may then
be one finding, and the corroborated count is the least it could be.

A reviewer whose reply cannot be read has not answered. A finding needs a
summary; one without is left out and counted, and the report says how many each
reviewer is short by. If none of a reviewer's findings can be read, or the reply
has no list of findings at all, that reviewer is reported as not having answered,
with what came back, and never as one that found nothing.

Output lands in `.pipeline/review_panel.json` and renders in the Reports tab.
The run is recorded in `.pipeline/runs/` like a pipeline run, so the report can
be traced to the run that wrote it.

Both of a panel run's files are written each time a reviewer finishes, not
once at the end. Until the last reviewer is done the file is the report so far:
it has `"partial": true`, lists under `waiting_on` the reviewers that have not
finished, and holds the findings (and the rule answers) of those that have,
grouped but not yet compared with each other. Its summary line says so, which
is the line the Reports tab shows under the report. The finished report
replaces it under the same name, and only a finished report gets a dated copy.
So a panel with one slow reviewer can be read, or stopped, once the others are
in: a partial report still there after its run has ended is what a stopped run
had, and names who never answered.

### The design rules, put to the panel

A panel run asks a second question. Each reviewer that answered the review is
then asked the 27 design rules, one answer per rule by its id: `pass`, `gap`,
`not_recorded`, `not_applicable` or `cannot_check`, with what is true in the
design, where it was read, and what to change. The answers are written to
`.pipeline/rules_panel.json`, with a dated copy beside it, by the same run that
writes the review. `--no-rules` on the command leaves the question out.

The reviewers are not shown the review's evidence pack for this. A rule is
answered from the design documents, so they are shown, in one request:

- the rules: the `protection-circuits`, `routed-board-review` and
  `enclosure-design` skills, and the section of `hardware-design` that states
  rules;
- the design documents, each line numbered so a place can be cited: the design
  markdown and `project.yaml` of the project and of the board, and the
  Markdown files directly in `design-notes/` and in the project's `docs/`. A
  project that keeps its decision record under `docs/` states requirements
  there and nowhere else; with it left out, reviewers answered that nothing
  stated them. A large record adds to `needs_tokens` accordingly;
- the reports that bear on the rules, where the board has them: the bill of
  materials, the nets, library gaps, the validation summary and the design
  review. One it does not have is named as missing.

Not shown: `design-notes/rules-review.md` and `.json`, which answer the same
rules and would be handed back; anything under `datasheets/`, `references/` or
`retrieved/`; a file on the project's LLM-ignore list; and anything that is a
link or is in a folder that is one, since a link can point outside the project.
The last two are listed in the report under `shown.left_out`.

All of it is shown whole, or the reviewer is not asked. A document cut to fit
would be answered "nothing in the project says" about what was cut. The report
gives the size of the request as `needs_tokens`, with room for the answer; a
reviewer whose server states a smaller window is not asked the rules, and its
entry under `panel` says so with both numbers. It still reviews. A reviewer
that did not answer the review is not asked either.

What each status means is told to the reviewers in the words of the
`rules-review` skill, its "Status" section, which is read from the skill when
the panel sits. A person doing the review by hand and a model on the panel are
given one text, so a difference between their answers is a difference about the
design. The section says, among other things, that a rule passes on what its
own check asks for, that a requirement nobody wrote down is `not_recorded`
and not a `gap`, and that what the owner wrote in the project counts as
recorded.

Every answer is kept as it was given, under its rule. A rule is headed by the
least settled answer it got (a gap before not recorded, before cannot check,
before pass, before not applicable), and `differ` marks a rule the reviewers
gave different statuses to: one reviewer's pass does not settle what another
found open. `summary.blocking_open` lists the blocking rules some reviewer left
open. `problems` lists answers that do not stand as answers: a pass that cites
no place, a gap with nothing to do, and a document line cited that is past the
end of the file or in a file the reviewer was not shown.

This is not the hand-written design rules review, and does not replace it.
`design-notes/rules-review.json` is written by one reviewer following the
`rules-review` skill, who can open every file including the routed board, and
it records the run whose board it read. A panel neither reads nor writes it.
The panel's answers are several reviewers' readings from one request each,
made again on every panel run.

## Simulation

The schematic analyzer detects simulatable subcircuits — RC and LC filters,
dividers, opamp stages, crystal load networks — but detection only proves the
topology exists, not that it lands on the right numbers. Stage 8 now runs
kicad-happy's SPICE testbenches over exactly those detections, and the chat can
re-run them (`simulate_subcircuits`, or `blpl spice`) to narrow to one type or
sweep component tolerances with `--monte-carlo`.

A pass here is narrower than it looks, so the report distinguishes four
outcomes rather than counting failures:

- **skipped** — no simulator installed. ngspice, LTspice and Xyce are all
  third-party; the skip carries the install hint.
- **nothing to simulate** — the run happened and built no testbench. A crystal
  drawn without its load caps lands here, which is a design gap rather than a
  clean result.
- **nothing measured** — testbenches ran and returned no numbers. This is the
  normal LTspice outcome: kicad-happy's templates carry their `.meas` in ngspice
  `.control` blocks, so LTspice sweeps correctly and reports nothing readable.
- **measured** — real pass/warn/fail counts, and whether PCB parasitics were
  included. On an unrouted board they are not, so a pass is about the topology
  and not the layout.

Only the last is verification, and the Reports tab labels the other three
"nothing verified" — the fab banner above it is computed from placeholders and
emitter defects alone, so it can read "no blockers" on a board whose analog side
nobody has checked.

## Release

The Release tab builds the package a contract fab quotes from: gerbers, drill
files, placement, a BOM grouped by part, and the native KiCad project — every
file checksummed in one zip.

Asked for, it also holds the board as an ODB++ job, `odb/<project>-odb.zip`, from `kicad-cli pcb export odb`. That is one file a fab's CAM can read instead of reassembling gerbers, drill and placement. It is exported at six decimal places of a millimetre: `kicad-cli`'s default of two rounds every coordinate to 10 um. And it is opened and checked for a layer matrix and a populated step before the step counts as done, because `kicad-cli` exits 0 on boards it could not make sense of.

Asked for (`--step`), it also holds the assembled board as one 3D file, `3d/<project>.step`, for the enclosure's CAD: the export Stage 8 reviews (`kicad-cli pcb export step`), made again from the board the package ships and measured from the design's own origin. Parts marked do-not-populate are left out. A part with a body that is not in the file, because its model file was not found or its footprint names no model, is named in the step's detail; `kicad-cli` exits 0 either way. The file is checked to be STEP before the step counts as done. A second file, `3d/<project>-detailed.step`, is the same export with `--include-tracks --include-pads --include-zones --include-inner-copper --include-silkscreen --include-soldermask`: the board with its copper, silkscreen and solder mask drawn in. It is its own step (`step-detailed`), checked the same way, and never replaces the plain file, which is the one the enclosure's CAD wants.

It always holds `board-specs.md` at its root: the bare-board order details that quote forms ask for and that no quoting site reads from KiCad files. Copper weight, laminate, Tg, colours, gold fingers, via protection and castellation come from `fabrication:` in `project.yaml`; minimum trace and drill are measured on the routed board, and spacing is the smallest net-class clearance. Anything `project.yaml` does not say is listed as not specified, because a default nobody chose should be visible as one.

Asked for, it also holds a CircuitHub design package, `circuithub/<project>-circuithub.zip`. CircuitHub imports KiCad natively and turns gerbers down, since they lose the part numbers and polarity it reads from the schematic, so the package is the published project and a BOM in the columns its import recognises, with parts the assembler does not fit marked DNP. A `kicad/` folder holding more than one board is refused rather than guessed between.

The gate runs **before** the export. kicad-happy's `fab_release_gate` reads the
Stage 8 analysis and decides whether the board may be sent; a gate that could not
run is reported as unknown, never as a pass. A refused board still gets its
package, carrying `READ-ME-FIRST.txt` *inside the zip*, because the zip is what
gets emailed and the refusal has to travel with it.

### Assembly uploads

The grouped BOM in the package is what a *human* reads. Neither assembly house
accepts it, and they do not accept each other's either — so the build also writes
`assembly/jlcpcb/` and `assembly/pcbway/`, each with the BOM and placement file
in that house's own columns.

They differ because the houses source differently. **JLCPCB** orders assembly by
LCSC part number; kicad-happy's translator leaves that column blank by design, so
BLPL fills it by resolving each MPN through LCSC — and reports stock, since a
C-number with no stock is not a part you can order. **PCBWay** sources turnkey by
MPN, takes different columns entirely, and ships no script, so that writer is
BLPL's. Its SMD/THT column is read out of the footprint library rather than
guessed from the footprint name, and left blank when the library has no answer:
a wrong mounting type is a re-quote at best.

The placement file is filtered against the BOM for both — a CPL naming parts the
BOM never mentioned is rejected on upload, and the rejection names neither file.
Anything that will cost a round-trip with the fab (no LCSC number, zero stock, no
MPN, a placed part with no BOM line) is carried onto the release step rather than
swallowed.

`blpl bom-check` asks the complementary question of the emitted schematic: which
parts cannot be ordered *at all* yet. A board can pass every electrical check and
still be unorderable, and that stays invisible until somebody tries.

Bulk autorouting is available where the routing is housekeeping rather than
constrained: `kicad-cli` exports Specctra DSN, Freerouting's jar routes it,
`kicad-cli` imports the SES back. Set `FREEROUTING_JAR` to the jar's path — it is
never guessed at, since a wrong guess would leave a board unrouted while
reporting a completed run. The board is snapshotted first and DRC afterwards
decides whether the result stays.

## Working inside KiCad

With a kicad-ai-assistant server reachable (its URL in `blpl.toml` under
`[mcp.kcaa]`), the chat can route, place, add zones and set net classes on a real
board. BLPL exposes an allowlist of those tools under its own policy — what the
server advertises does not decide what the assistant may do — and a partial tool
set disables the bridge with the missing names rather than failing three-quarters
through a route. The working tree is committed to a ref before the first edit, so
"undo that routing attempt" is one call.

## Frontend tests

```
cd app/frontend && npm test        # once
cd app/frontend && npm run test:watch
```

Vitest in jsdom, and they run inside the image build — a failing test stops the
image the way a type error does, because a suite nobody runs is worse than no
suite at all.

What is worth testing here is behaviour that only exists in a DOM: whether a
control is disabled and why, whether a folded group hides its contents, whether
an error is rendered somewhere a person will actually see it. Several of the
bugs these cover were shipped and then found by hand — a tree that opened fully
expanded, an approval prompt off the bottom of the scroll, a "lost turn" card
that only appeared if you happened to be watching when the turn died.
