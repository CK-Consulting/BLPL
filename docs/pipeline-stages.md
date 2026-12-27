# Pipeline Stages

Every stage consumes and produces JSON/YAML artifacts validated against the schemas in `core/schemas/*.v1.json`. Each stage is standalone — run one in isolation or chain them via `blpl run --from stageX --to stageY`.

## Stage 0 — Markdown → design_artifact

**Inputs**: every `*.md` file at the project root.
**Output**: `.pipeline/design_artifact.deterministic.json` (validated against `design_artifact.v1.json`).

Two modes:

- **Deterministic** (`blpl stage0-det`): a stdlib markdown-pipe-table extractor classifies tables as BOM-like or pinout-like by column header.
- **LLM** (`blpl stage0-llm`): same inputs, but an LLM extracts the structured artifact. Useful when table shapes are ambiguous or headings are unconventional.

The `stage0-compare` subcommand diffs the two outputs so you can see where the deterministic parser missed something.

What ends up in `design_artifact.json`:

- `components[]` — BOM references: `local_id`, `description`, `source_ref` (file+line).
- `connectors[]` — pinout tables: `local_id` + `pins[] = {pin, signal, function, voltage}`.
- `subsystems[]` — optional logical groupings.
- `raw_nets[]` — pre-synthesis net references.
- `warnings[]` — what could not be extracted cleanly (omitted when there is nothing to say).

### Anchoring a pinout table

A pinout table binds to the nearest heading above it that contains a
**refdes-shaped token**: `J` or `U` followed by a number (`J2`, `U1`) or an
underscore-qualified name (`J_USB_C`, `U_GNSS`). The token may sit anywhere in the
heading, so all of these work:

```
## J_USB_C Pinout
## J2: nRF FFC
## 3.1 J_HALOW (u.FL)
## Connector J_USB_C — USB-C receptacle (24-pin)
## U_GNSS (LC76G-PA) pinout
```

Headings with no refdes (`## Power input pinout`) do not anchor. Such a table is
**not** discarded — its pins are kept under a placeholder `UNKNOWN_1`, `UNKNOWN_2`,
… and a `STAGE0-001` warning is written to the artifact and printed to stderr with
the file, line, and how to fix it. Each unanchored table gets its own placeholder,
so two of them never merge into one part.

The warning codes:

| Code | Meaning |
|---|---|
| `STAGE0-001` | Pinout table has no refdes heading to anchor to. |
| `STAGE0-002` | Rows skipped — each was missing a pin number or a signal name. |
| `STAGE0-003` | Table classified as a pinout produced no usable pins (column-name mismatch). |
| `STAGE0-004` | Table matched neither the BOM nor the pinout shape, so nothing reads it. |

Run `blpl doctor` to see all of this — plus grouped pin ranges, fake no-connect
placeholders, and missing footprints — *before* running the pipeline.

## Stage 1 — Component resolution + connector synthesis

**Input**: `design_artifact.deterministic.json`.
**Output**: `.pipeline/bom.json` (validated against `bom.v1.json`).

Two parts:

1. **LLM pass** for `components`. Resolves each row to canonical MPN, manufacturer, package, pin_count, and suggested KiCad symbol/footprint refs (`symbol_hint`, `footprint_hint`). Emits a confidence score per row.
2. **Deterministic connector synthesis** for `connectors`. Walks each connector entry and appends a BOM row with `role: "connector"`. Uses regex heuristics on `local_id` + signal-set patterns (e.g. `PERp0/PERn0` → mini-PCIe; `TMS/TCK/TDI` → JTAG; pin count → generic header). Dedupes against LLM-resolved rows.

You can re-run synthesis without the LLM:

```bash
blpl stage1-synthesize-connectors --project-dir <proj>
```

## Stage 2 — Library coverage lookup

**Input**: `bom.json`, `kicad-symbols/`, `kicad-footprints/`.
**Output**: `.pipeline/coverage_report.json` (validated against `coverage_report.v1.json`).

For every BOM row, reports whether its `symbol_hint`/`footprint_hint` exists in the KiCad library, with match type `exact` / `fuzzy` (Jaccard over tokens) / `miss`. Drives Stage 3's gap-filling.

## Stage 3 — Gap-fill + classifier

**Inputs**: `bom.json`, `coverage_report.json`.
**Output**: `.pipeline/gaps.json` + `.pipeline/gaps.md`. May also mutate `bom.json` (pin_map fields).

Two workstreams:

1. **Per-row gap records** — for every `miss` or `needs_variant` coverage row, emit an entry in `gaps.md` either auto-resolved (when `--auto-fill-gaps`, and Stage 3 can safely generate a generic N-pin symbol) or an actionable user prompt with the exact input path and CLI command to resolve.
2. **Pin-map classifier** — runs over every BOM row regardless of coverage. Routes to one of four buckets:
   - `passive_2pin` (R/C/L/LED/fuse) → identity pin_map, `Device:R/C/L/...` symbol, 0603 default footprint.
   - `generic_connector` (USB/barrel/FFC/M.2/mini-PCIe/headers) → pin_map derived from the library symbol's pin-name table.
   - `small_signal_3pin` (SOT-23 BJT/MOSFET) → standard G/D/S or B/C/E map.
   - `specific` (FPGA/MCU/PMIC/custom IC) → actionable user prompt, do not auto-resolve.

Resolve specific parts with:

```bash
blpl resolve-pin-map --project-dir <proj> --local-id U1 --lib-symbol <Lib:Name>
blpl resolve-pin-map --project-dir <proj> --local-id U1 --csv path/to/pinout.csv
```

## Stage 4 — Net synthesis

**Inputs**: `design_artifact`, `bom.json`.
**Output**: `.pipeline/nets.json` (validated against `nets.v1.json`).

Collapses every pinout entry into nets, where **signal name = net name**. Implements:

- Net-class assignment via regex rules (`^(GND|VCC|V_|…)` → `Power_Bulk`; `^USB3_|SS_[RT]X[+\-]` → `USB3_Diff_90Ohm`; etc.).
- Differential-pair detection and tagging (`_P/_N`, `_TX/_RX` pairs).
- Signals that mean "not connected" are dropped and never become nets: the bare spellings (`NC`, `N/C`, `N.C.`, `-`, `DNC`), anything beginning with `NC_` (the per-pin form doctor asks for, so thirty open pins do not collapse into one net), and `Reserved`. Stage 5 uses the same predicate to mark those pins with KiCad no-connect flags.
- A **GPIO map** (`GPIO | Signal | Destination`) under a heading naming the host (`## U1 GPIO assignment`) binds host pins to nets. When the host also has a full pinout table, the map re-homes the pin: ball `A4` listed as `PB6` in the pinout and as `I2C_SCL` in the map ends up on `I2C_SCL`, and the one-pin `PB6` net disappears rather than shorting to it. Rows whose pin is `TBD` are counted, never guessed.
- Refdes-aware deduplication (same pin-number can't appear twice).
- A **Connections table** (`| Ref | Pin 1 | Pin 2 |`, or `| Ref | Pin | Net |`) connects parts that have no pinout table — passives, above all. Stage 0 records its rows exactly as pinout rows, so they join nets the same way; a pin it and a pinout table disagree about is `STAGE0-007`, an error: the row is not applied and stage 0 exits 1. A grouped BOM row (`C1, C2, C3`, `R1-R6`) becomes one part per reference.
- **`STAGE4-007` is an error**: a placed part no net reaches (mounting holes, fiducials and `not_placed` parts excepted). Stage 4 still writes `nets.json` and exits 1. On verdacor-ear-tag it named all eighteen passives, which every later stage had placed and emitted as unconnected without a word. The `design-guidelines` skill's Connections pass drafts the missing table from the datasheets' reference circuits and the BOM's Role and Notes, for the user to confirm.

Everything Stage 0 does not need goes in `docs/`, which no stage reads: decision logs, notes, reports, and BLPL's own lifecycle audit, `docs/lifecycle.md`. A Markdown file beside the design is input whatever it is called — the LLM variant reads its prose as design intent — and doctor reports one deterministic Stage 0 takes nothing from as `DOC-017`, which offers both answers: `docs/` for a log or notes, here for prose written as design input to `--stage0 llm`. A `lifecycle.md` still at the root from before the audit moved to `docs/` is used where it is until someone moves it, and is never read as a design document: its `MPN | Refs` table read as a BOM.

## Stage 5 — HDM emission

**Inputs**: `bom.json`, `nets.json`, `design_artifact`, `project.yaml` (hand-authored).
**Output**: `.pipeline/hdm.yaml` — the Hardware Description Manifest.

Combines the stage outputs with hand-authored board geometry (`project.yaml` carries dimensions, stackup, net_classes, boundaries, keepouts, copper_zones). If `project.yaml` is missing, Stage 5 writes a `.template` next to the expected path and halts with an actionable error.

`project.yaml` is **validated on load** against `core/schemas/project_config.v1.json`,
and a file that does not satisfy it raises rather than being partly used. That
matters more than it sounds: the previous code fell back to `[100, 80]` mm
wherever dimensions were unreadable, so a typo in the board size produced a
complete, plausible board of the wrong size. The web UI's Board tab writes the
same file through the same validator.

### Board shape, cutouts and keepouts

`boundaries` in `project.yaml` describes the board's edge, holes through it and
rule areas on it, all in one shape vocabulary (`core/blpl/core/board_geometry.py`):
board millimetres, origin at the top-left, y pointing down.

```yaml
project:
  dimensions: [60, 40]          # must equal the outline's bounding box
boundaries:
  board_outline:
    shape: polygon              # rect | circle | polygon | trapezoid
    points: [[0, 0], [60, 0], [60, 25], [30, 40], [0, 25]]
    # corner_radius: 1          # optional; rect and polygon. Rounding a pointed
    #                           # corner pulls the edge in: this pentagon would
    #                           # become 39.882 mm tall, and dimensions must say so.
  # shape: rect,      size: [60, 40], corner_radius: 3
  # shape: circle,    diameter: 40
  # shape: trapezoid, bottom: 60, top: 40, height: 30   # top_offset optional
  cutouts:                      # holes and slots, wholly inside the outline
    - shape: circle
      center: [8, 8]
      diameter: 3.2
  keepouts:                     # rule areas; default every copper layer, everything forbidden
    - anchor: U3                # in U3's footprint frame; follows it through placement
      shape: rect
      center: [0, -9]
      size: [18, 7]
      layers: [F.Cu, B.Cu]
      forbid: [tracks, vias, pads, copperpour, footprints]
placement:
  hints:
    U3: {edge: top}             # sit against this edge (rot says which way it faces)
```

A notch in the edge is part of the outline, so draw it in the polygon. A cutout
that crosses the edge is refused. The placer keeps parts inside the outline and
out of cutouts, and out of keepouts that forbid footprints or pads. An anchored
shape is fixed once its part is placed. Stage 5 writes the resolved geometry to
`hdm.board_geometry`, and the emitter draws it as `gr_line`/`gr_arc`/`gr_circle`
on Edge.Cuts plus `zone` rule areas.

The old `type: rect` with `start`/`end`, which `blpl init` still writes, was
never read. `dimensions` still decides the board for it, and a stale one is
reported rather than obeyed.

An anchored keepout is emitted inside its part's footprint, like the antenna
keepout a stock RF module footprint ships with, because KiCad exempts only a
rule area's own footprint from it. KiCad still checks that footprint's *pads*
against it, so an anchored keepout that forbids pads must not cover them.
On a `side: bottom` part, anchored shapes are mirrored with the footprint, and
an anchored keepout's `F.*`/`B.*` layers swap with it, as the footprint's own
zones do.

The board's copper layers are the ones `project.stackup.layers` gives: F.Cu,
In1.Cu … In(n-2).Cu, B.Cu, or 2 layers when the stackup is silent. A keepout
on copper the stackup does not have — `In1.Cu` on a 2-layer board, `B.Cu` on a
1-layer one — is refused, because KiCad loads a rule area on a missing layer
and it protects nothing. `*.Cu` means every copper layer the board has and
`F&B.Cu` the two outer ones. Non-copper layers are allowed under the names a
`.kicad_pcb` file uses (`F.SilkS`, `F.Mask`, `Dwgs.User`), not the display
names (`F.Silkscreen`, `User.Drawings`), which make KiCad refuse the board.
Any other name is refused. The release package's
gerbers carry every copper layer the emitted board has.

A stock module's own keepout reaches KiCad's DRC, but the placer does not
model it. To keep parts clear of it while placing, declare it as an anchored
keepout too.

### Controlled impedance

Which nets need a controlled impedance, and at what, is declared in the board's
`project.yaml` (`core/blpl/core/impedance.py`). A net class names the target
its widths are for; `controlled_impedance` tags nets by name. 50 Ω
single-ended is the default:

```yaml
net_classes:
  RF_50Ohm:
    trace_width: 0.35          # from the fab's impedance calculator, this stackup
    clearance: 0.2
    impedance: 50              # true = 50; or {ohms, mode, tolerance_pct}
  USB2_Diff_90Ohm:
    trace_width: 0.18
    diff_pair_gap: 0.15
    clearance: 0.15            # no more than the gap (ZC-012)
    impedance: {ohms: 90, mode: differential}
controlled_impedance:
  - nets: "_RF_(IN|OUT)$|^ANT_"
  - nets: "_USB\\d*_D[PMN]$"
    ohms: 90
    mode: differential
```

Stage 5 moves each tagged net to the class it names, or to the one declared
class with the same ohms and mode. A tag that states a tolerance needs a class
at least that tight; a net always records its class's spec, which is what the
fab sheet prints. A differential tag brings in the net's pair partner.
Each controlled net then carries `impedance` in the HDM, and so does every net
Stage 4's name rules put on an impedance class. When no class has the target,
one is made (`Z50_SE`, `Z90_DIFF`, `Z50_SE_T5` for ±5%; never a declared class's name) with the Default class's geometry, so the
board still builds. Stage 8 reports that as **ZC-001**, because a Default-width
trace is not that impedance.

The rest follows from that:

- `.kicad_pro` carries each class's own `diff_pair_gap` and `diff_pair_width`,
  where it used to write the clearance as the gap.
- Synthesized test points leave controlled nets alone unless
  `test_points.include_controlled_impedance` is set, because a pad on a
  controlled line is a stub.
- Stage 8 reports four findings:
  - **ZC-001**: a controlled class has no stackup width.
  - **ZC-002**: a differential class has no gap.
  - **ZC-003**: a differential net has no pair partner.
  - **ZC-004**: a class is named for an impedance, like `RF_50Ohm`, but
    declares none.
  - **ZC-005**: the two halves of a pair are on different classes. A half that
    reaches a differential class on its own brings its partner with it, so this
    only fires when the halves are put on two different classes.
  - **ZC-006**: a coplanar class has no `coplanar_gap`, the gap to the ground
    pour that sets its impedance alongside the width. KiCad keeps the pour the
    class clearance from the trace, so `.kicad_pro` raises the clearance to a
    larger gap, and never lowers it to a smaller one.
  - **ZC-010**: a coplanar gap smaller than the class's own clearance (the
    emitter's 0.2 mm when the class declares none). The
    pour cannot come that close without breaking the project's clearance.
  - **ZC-007**: on a board with more than two copper layers, a class does not
    say which layer its width is for (`impedance.layers`).
  - **ZC-008**: a `controlled_impedance` tag matches no net, so its
    requirement would silently vanish.
  - **ZC-009**: a single-ended or differential impedance on a one-layer board,
    which has no layer for the plane it needs. Coplanar is allowed.
  - **ZC-011**: a net carries its own `impedance` but its class declares none,
    or one that does not parse. The class is what the board is routed and
    checked by, so the sheet marks the row NOT SET rather than guessing.

  Every one except ZC-004 is an error.
- The release build (the app, or `python -m blpl.core.release`) writes
  `fab/impedance.md` for the board house, naming every controlled net, the
  layers each width is for, and the plane it was calculated against. A net on
  a class that declares an impedance is controlled whether or not it carries
  its own `impedance` mapping. A package is not quotable while any ZC error
  stands. It is also not quotable while the routed `.kicad_pcb` has any of
  these:
  - a controlled net with no routed copper at all: unrouted, renamed since,
    or named by an `hdm.yaml` from another board. Every other check measures
    what is there, so a net with nothing there would otherwise pass them all;
  - a controlled trace on a layer its class's width is not for;
  - a controlled trace at a width other than the class's;
  - a coplanar trace without *filled* ground copper on both sides at its
    declared gap. The gap is measured: the span across it must be clear of
    ground and ground must begin just past it, so a pour pulled back 0.04 mm
    or reaching into the gap is a different line and is reported;
  - a differential pair whose halves are not routed together: on different
    layers, or not side by side at `diff_pair_gap`;
  - a controlled trace with no filled ground or power plane under it on its
    reference layer. By default that is the layer next to an outer trace, or
    both neighbours of an inner one, by the board's own layer table;
    `impedance.reference` names it explicitly. Another signal's pour is not a
    plane, and nor is the trace's own net. The plane must reach three trace
    widths past each edge; a strip under the trace is not a plane;
  - a board whose copper layer count differs from the HDM's stackup, or a
    board with no HDM beside it.

  Coupling and ground are judged by walking each controlled net's routed path
  every 0.25 mm, along segments and arcs alike, so a curve or a partial
  overlap is measured the same as a straight run. Only the first and last 2 mm
  of the routed path, measured along the copper from where it meets a pad of
  its own net, go unmeasured as breakout — and never more than half the
  path's reach, so a short pad-to-pad run is measured in its middle. A dead end anywhere else is a stub,
  and a gap anywhere in between is reported.

  A class width is only the router's default and constrains no layer, so the
  release reads the board itself. Neither emitter pours ground, so that zone is
  drawn by hand.

The `controlled-impedance` skill covers choosing targets, routing, termination
and ordering.

`hdm.yaml` is the single source of truth for Stage 6. A human can read and edit it directly.

Three things Stage 5 adds that no BOM row asked for:

- **Placement.** Every component is given a position, rotation and side. This is
  `blpl/core/placement.py`, and it is the stage's most consequential step —
  Stage 6 writes exactly what it decides. It reads each footprint's real
  courtyard from the library rather than assuming a size, clusters by net
  adjacency with the global rails excluded (a net on nearly every part says
  nothing about who should sit together), places large parts before small ones,
  and pulls connectors to the board edge.

  A part it cannot fit is **left unplaced and named**, not squeezed in. That
  refusal is the point: the grid it replaced always succeeded, so a board whose
  parts did not fit produced coordinates outside the outline and only failed
  much later, at routing. The outcome is recorded under
  `synthesis.placement` in `hdm.yaml` — how many placed, which did not and why,
  the board size used, and the total connection length — so a later stage can
  tell "placed" from "placed badly".

  Where the automatic result is wrong, `project.yaml` takes hints:

  ```yaml
  placement:
    hints:
      C12: {near: U1}                  # decouples U1, whatever the netlist implies
      J3:  {x: 4.0, y: 22.5, rot: 90}  # x and y are required together
      U7:  {side: bottom}
  ```

  Those six keys — `x`, `y`, `rot`, `side`, `near`, `edge` — are the whole vocabulary,
  and the schema rejects anything else rather than ignoring it. A hint is a
  constraint: `x`/`y` are honoured before anything else is placed, and `near`
  outranks both the netlist and the naming convention.

  `side: bottom` with `rot: r` means the part as it would sit on top at `r`,
  then turned over left to right about its origin — what pcbnew does when you
  flip a placed part. KiCad shows that footprint with orientation `180 - r`.
  The emitter writes it the way KiCad would: pads and graphics mirrored, every
  `F.*` layer swapped for its `B.*` twin, texts mirrored. Placement reserves
  the mirrored courtyard, and a shape in `boundaries` anchored to the part is
  mirrored with it, so an antenna keepout stays over the antenna end.


- **No-connect pins.** Every pin a pinout table declares open lands in that component's `no_connect_pins`, and the schematic emitter puts a KiCad no-connect flag on it. Without this, ERC and the review could not tell a pin the designer left open from one the design forgot.
- **Test points**, under a policy in `project.yaml`:

  ```yaml
  test_points:
    policy: power        # none | power | all   (default: power)
    symbol: Connector:TestPoint
    footprint: TestPoint:TestPoint_Pad_D1.0mm
  ```

  `power` puts one on every power and ground net; `all` on every net with a pad. They are synthesised components (`TP1…`, marked `synthesized: test_point`), never counted as BOM rows, and the choice is recorded under `synthesis:` so Stage 8 can say what the coverage figure means.

## Stage 6 — KiCad compilation

**Input**: `hdm.yaml`.
**Output**: `.pipeline/{project}_{timestamp}.kicad_sch`, `.kicad_pcb`, `.kicad_pro`; the schematic's pages in `{project}_{timestamp}-sheets/` when it takes more than one; `schematic[.<board>].pdf`.

Two implementations, same output shape:

- **`blpl stage6`** — hand-rolled S-expression emitter. Pure Python stdlib; runs without KiCad installed. Good for CI and headless flows.
- **`blpl stage6-plugin`** — invokes KiCad's bundled Python interpreter to call the native `pcbnew` API. Produces `.kicad_pcb` via KiCad's own writer (reliable v10 format, real `PCB_SHAPE` Edge.Cuts, native net objects). Schematic side still uses the emitter (v10 has no eeschema Python API). pcbnew writes no stackup, so core finishes the saved board with stage6's own stackup, via protection (`fabrication.via_protection`) and layer table (a mask or silk colour of `none` removes that layer): both Stage 6s describe the same physical board. A board whose copper layers are not `project.stackup.layers` is refused.

### How the schematic is drawn

Not as a grid of parts. Each part with more than two pins is the anchor of a framed block; every one- and two-pin part joins the block of the part it serves — the one its Connections row names ("at U3 pin 8"), else the one it shares its rarest net with, else the nearest on the board. Small parts are turned the conventional way round (supply up, ground down, a series part on its side) and end in a power symbol named for the rail where it reads upright, otherwise in a global label. An IC's pins end in labels, and adjacent pins on one net are tied with a single terminal. Every net name is global, the name the board uses, so schematic and board agree (local labels were 87 of one board's parity errors). Blocks are packed onto the smallest landscape sheet that holds them, when that is an A4; a larger design is written as pages (below). See `core/blpl/emitter/sch_layout.py`.

Passives print their engineering value (`47µF`, `4.7kΩ`), parsed from the BOM description, on the schematic and the board alike; the MPN stays in its own field.

### Pages

A schematic that fits one A4 is one file, written exactly as it always was. Anything larger is split, because the sheet otherwise grows with the design: pathfinder-handheld's `core` (161 parts) was a single drawing 1.48 m by 0.94 m. It is written as KiCad hierarchical sheets:

```
.pipeline/<project>[_<board>]_<stamp>.kicad_sch            the root: an index, and the file to open
.pipeline/<project>[_<board>]_<stamp>-sheets/
    <project>[_<board>]_<stamp>-p02.kicad_sch              one file per page, numbered from 2
    <project>[_<board>]_<stamp>-p03.kicad_sch
.pipeline/schematic[.<board>].pdf                          every page, in order
```

- **The root** is page 1. It holds a box per page with the blocks on it written beside it, and the `PWR_FLAG`s. It holds no part.
- **A page** is an A4 with blocks packed onto it in rows, in the design's own block order: an edit moves what follows it and nothing before it. A block is never split. One too large for an A4 (an MCU with its decoupling) has a page to itself, on the smallest standard sheet that holds it, so not every page is A4.
- **Nets join by name.** Every net already ends in a global label or a power symbol, so a net on two pages is one net and there are no sheet pins. `#PWR` references are numbered across the pages, not per page.
- **Everything that takes "the schematic" takes the root**: ERC, the netlist, Stage 8's analyzers and the BOM check all follow it to the pages, and `kicad-cli sch erc` on it reports every sheet. The pages are in a folder so that nothing looking for the newest `*.kicad_sch` in `.pipeline/` can find one of them and check it as if it were the board.
- **`emitter_report[.<board>].json`** lists the files under `schematic`: `root`, `pages` (paths under `.pipeline/`, in order; empty for one sheet) and `pdf` (`ok`, `skipped`, `reason`).

The PDF is `kicad-cli sch export pdf` on the root: one PDF page per sheet, each at its sheet's paper size, the index first. It is written for a one-sheet schematic too. Where there is no `kicad-cli` it is skipped; where the export fails Stage 6 says so on stderr and in the report and still succeeds. Either way the PDF of an earlier compile is removed first, so one that is there is always this schematic's.

In `kicad/` the pages are published flat beside the root, as `<project>-p02.kicad_sch` and so on, and the root is rewritten (through the s-expression parser) to name them there; `libs/` holds the symbols of every page. Pages a later, shorter run no longer has are removed.

### The tracked copy: `kicad/`

`.pipeline/` is a build directory and gitignored, so nothing in a project's history held its schematic or board. After every Stage 6, and again after a successful Stage 6a route, the latest emit is published to fixed names beside the board's design markdown:

```
<board dir>/kicad/<project>.kicad_pro / .kicad_sch / .kicad_pcb
<board dir>/kicad/<project>-pNN.kicad_sch   the schematic's pages, when it has them
<board dir>/kicad/libs/            the symbols and footprints this board uses, and nothing else
<board dir>/kicad/sym-lib-table    ${KIPRJMOD}-relative, so it opens on anyone's machine
<board dir>/kicad/fp-lib-table
<board dir>/kicad/reports/         what the run said: review.md, review_report.json,
                                   validation_report.json, autoroute_report.json,
                                   manual_library_work.md, whichever the run wrote
```

Each run overwrites the last, so git holds one copy per board and its history is the board's history. The folder opens in a stock KiCad with no BLPL libraries installed: ERC and DRC on it match the run in `.pipeline/`, where without its own libraries 91 of verdacor-ear-tag's 145 ERC violations were "symbol not in library". Edits made in KiCad to the copy in `.pipeline/` are not carried over; the next run replaces the published copy.

The reports are copied after Stage 6, Stage 6a, Stage 7 and Stage 8, each under one fixed name, so a project run in one place and read in another carries its findings with its board. A report the run no longer has, or one written before the board last changed, is removed from `kicad/reports/`: a review left over from an earlier board would read as a review of this one. So a new compile clears them, a route leaves only the router's report until Stage 7 and Stage 8 have run on the routed board, and a route that was skipped or failed still publishes the report saying so.

## Stage 6a — Autoroute

```bash
blpl autoroute --project-dir <proj> [--board <b>] [--passes 10]
```

Bulk-routes the latest compiled board with [Freerouting](https://github.com/freerouting/freerouting): Specctra DSN out through KiCad's `pcbnew` Python, the jar, SES back in. `blpl run` runs it as `stage6a`, after Stage 6, unless told `--no-autoroute`, so Stage 7's DRC and Stage 8's review see a routed board. It needs `kicad-cli`, a Python that imports `pcbnew`, `java`, and `FREEROUTING_JAR`; the backend image ships all four.

It **always** writes `.pipeline/autoroute_report[.board].json` — `attempted`, `ok`, `reason`, the snapshot taken before routing, how many nets Freerouting left open. A missing router is a reason in that file, not a failed run: Stage 8 reads it to decide whether an unrouted net is a finding about your board or about the tooling. The result is reviewed, never trusted — an autorouter optimises for completing connections, and DRC afterwards decides whether it stays.

## Stage 7 — Validation

**Inputs**: generated `.kicad_*` files + `bom.json`/`coverage_report.json`.
**Output**: `.pipeline/validation_report.json`.

Runs:
- **KLC** (KiCad Library Conventions) on any symbols Stage 3 auto-generated, via `kicad-library-utils/check_symbol.py`. A failure here fails validation.
- **KLC on the project's own symbols** in `libraries/symbols/`, reported as `klc_project_symbols` and marked `advisory`: it never decides the verdict. KiCad's convention is the bar for KiCad's own library, and a vendor's symbol drawn its own way is still the right symbol. Each file is `pass`, `violations` (with the rules named and the checker's explanation kept) or `unreadable`. The last is a library saved by an older KiCad, which the checker stops at and exits 0 for; open and save it in KiCad to bring it up to date.
- **ERC** via `kicad-cli sch erc`.
- **DRC** via `kicad-cli pcb drc`.
- **Coverage** — re-reports Stage 2's hit/miss percentages for completeness.

## Stage 8 — Design review

**Inputs**: the emitted `.kicad_sch` / `.kicad_pcb`, plus `bom.json`, `hdm.yaml` and `design_artifact.deterministic.json` for the cross-checks.
**Outputs**: `.pipeline/review_report.json`, `.pipeline/review.md`, and the raw analyzer JSON under `.pipeline/review/`.

Stage 7 asks *"is this a legal KiCad project?"*. Stage 8 asks *"is this a good board, and did the pipeline emit what the BOM said?"*

It shells out to the kicad-happy analyzers — `analyze_schematic.py`, `analyze_pcb.py`, `cross_analysis.py`, `analyze_emc.py` — and then does the part that is BLPL-specific: **classifying each finding by provenance**.

| Provenance | Meaning | Who fixes it |
|---|---|---|
| `emitter` | The pipeline lost or mangled data it was given | BLPL — fix the emitter, not the board |
| `design` | A real electrical problem in the design you authored | You — fix the markdown |
| `expected` | Something did not run *this time*, and the report says why | You, by enabling it — the reason names what is missing |

That classification is the whole point. kicad-happy assumes a human drew the board, so an unclassified review of a *generated* one is ~90% noise, and the generator's own limitations swamp the real findings. `_EMITTER_RULES` in `stage8_review.py` is where the emitter knowledge lives.

`expected` is deliberately not a static list. Each excuse is conditional on evidence from this run, and the reason is printed next to the count:

| Rule | Excused when | Becomes a design issue when |
|---|---|---|
| `RT-001` unrouted net | the autoroute report says routing was not attempted (no jar, no java) | Freerouting ran — an open net is then a fact about the board |
| `LC-007` lifecycle audit not run | no distributor credentials are configured (the reason names the variables) | credentials exist, or `--lifecycle` is passed; the audit runs and the finding does not appear |
| `TE-001` test-point coverage | never — it is a design issue whose recommendation names `test_points.policy` | always |
| `RS-001` undriven rail | the rail carries a PWR_FLAG and the kicad-happy checkout predates the fix that lets its rail audit see one | the net is a rail by its name alone: no power input pin on it and not classed `Power_Bulk`, so the emitter had nothing to flag (`VBAT_SENSE`, a divider tap). Otherwise it is an emitter defect |
| `PS-002` plane split | the net it names has no copper zone on the board, as read from the board file: a net routed as tracks has no plane to split, and whether it is all joined is KiCad's open-connection count's to say | the net has a zone, or the board could not be read |

Cross-checks invisible to the analyzers, because they compare against artifacts the analyzers never see:

- **Stage 1 component loss.** Stage 0 is deterministic, so if it parsed 46 components the design has 46. Stage 1 resolves those through an LLM, and an LLM returning a short list produces a quietly smaller board rather than an error. The counts are compared and the difference reported.
- **Symbol and footprint leakage, by name.** Every placeable BOM row must appear in the emitted schematic and PCB under its own reference. `not_placed` rows (a coin cell in a retainer) are not expected; synthesised test points are not counted against the BOM; a footprint under a reference nobody assigned (`REF**`) is reported as unaccounted.
- **Placeholder parts.** Stage 5 substitutes generic stand-ins for parts with no real symbol or footprint, so the board opens, renders and routes — while being wrong. These block fabrication at any severity.

`ok` is false when there are emitter defects or placeholders. Design issues never gate: they are yours to triage.

```bash
blpl stage8 --project-dir <proj> [--board <b>] [--no-emc] [--no-spice] [--lifecycle | --no-lifecycle]
```

### Simulation, inside Stage 8

Stage 8 also runs kicad-happy's SPICE testbenches over the subcircuits the schematic analyzer detected — RC/LC filters, dividers, opamp stages, crystal load networks. Detection only proves the topology exists; simulation asks whether it lands on the right numbers.

The result has **four** states, not two, because three of them are silent if you only count failures:

| State | Meaning |
|---|---|
| skipped | No simulator installed. Carries the install hint. |
| nothing to simulate | It ran and built no testbench — e.g. a crystal drawn without load caps. |
| nothing measured | Testbenches ran and returned no numbers. The normal LTspice outcome. |
| measured | Real pass/warn/fail counts, and whether PCB parasitics were included. |

Only the last is verification. See [`cli.md`](cli.md#spice) for `blpl spice`, which re-runs simulation alone with a type filter or a Monte Carlo sweep.

### The board in 3D, inside Stage 8

Stage 8 also writes `.pipeline/board_3d[.<board>].step`: the populated board
as one STEP assembly, by `kicad-cli pcb export step`, with every part where
the layout put it. Mechanical CAD opens it as it is, so an enclosure can be
designed around real part bodies instead of boxes replaced by hand.

The file is only as complete as the 3D models the footprints name, and
kicad-cli leaves a part out without failing. `models_report[.<board>].json`
says, part by part, which of four states it is in: `ok`, `missing_file` (a
model is named and the file is not there), `no_model` (the footprint names
none), or `none_needed` (a fiducial, test pad, mounting hole or unpopulated
part: nothing to show). The review carries the counts and the parts without a
body, and `review.md` lists them. This does not gate the review.

KiCad's own models are looked for in `KICAD10_3DMODEL_DIR` (or 9, or 8), else
`/usr/share/kicad/3dmodels`. A project's own go in `libraries/3dmodels/`
through the app's upload dialog.

To give a part a model, where its footprint names none or one that is not
there, name it in project.yaml. Stage 5 carries it onto the part and Stage 6
writes it on the board's footprint in place of the library's:

```yaml
models:
  by_part:                 # every part with this manufacturer part number
    "206":
      file: libraries/3dmodels/Keystone.3dshapes/206.step
      rotate: [0, 0, 90]   # degrees about x, y, z
  by_ref:                  # one part; wins over by_part
    U1:
      file: libraries/3dmodels/Fanstel.3dshapes/BM20BC.step
      offset: [0, 0, 0.1]  # mm; z is up from the board
```

A key that matches no part, or a file that is not in the project, stops
Stage 5: a model silently not applied is a part silently missing.

### The enclosure handoff, inside Stage 8

Beside the STEP, Stage 8 writes `mech[.<board>].json` and
`enclosure_handoff[.<board>].zip` (the STEP as `board.step`, `mech.json`, and
a `READ-ME.txt`). `mech.json` is what an enclosure has to respect, taken from
the hardware description: the outline and thickness, mounting holes with
their hole size, connectors, switches, battery contacts, antennas, LEDs and
test points, every keep-out with what it forbids and which part it is
around, and every placed part with its position, side, rotation and whether
it has a body in the STEP.

Both files are measured from the design's own origin (project.yaml's 0, 0),
with z = 0 at the bottom face of the board. In `mech.json` y runs down the
board, as in the design; in the STEP y runs up, so a point at (x, y) is at
(x, -y) there. Part heights are not in `mech.json`: they are in the STEP for
parts that have a model, and nowhere for parts that do not.

## Orchestrator

```bash
blpl run --project-dir <proj> --from stage0 --to stage8 [--continue-on-error] [--no-autoroute]
```

`--from` / `--to` can be any `stageN`, or `stage6a` (default `stage0` → `stage8`). With `--continue-on-error`, non-zero exits from a stage don't abort the run — useful when Stage 3 pending prompts or Stage 2 misses shouldn't block Stage 6 emission. Stage 6a, the autoroute, is a stage of its own: `--to stage6` emits without routing, `--from stage6a` routes the board already emitted, and `--no-autoroute` skips it while still announcing it. It is 6a rather than a renumber so that Stage 7 and Stage 8 mean the same work in every run log and report written before it. On a multi-board project `--board all` runs every board in turn and then the cross-board check.

### Which run wrote which file

Every command that writes under `.pipeline/` leaves a manifest at
`.pipeline/runs/<run-id>.json`: the command, the board, start and end, and one
entry per stage with the files that stage created or changed (path, size,
time, and the time in nanoseconds as `mtime_ns`). It is made by listing the folder before and after each stage, so a
stage does not have to report anything. The run id is the app's run number
when the app started the run (it sets `BLPL_RUN_ID`), and `cli-<time>-<pid>`
from a shell. The newest 200 manifests are kept. A review panel run is started
by its own command (`python -m blpl.agent.dispatch review-panel`) and leaves a
manifest the same way, with one step, `review-panel`, whose files are the
review (`review_panel.json`) and the reviewers' answers to the design rules
(`rules_panel.json`), each with its dated copy.

A manifest names files; it does not keep them. Reports have fixed names and
the next run overwrites them, so an old manifest's `validation_report.json`
is no longer that run's file. Compare the entry's `modified` time with the
file's to tell. The KiCad files are timestamped and are kept.

What each file holds is described in one table,
`core/blpl/core/artifact_catalog.py`, which the app reads to label its list of
outputs.

### Files kept in blob storage are fetched first

A project whose large files are in a bucket (see
[blob-storage.md](blob-storage.md)) is cloned without them. Before its first
stage, every command that works on a project looks for a `blobs.json` in the
project (its top folder and up to three folders down, not in dot folders or
`retrieved/`) and in the shared library (`BLPL_MODULES_ROOT`), and fetches
each file that is listed and not on disk. Once per command, not per stage.

- A file that is there is left alone and not hashed. Whether it still matches
  its entry is `blpl blobs status`'s question.
- No store configured: the run says once which listed files are absent and
  goes on. A project with no `blobs.json`, or with every file present, is
  told nothing.
- A file that cannot be fetched (the store does not answer, the object is
  gone, the bytes do not match their hash) is named in the run log with the
  reason, stays absent, and stops nothing. Stage 8 still exports the STEP;
  a part whose model did not come is listed among the parts without a body
  as `missing_file`, with `in blobs.json but not fetched: <reason>` beside
  it in `review.json` and `review.md`.
- What was fetched, what failed and what was not asked for is in the run's
  manifest, under `blobs`.

Links are never followed: a `blobs.json` that is a link, or a folder on the
way to a file that is one, is refused and reported.

## Multi-board projects

A project is almost never one board. A `project.md` at the project root declares the boards, and each board's design markdown moves into a subdirectory named after it:

```
example-handheld/
    project.md            # boards, cables, mates, configurations, rules
    core/                 # one directory per board: its *.md and its project.yaml
    sb-ant/
    sb-lora/
    .pipeline/            # ONE pipeline directory; the board is a filename qualifier
```

```markdown
## Boards

- core — the carrier, always present
- sb-lora (optional) — the LoRa radio

## Cables

- usb-c: A2<->B11, A3<->B10, A8<->B8, A10<->B3, A11<->B2, B2<->A11, B3<->A10, B8<->A8, B10<->A3, B11<->A2 — full-featured C-C, non e-marked

## Mates

- core.J_MGMT_LORA <-> sb-lora.J_MGMT (via usb-c)
- core.J_SBIO_LORA <-> sb-lora.J_SBIO (via usb-c)

## Configurations

- minimal: core
- full: core, sb-lora

## Rules

- rf across boards: warn
```

What each section means:

- **Boards** — a name (which becomes a directory), `(optional)` if the board can be absent, a note after a spaced dash.
- **Cables** — a named pin permutation for connectors joined by a cable rather than plugged straight together. `A2<->B11` means the a-side's A2 faces the b-side's B11; every pin not listed faces its own label. A USB-C cable used as a generic link crosses its SuperSpeed and SBU pairs, and without this every crossed pair would be reported as a mismatch.
- **Mates** — which connectors physically meet, `(via NAME)` for a cable, `(reversed)` for a plug-and-socket pair that mates back to front, `(when BOARD)` for a mate that exists only when an optional board is fitted (defaults to the optional side).
- **Configurations** — the combinations meant to be buildable. Each is checked on its own; a pin that dangles in `minimal` and connects in `full` is working as designed.
- **Rules** — `rf across boards: forbid | warn | allow`.

Every stage takes `--board <name>` and qualifies its artifacts with it (`bom.core.json`, `hdm.sb-lora.yaml`, `review.core.md`, `example-handheld_core_<stamp>.kicad_pcb`). Each board reads only its own directory's markdown and its own `project.yaml` (`blpl init --board core` writes `core/project.yaml`; the project root's `project.yaml` is the fallback). Nets are namespaced by board: `core.U1` and `sb-lora.U1` are different parts, and nothing joins across boards by name — a net between boards exists because two connectors are plugged together, which is what `## Mates` writes down.

**Converting a single-board project** is ordered: write `project.md` first, then each board's `<board>/<board>.md` and `<board>/project.yaml`, and only then remove the moved tables from the root. Board folders without a `project.md` naming them are invisible to every stage; `blpl doctor` reports them as `DOC-016`. The agent follows the same sequence (`blpl/skills/hardware-design/SKILL.md`).

```bash
blpl crossboard --project-dir <proj>
```

runs after every board has a Stage 0 artifact and lines the mating connectors up pin by pin through their cable: `signal_mismatch` (facing pins carry different signals — the one that puts smoke in the room), `pin_count_mismatch`, `unmated_signal`, `rf_crosses_boards`, `missing_connector`, `missing_cable`, `board_not_built`. It writes `.pipeline/crossboard.json`, the one project-level artifact.

## Before you start: `blpl doctor`

Stage 0 discards tables it cannot classify **without saying so**, so a typo in a column header costs you a subsystem and the pipeline still runs to completion. `blpl doctor` reads your markdown and reports what Stage 0 would drop or misread, before anything runs. It mutates nothing.

```bash
blpl doctor --project-dir <proj> [--json]
```

Eighteen checks (`DOC-000` … `DOC-017`), tabulated in [`cli.md`](cli.md#doctor). It is the intended first step of every session, and the **Preflight** tab in the web UI is the same report.
