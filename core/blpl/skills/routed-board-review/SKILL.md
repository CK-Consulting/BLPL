---
name: routed-board-review
description: Use after Stage 6a routes a board and before anyone calls it done — to sign a board off, to ask "is this ready to order?", or when a run reports open connections, DRC findings, silkscreen warnings or impedance findings. Covers the ground plane under fast signals, stitching vias, the antenna keep-out, test points and connector grouping. Reviews the routed board stage by stage against BLPL's own reports and gives a pass/fail sign-off with the next action for each failure. Works on boards routed by Freerouting, by KiCad Routing Tools, or by hand.
---

# Routed Board Review

Adapted from the `review-routed-board` skill in KiCad Routing Tools
(https://github.com/drandyhaas/KiCadRoutingTools, MIT, drandyhaas and
contributors), rewritten around BLPL's pipeline and reports. Steps 4 and 5
also carry layout rules from Predictable Designs' "21 hardware design rules
you should never break" (John Teel, predictabledesigns.com). See
ACKNOWLEDGMENTS.md.

A routed board looks finished long before it is. The point of this review is
that every number it reports has been read from a report this run wrote, and
that every failure leaves with an action attached. It complements
`erc-drc-resolution`, which fixes findings; this skill decides which findings
there are and whether the board passes.

## Rule zero: say what each number counts, from this run

Read the reports this run wrote, and check they are this run's: the
`autoroute_report` names the `.kicad_pcb` it routed, and Stage 8 flags a
report that names another compile. A count of zero is a claim that the thing
counted exists and is clean — confirm the thing exists (tracks on the board,
a report on disk) before believing the zero. When two counts disagree (the
router's "all routed" against KiCad's unconnected items), KiCad's is the one
the fab will see, and the disagreement is a finding.

## Step 1: Connectivity

- `.pipeline/autoroute_report[.board].json`: `router`, `unrouted` (measured
  from the board by pcbnew, not the router's own claim), `segments`.
- Stage 7 DRC `unconnected_items`, after zone refill. Group them by net.
- `.pipeline/open_connections.json` (triage): which open connections are
  plane pads, which are signals, which sit in keepouts.

Pass: 0 unconnected in KiCad's DRC. A plane net's pads count: an unfilled or
cut-off pour connects nothing.

## Step 2: DRC, by severity and by kind

Group Stage 7's DRC findings by type, errors first. For each kind say whether
it is the board (placement, routing) or the rules (a class clearance its own
parts' pads cannot meet is a rule problem — the fix is the class, not the
copper). Common kinds and where their fix lives:

| Kind | Usually | Fix lives in |
|---|---|---|
| `clearance`, `shorting_items` | tracks or vias too close; pads of a part closer than its class allows | the route, or the net class in project.yaml |
| `courtyards_overlap`, `pth_inside_courtyard` | placement | project.yaml placement hints |
| `items_not_allowed` | a part inside a keepout | hints, or the keepout's anchor |
| `copper_edge_clearance`, `hole_clearance` | copper near the outline or an NPTH | route or placement |
| `silk_over_copper`, `silk_overlap`, `silk_edge_clearance`, `text_height` | reference designators and fab text | see Step 6 |
| `lib_footprint_mismatch` | the board's footprint differs from the library's | the library, or re-emit |

Pass: 0 errors. Warnings are reviewed one kind at a time and each is either
fixed or explained to the user, never left uncounted.

## Step 3: Impedance-controlled nets

From Stage 8: every net on an impedance class routed at that class's width on
the declared layers, with a solid reference plane under it (impedance
review findings, `ZC-*`). Then check the width itself against the stackup
(`controlled-impedance`, "Check the width against the stackup"): a class
whose width was copied from another board is the commonest silent failure.

## Step 4: The ground plane, and return paths on fast and RF nets

Return current flows directly under its signal. A break in the plane there
sends it round the gap: more inductance, a loop that radiates, and noise
coupled into whatever shares the detour. When a board fails radiated
emissions the cause is often one slot under one clock or switching signal.

- **Look at the ground layer alone.** Open the board with every layer hidden
  except the ground plane and look for slots, cut-outs round mounting holes,
  and rows of vias whose clearance holes have merged into one long gap.
  Stage 8's EMC findings name the ones it can see: GP-001 (a signal crossing
  a plane void), GP-003 (a fragmented plane), GP-004 (low fill), GP-005
  (more than one ground domain). No ground zone at all is GP-002.
- **Every fast signal over unbroken copper, end to end**: clocks, switching
  nodes, buses, RF. Not only the impedance-controlled nets of Step 3.
- **A layer change needs a ground via beside it.** For each RF or high-speed
  net, a signal via should have a ground via within a few millimetres to
  carry the return current between reference planes. Both planes look solid
  in the layout tool and the return path is still missing. Report nets that
  change layer with no nearby ground via.
- **Ground is one plane.** Separate analog and digital grounds, or a star
  of ground traces back to one point, break the plane for every signal that
  crosses between them. A star belongs in audio and power circuits, and in
  the small local connections round a switching regulator; it does not
  replace the plane under fast signals. GP-005 is the finding to explain.
- **Two layers**: every track on the bottom is a slot in the plane, and on a
  1.6 mm board the plane is much further from the signals than on four
  layers. Unless nearly all the routing stayed on top, say that four layers
  with a dedicated ground plane is the better board.

The one intended gap is a keep-out a datasheet asks for, such as under an
antenna.

## Step 5: Antenna keep-out, stitching, test points, connectors

- **Antenna keep-out.** The datasheet's keep-out for each antenna and each
  module with one is in project.yaml (`boundaries.keepouts`, anchored to the
  part) on **all** copper layers, and the board has no track, via, pour or
  part inside it: KO-001 from Stage 8 and `items_not_allowed` from DRC, both
  at zero, and the keep-out itself present on the board. A module is
  certified only as its datasheet says to mount it. Compare the bare region
  with the module's evaluation board. Mounting screws and standoffs near the
  antenna detune it like copper does (`enclosure-design`).
- **Stitching vias.** Ground vias tie the ground copper on different layers
  together; without them return currents cannot take the short way and the
  gaps between planes radiate. Expect them across the board, along the
  edges, round high-speed routing, and round RF circuits and antenna feed
  lines. VS-001 reports too few. Read the count from the board: a pour on
  two layers with no via between them is two pieces of copper.
- **Test points.** A board without them cannot be tested in production
  without a respin: the fixture's pogo pins need pads to land on. Every
  power rail, every communication bus, and the programming and debug nets
  have one (`test_points` in project.yaml; `policy: power` covers only the
  rails, so buses and programming nets need `include` patterns). TE-001
  gives the coverage; list the nets without one. Parts whose pins are
  underneath (QFN, BGA, modules) have nowhere else to probe.
- **Connectors.** Cable connectors together on one edge, with no regulator
  or clock between them (IO-001, CK-003). Opposite edges are a finding
  unless the design explains them and filters the lines.

## Step 6: Silkscreen

Silkscreen warnings are real for an assembled board: text over pads is
clipped by the fab, text over the edge is cut off. Decide with the user which
markings are mandatory (polarity and pin-1 marks, connector labels a person
must read), keep those, and for the rest shrink, move or hide reference
designators. Fix it in the design, not in an edited copy, so the next emit
keeps it.

## Step 7: Sign-off report

One table, stage by stage, with the number and where it came from:

| Check | Result | Source | Next action |
|---|---|---|---|
| ERC | 0 | Stage 7 erc_report | — |
| Unconnected | 2 | Stage 7 drc_report | route SWCLK, LR_NSS |
| Ground plane | GP-001 ×1 | Stage 8 emc | move the track off the slot under U3 |
| Antenna keep-out | 0, keep-out present | Stage 8 KO-001, DRC | — |
| Test points | 14 of 19 nets | Stage 8 TE-001 | add SWDIO, SWCLK, I2C |
| DRC errors | … | … | … |

Then a verdict — **pass** only when every row is clean or explained — and the
one next step. Say plainly what was not checked (for example: no fab stackup
confirmed, so impedance widths are assumptions).
