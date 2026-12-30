# Routing settings

Everything that changes how Stage 6a routes a board, in one place: what each
setting is, where it is set, its default, and when to reach for it. The
[user guide](user-guide.md#projectyaml-everything-that-is-not-markdown) has the short table; this is the
reference behind it, and the source for the help text of a settings panel.
The other stages' settings are in [pipeline-settings.md](pipeline-settings.md).

The settings are in five places:

| Where | What is there |
|---|---|
| `project.yaml`, `routing:` | The router, the fan-out, the search settings and the retries. |
| `project.yaml`, elsewhere | Net classes, planes, keep-outs and placement. They are design data, but they decide the routing passes and what each may do. |
| Environment | Where the router is installed and how many attempts run at once. |
| Command line | `blpl run` and `blpl autoroute` flags. |
| In the code | Values BLPL holds fixed today, and router options it does not pass on. |

In the app, every `routing:` key has a field under Project settings > Board >
**All settings** > Routing, with the help and hints below beside it. Skipping
the routing for one run is a run option (**Skip routing**).

A hint in this document that names a board is a record of what happened on
that board, not a rule. The router's choices depend on everything already
laid, so a setting that closes one board can open another.

## How a board is routed

With KiCad Routing Tools, the default when it is installed, one route is a
fixed series of steps (`core/blpl/core/krt_route.py`):

1. **Fan-out.** Each chosen part's signal pads get a short escape and a via.
2. **Planes.** Each plane net's pads get a via to its plane layer.
3. **Impedance-controlled classes**, one pass per class, on their declared
   layers only. Via bands are then drawn beside them, so later vias stay out
   of the plane they are measured against.
4. **Other named classes**, one pass per class, in name order. This is every
   class that is not `Default`, not impedance-controlled, and not a power
   class by name.
5. **Power classes whose via differs from Default's**, one pass per class.
6. **The general pass**: `Default` and the remaining power classes together.
7. **Clean-up**: track ends snapped to pads, short dangling stubs removed,
   ground vias stitched, zones filled.

A net routed in an earlier pass is protected in every later one. The order
is therefore a setting in itself: see [Net classes](#net-classes).

When the board has impedance-controlled nets, every attempt is routed twice,
with those nets protected from rip-up and without, and the better is kept.

## `routing:` in `project.yaml`

### `routing.router`

| | |
|---|---|
| Values | `kicad-routing-tools`, `freerouting` |
| Default | `kicad-routing-tools` when it is installed, otherwise `freerouting` |

KiCad Routing Tools routes class by class at the project's own widths,
clearances and vias. Freerouting routes the whole board in one go from a
Specctra export and ignores `search`, `retry` and `fanout`, saying so in the
run log.

**Hint.** Leave it unset. Name `freerouting` only to compare, or when KiCad
Routing Tools is installed but cannot be used.

### `routing.fanout`

A list of `{ref, escape, pads}`. KiCad Routing Tools only.

| | |
|---|---|
| Not set | Every part whose reference starts with `U` and whose pads fill a grid (a BGA, an LGA module) is fanned out. One the fan-out cannot handle is put back and named under `fanout_skipped` in the report. |
| `[]` | No fan-out. |
| A list | Exactly those parts. A failure fails the route. |
| `escape` | `dogbone` (default), `channel`, `underpad`, `auto`, `inpad` |
| `pads` | With `inpad` only: the pads that get a via, by name. Left out: every surface pad not in the outermost row or column of the part. |
| `clearance` | How close, in mm, another net's copper may come to this part's pads and to the vias under it, when that is closer than the Default class's clearance. The rest of the board keeps the class's. |
| `track_width` | The track width, in mm, needed to pass between this part's pads, when that is narrower than the Default class's. The board is routed at it and widened back wherever there is room. |
| `via_dia`, `via_drill` | With `inpad` only, and together: the size of the vias put in this part's pads, in place of the Default class's. |

The escapes use the Default class's track, clearance and via, and stay off
the plane layers. No pad on an impedance-controlled net is fanned out.

**Hints.**

- Name a part when the router leaves its inner pads open. Leave a part with
  its pads round its outline (SOIC, QFN, castellations) alone: fanning it out
  only puts a via on every pin. On one board, fanning out every `U` part took
  it from 6 open connections to 15, with a short.
- The Default via has to fit between the pads. On a 0.9 mm grid of 0.4 mm
  pads a 0.5 mm via clears its neighbours by 0.19 mm, a 0.6 mm one by 0.14.
- `underpad` and `auto` may put a via in a pad. The fab then has to fill and
  cap it (IPC-4761 Type VII), and the order has to say so.
- `inpad` is for a part whose pads are staggered or irregular, such as an LGA
  module with offset rows. The other four are `bga_fanout.py`'s, and it does
  not take such a part for a grid: it escapes nothing and still exits 0.
  `inpad` puts a through via, at the Default class's size, in the centre of
  each enclosed signal pad and draws no track, so the router chooses the way
  out. It reads the part's pads in the footprint's own frame: the same on
  either side of the board, at any rotation, on any outline and layer count.
  Pads with no net, on a plane's net or on an impedance-controlled net get
  none, nor does a pad where the via would come inside the Default clearance
  of a neighbouring pad; those are listed in the report.
- A via alone may not be enough. On one board with 0.4 mm pads 0.3 mm apart,
  vias in the pads took the route from 8 open connections to 4 at 0.2 mm track
  and 0.15 mm clearance, and 0.1 mm track and clearance without the vias left
  5. Both together left none. Escape tracks drawn ahead of the router, from
  the same pads, left 7 to 10.
- A fan-out that escapes nothing does not fail the route. It is in the report
  (`fanout`, with `escaped: 0` and the reason), in the run log, and in the
  review as `FO-001`.
- Vias placed by `inpad` on a board whose `fabrication.via_protection` is not
  `filled_capped` are the review's `FO-002`.

The report's `fanout` list has one row per part: `ref`, `escape`, `escaped`,
`requested`, and where they apply `unescaped_nets`, `pads`, `left` (pads that
got no via, with why) and `reason`.

**A part the class's rules do not fit.** Some parts cannot be reached at the
rules the rest of the board should keep. A module with 0.4 mm pads 0.3 mm
apart lets a track between two pads only at 0.1 mm wide with 0.1 mm either
side. Lowering the Default class to that puts every track on the board at
the fab's limit. Say it for the part alone:

```yaml
net_classes:
  Default: {trace_width: 0.2, clearance: 0.15, via_dia: 0.5, via_drill: 0.3}
routing:
  fanout:
    - {ref: U1, escape: inpad, clearance: 0.1, track_width: 0.1, via_dia: 0.35, via_drill: 0.2}
```

- `clearance` holds against that part's pads and the vias under it, and
  nowhere else. The router has one clearance per class, so while it runs the
  part's pads (and the vias in them) are drawn smaller by the difference, and
  put back before anything else touches the board. The routing stage writes
  the same rule for KiCad: `<board>.kicad_dru`, beside the board, published
  and released with it. KiCad's check then passes 0.1 mm at U1 and fails it
  anywhere else. A rules file BLPL did not write is left alone, and the review
  says so (`FO-004`).
- The part's pads need a corner radius of at least the difference (0.05 mm
  here), as roundrects. Round a square corner a diagonal track can come
  closer than asked: 0.079 mm where 0.1 was set. The review counts the pads
  that are too sharp (`FO-003`).
- `track_width` makes the router lay the Default class, and the necked-down
  taps of the power classes, at that width. Afterwards every narrow segment is
  widened in 0.05 mm steps toward the Default class's width for as long as it
  still clears what is round it; a long segment that is tight in one place is
  split so only that stretch stays narrow. The report's `track_widths` lists
  the length of track that ends at each width.
- `via_dia` and `via_drill` size the vias in this part's pads. A via in a pad
  should be no wider than the pad, and the fab's filled-via limits apply
  (commonly 0.15 mm drill and 0.35 mm diameter at the least).

The report's `part_clearance` has one row per such part: `ref`, `clearance`,
`class_clearance`, `pads` and, when any are too sharp, `sharp_pads`.
`rules_file` names the `.kicad_dru` and whether it was written.

On that board (four layers, 0.15 mm clearance everywhere else) the route left
nothing open at the first search order, with 76% of the narrow-routed track
back at 0.2 mm, 14% at 0.15 and 10% at 0.1. With the whole Default class at
0.15 mm and at 0.2 mm track it left 1 and 2 connections open.

### `routing.search`

Search settings passed to every router call that lays track. They steer the
search only: never a size, a clearance or a layer. A key that is not in this
list is an error, not a skip.

| Key | Values | Router default | What it does |
|---|---|---|---|
| `ordering` | `mps`, `inside_out`, `original`, `bus` | `mps` | The order nets are routed in. `mps` orders by crossing conflicts; `inside_out` from the inside of a grid of pads outwards, which suits a BGA's escape; `original` as the board lists them; `bus` routes detected bus groups first, then the rest by `mps`. |
| `mps_reverse_rounds` | `true`, `false` | `false` | With `mps`, route the most-conflicting groups first instead of last. |
| `direction` | `forward`, `backward` | `forward` | Which end of each net the search starts from. |
| `max_iterations` | integer, 1 or more | 200000 | Search steps per net before giving up. |
| `heuristic_weight` | number above 0 | 2.3 | How hard the search pulls towards the target. Higher is faster and less thorough. |
| `max_ripup` | integer, 0 or more | 3 | The most blocking nets taken up at once to make room for a net that cannot get through. They are routed again afterwards. |
| `ripup_blocker_select` | `count`, `near-target`, `bidir`, `mincut`, `cost` | `count` | How the nets to take up are chosen. `count`: the ones blocking the most cells. `near-target`: the ones closest to the failing pad. `bidir`: favours nets blocking the search from both ends. `mincut`: probes for the set of nets that actually separates the two ends. |

`cost` is accepted by the router but its help text does not describe it.

**Hints.**

- Read the report's open connections first. One pad walled in by a track
  that was laid after it is a rip-up problem: try `max_ripup` higher, or
  another `ripup_blocker_select`. Many nets open across the board is an
  ordering problem: try `ordering`, `mps_reverse_rounds` or `direction`.
- `mps_reverse_rounds: true` has been the better starting point on the dense
  boards routed so far. On pet-collar it left 1 open where the default order
  left 3.
- `max_ripup: 6` closed pet-collar's last connection, a supply pad that a
  signal track had boxed in on two sides. `ripup_blocker_select: cost` closed
  it as well, with 12 more vias.
- `near-target` is described for exactly that case, and did not close it. Try
  the settings rather than reasoning about which should work.
- A lower `heuristic_weight` and a higher `max_iterations` cost time and
  rarely change which nets fail. A net that fails after a few thousand steps
  is blocked, not short of search.
- `direction: backward` moved pet-collar from 1 open to 4. It is worth a
  retry entry, not a default.

Put a setting in `search` only once it is known to help on every attempt.
Until then it belongs in `retry`.

### `routing.retry`

A list of search settings. Each entry is laid over `search` and routes the
board afresh from its unrouted state.

- The plain `search` route is always attempt 1.
- The first attempt with nothing open is kept. Failing that, the one with the
  fewest open, the earliest on a tie.
- An attempt that leaves an impedance-controlled net off its layers ranks
  below every attempt that does not.
- `autoroute_report.json` lists every attempt under `attempts`, with
  `kept_attempt` and, when they ran side by side, `attempt_jobs`.

Attempts run side by side, as many as the process has CPUs and memory for.
A clean attempt stops the later ones. The board kept is the same whether
they run together or one after another.

**Hints.**

- Put the entry most likely to route clean first: everything after a clean
  attempt is stopped.
- Each attempt is a full route. With attempts side by side the run takes
  about as long as its slowest attempt, as long as there are CPUs for all of
  them; past that, a long list makes a failing run slower.
- Each attempt needs about 1 GB. See `BLPL_ROUTE_JOBS` below.
- Keep the entries that did not win. They are the fallback when a change
  elsewhere on the board moves the problem.

## Other `project.yaml` settings that steer the route

### Net classes

`net_classes` sets each class's `trace_width`, `clearance`, `via_dia` and
`via_drill`, which the router is given exactly. The class a net is in also
decides when it is routed:

| The class | Is routed |
|---|---|
| Has `impedance` layers | First, alone, on those layers only. |
| Any other name | In a pass of its own, before the power classes and the general pass. |
| Name contains `power`, `pwr`, `bulk` or `supply`, with a via different from Default's | In a pass of its own, as power nets: wide, narrowed into small pads. |
| Name contains one of those, with Default's via | In the general pass, as power nets. |
| `Default` | In the general pass. |

**Hints.**

- A net that must be laid while the board is still empty goes in a class of
  its own with a neutral name. pet-collar's `Routed_First` holds one net,
  1.5 mm straight between two pads, which the general pass kept leaving open
  because a neighbour had taken the only way out.
- The same move can make things worse. Routing pet-collar's 3.3 V rail ahead
  of everything took the board from 1 open connection to 2.
- A supply that lands on fine-pitch pads needs a class whose track and via
  fit there. A 0.75 mm track or a 0.9 mm via fits nowhere on a 0.4 mm pitch.
- `clearance` applies pad to pad as well as track to track. A class wider
  than the gap between two of a part's own pads cannot reach them.
- `net_class_rules` moves a net into a class by name pattern. First match
  wins.

### `routing.ground_vias`

After routing, a ground via is placed beside each signal via and each
capacitor's ground pad that has none within 1 mm. This asks for more:

```yaml
routing:
  ground_vias:
    edge_mm: 3                         # along the board edge and cutouts
    grid_mm: 4                         # across the board
    parts: [J_RF1, U2]                 # one for each of their ground pads
```

Each part is optional. A via goes only where it clears every track, pad, hole
and keepout on every layer, and stays only where it joins ground on two
layers, so a board with one ground plane needs a pour as well. Vias are never
put in pads. The report's `stitching_vias` counts them under `placed`; a place
on the edge or grid with no room is passed over and not counted. KiCad Routing
Tools only.

### Planes and layers

`boundaries.copper_zones` names the plane nets and their layers. Signals are
routed on the copper layers that carry no plane; a board where every layer
carries one is refused, with the reason in the report.

An entry with `pour: true` is a pour, not a plane. It is left out of the board
the router is given, so its layer stays open to signals, and added once the
tracks are down: copper on its net filling what they left, joined to its pads
through thermal reliefs. A patch that reaches no pad or via of its net is
removed.

```yaml
boundaries:
  copper_zones:
    - {net: GND, layer: In1.Cu}
    - {net: VDD_3V3, layer: In2.Cu}
    - {net: GND, layer: B.Cu, pour: true}
```

The use for it is ground stitching. A ground via placed beside a signal via is
kept only where it joins ground on two layers; with ground a plane on one
inner layer and nothing else, most are taken out again, and the report counts
them under "no room". A ground pour on an outer layer is the second layer.
A list replaces the default planes, so name those too. The report's `pours`
gives each pour's filled area; 0 means it found nothing of its net to join.
Pours are added by KiCad Routing Tools; Freerouting routes without them.

More settings on an entry, plane or pour:

- `clearance` (mm, default 0.3): the gap to other nets' copper. On a plane it
  is also the ring every via of another net cuts out. Under a part with vias
  close together those rings join into one gap that tracks then cross; a
  smaller clearance keeps copper between them.
- `min_thickness` (mm, default 0.25): the narrowest copper the fill leaves.
  Lower it with the clearance, or the strips between holes go again.
- `pads` (`thermal` or `solid`, default `thermal`): how the copper meets its
  own net's pads. Spokes solder more easily; solid copper has the lower
  impedance.
- `via_mm` (mm, at least 1; ground pours only): fill the entry's area with
  ground vias at this spacing. They follow the rules of
  `routing.ground_vias` and are counted with them.

Together they give the ground a radio module's maker asks for beside its
antenna, without filling the whole board:

```yaml
    - net: GND
      layer: F.Cu
      pour: true
      pads: solid
      via_mm: 1.5
      polygon: [[2, 10], [12, 10], [12, 18], [2, 18]]
```

The antenna's own area needs a keepout that forbids `copperpour` and `vias`.

Neither is checked against the fab: keep both above its limits.

`controlled_impedance` and a class's `impedance.layers` restrict that class
to those layers. A width calculated for F.Cu is another impedance on an
inner layer.

**Hint.** A supply net the router cannot fit as a trace is a candidate for a
zone. The report says so for each open power connection.

### Keep-outs and the board edge

`boundaries.keepouts` become KiCad rule areas, which the router obeys. The
board's own edge clearance and hole-to-hole minimum are passed to the router
from the KiCad project (0.5 mm and 0.25 mm unless the project says
otherwise).

### Placement

`placement.hints` and `placement.edge_margin` are not routing settings, but
moving or turning a part is often what opens a way through. Try the search
settings first: they cost a run, and a placement change moves every route.

## Environment

| Variable | Default | What it does |
|---|---|---|
| `KRT_HOME` | `/opt/kicad-routing-tools` | Where KiCad Routing Tools is installed. |
| `BLPL_ROUTE_JOBS` | unset | How many attempts run at once. Unset: the smallest of the CPUs available, the container's CPU limit, its memory limit in GB, and the number of attempts. `1`: one after another. A number given is used as it is. |
| `FREEROUTING_JAR` | unset | The Freerouting jar. Without it Freerouting is reported as not installed. |
| `HDM_KICAD_PYTHON` | found automatically | The Python that can import `pcbnew`. |
| `BLPL_SANDBOX_CPUS` | 2 (8 in the app's compose file) | App only: CPUs a run's container may use. |
| `BLPL_SANDBOX_MEMORY_PER_CPU_GB` | 2 | App only: its memory, per CPU. |

**Hint.** In the app, the two sandbox settings bound the attempts that fit.
8 CPUs at 2 GB each runs 8 attempts at once.

## Command line

| Flag | On | What it does |
|---|---|---|
| `--no-autoroute` | `blpl run` | Skips Stage 6a. The board ships unrouted and Stage 8 excuses the open nets as expected. |
| `--passes N` | `blpl run`, `blpl autoroute` | Freerouting optimisation passes (default 10). KiCad Routing Tools ignores it. |
| `--board B` | `blpl autoroute` | Which board of a multi-board project. |

## Held fixed by BLPL

These are not settings today. Each is a candidate for one, and is listed so
that a panel can show it as fixed rather than leave it invisible.

| What | Value | Why |
|---|---|---|
| Size escalation | off | A net that cannot be routed at its class's sizes fails and is reported. The router's default would narrow it. |
| The project's DRC rules | left as written | The router's default loosens them to match what it routed. |
| Via to same-net pad clearance | the Default class's clearance | Keeps vias out of pads, where they wick solder unless the fab fills and caps them. Fan-out with `underpad` or `auto` is the exception. |
| Routing grid | 0.1 mm | The router's default. |
| Protected and unprotected twin | both, when the board has impedance-controlled nets | Protection keeps RF on its layer but stops every rip-up that would have moved it. Neither wins everywhere. |
| Time allowed per router call | 3600 s | |
| Memory counted per attempt | 1 GB | pet-collar's attempts peaked at 0.66 GB each. |
| Track end snapped to a pad | within 0.15 mm | A near miss on a chamfer. |
| Dangling stub removed | up to 1.0 mm while a connection is open; any length, and dangling vias too, once none is | Longer is a partial route, kept for whoever finishes the board by hand. A complete board has nothing left to finish, so copper that joins nothing goes. |
| Ground stitching via | within 1.0 mm of the via or pad it serves | What Stage 8's RP-001 asks for. |

## Router options BLPL does not pass on

KiCad Routing Tools' `route.py` takes many more options. These are the ones
most likely to earn a setting; none can be set from `project.yaml` today.

| Option | Router default | What it does |
|---|---|---|
| `--via-cost` | 75 (7.5 mm of track) | What a via costs against track length. Lower uses the inner layers more readily. |
| `--layer-costs` | F.Cu 1.0, others 3.0 | Per-layer cost. Steers how much goes on each layer. |
| `--turn-cost` | 1000 | Penalty for a change of direction. |
| `--ripup-abandon-metric` | `stranded` | How a rip-up for a failed tap decides whether to keep trying. |
| `--max-probe-iterations` | 5000 | Steps in the quick probe from each end before the full search. |
| `--bus` and its radii | off | Detects nets with clustered ends and routes them as a group. |
| `--track-proximity-cost` | 0 | Penalty for running close to a track already laid. |
| `--vertical-attraction-cost` | 0 | Bonus for running over a track on another layer. |
| `--ripped-route-avoidance-cost` | 0.1 | Keeps other nets out of a ripped net's corridor until it is routed again. |
| `--rip-existing-nets` | small nets only | Which nets an earlier pass laid may be taken up by a later one. BLPL protects them instead. |
| `--no-power-tap-neckdown` | neck-down on | Stops a power net narrowing into a pad it cannot reach at full width. |

Adding one is a line in `SEARCH_FLAGS` (`core/blpl/core/krt_route.py`), an
entry under `krt_search` in `core/schemas/project_config.v1.json`, and a row
in this document.

## The router's log and the finished board

`autoroute_report.json` keeps the end of the router's own output in `log`.
That output describes the router's copy of the board at the moment it was
printed. Two things it says are not true of what ships, and the report
measures both:

- **The project file.** The router lowers the minimums in the `.kicad_pro`
  beside the board to what it routed at and says so (`FAB FLOOR RELAXED`,
  `PROJECT_WRITES_JSON`). BLPL puts the file back after every step.
  `project_file.router_wrote` lists what the router wrote, and
  `project_file.kept` is true when the file after the route is byte for byte
  the file before it.
- **Power widths.** The router reports each power net it laid under width
  when it lays it: a length, the net's total, and `min`. The length is all
  of the net's track under the width asked for, and `min` is the narrowest
  of it, not the width of that whole length. BLPL widens narrow track
  afterwards. `under_width` is measured on the finished board: one row for
  each net, of a class other than Default, with track narrower than its
  class's width, giving `length_mm`, `under_mm`, `narrowest` and the length
  at each width in `by_width`. An empty list is none. The Default class's
  narrow track is in `track_widths`.

A line in the log that starts `blpl:` is BLPL's, written after the step
whose output it answers.

## Tuning a board that does not route clean

1. Open `.pipeline/open_connections.json`: which net, which two ends, how far
   apart, and the reason given.
2. Look at what is round the failing pad on its layer. The router's log names
   the blocking nets (`Blocking obstacles: NET(n track)`), but the report
   keeps only the last 20,000 characters of it.
3. Add retry entries, one change each, and run. Compare `attempts` in
   `autoroute_report.json`.
4. Move the entry that routes clean to the top of `retry`, with a comment
   saying what it fixed and on which run.
5. If no setting closes it, change the design: a class of its own for the
   net, a zone for a supply, or a placement hint.
6. Check the result with Stage 7's DRC, not the router's own count.

## The fab's rules

```yaml
fabrication:
  design_rules: jlcpcb        # or pcbway, or generic (the stricter of the two)
  copper_oz: {outer: 1}
```

With this set, routing with KiCad Routing Tools writes the fab's published
limits into the board's KiCad custom rules (`<board>.kicad_dru`), so KiCad's
own check, Stage 7 and anyone who opens the board are all held to them. The
rules are [kicad-druid](https://github.com/Cimos/kicad-druid)'s (MIT), which
are generated from each fab's capabilities page and checked against a test
board. The table used follows the board: 2 layers, 4, or 6 and more at 1 oz,
and the 2 oz table whenever `copper_oz.outer` is 2 or more.

They are not written as published. A KiCad custom rule replaces the net
class's figure for whatever it matches, larger or smaller, so JLCPCB's
0.09 mm between tracks would stop KiCad checking the 0.25 mm an RF class
asked for. Each rule is kept only where it asks for more than the board does:

- a clearance applies to nets whose class has less, and is left out when
  every class has as much;
- a figure the board's own rules already meet (hole clearance, hole to hole,
  edge clearance, minimum track width) is left out;
- a preferred value, such as the impedance presets, is left out: it is not
  a limit;
- a size the fab makes at extra cost is a warning, not an error, and is
  written before every limit, so a limit of the same kind always decides.
- the silk-to-pad clearance is left out. The fab clips silk over a pad
  opening itself, and KiCad's own library footprints sit 0.14 mm from it where
  JLCPCB prints 0.15, so the rule fails a board for its stock parts. The text
  height and line width rules stay; `silkscreen.label_size` sets the labels'.

The report's `rules_file.fab.rules` lists the rules that were written, which
is the list of places where the fab is stricter than the project.
`rules_file.fab.left_out` lists any clearance rule that could not be written
because a net class with more clearance has a quote or a backslash in its
name: a rule's condition cannot name such a class to step round it.

Two figures come from JLCPCB's own design guides, where they ask for more
than its capabilities table: castellated holes of at least 0.6 mm, and
0.16 mm trace and space at 2 oz.

The router has one clearance per net class. What a fab asks between a track
and a pad with a hole (0.2 mm at JLCPCB) is put on those pads as their own
clearance while the board is routed and its tracks are widened, and taken off
again; the rule in the file says it from then on.

A part given its own clearance under `routing.fanout` keeps it: its rules are
written after the fab's, and KiCad applies the last rule that matches.

A `.kicad_dru` that BLPL did not write is never replaced. The review says so
(`FO-004`), and the fab's rules are then yours to add.
