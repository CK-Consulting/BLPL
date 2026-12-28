# Tutorial: a USB-C power tap, end to end

This walks through BLPL on a small board that works: USB-C in, a 3.3 V regulator, and a two-pin header out. Seven parts, two layers, 26 x 20 mm. You write one Markdown file, check it, run the pipeline, read the review, fix two things the review found, and open the board in KiCad.

![The finished board, rendered in KiCad: a USB-C receptacle at the front edge, a SOT-23-5 regulator, a two-pin header at the back edge, and four 0603 parts](images/usbc-tap.png)

## What you need

- BLPL installed, with its library submodules (see [`install.md`](install.md)).
- A model for Stage 1, which resolves each part to a library symbol. Set `ANTHROPIC_API_KEY`, or pick OpenAI or a local Ollama model as the [install guide](install.md#llm-configuration) describes. No other step here uses a model.
- For the whole tutorial: KiCad 10, a router and ngspice. All of them are optional. Without KiCad you still get the schematic and the board file, but nothing checks or routes them. Without ngspice the simulation is skipped. A skipped step says so and gives its reason. The app's backend image has all three installed; for your own machine, see [routing settings](routing-settings.md#environment) for the router and [`install.md`](install.md) for the rest.

## 1. Write the design

```bash
mkdir -p ~/blpl-example
cd ~/blpl-example
```

Markdown files sit at the project root. Create `design.md`:

````markdown
# USB-C Power Tap

Takes 5 V from a USB-C port and gives 3.3 V on a two-pin header.

## Project identity

| Field | Value |
|---|---|
| Name | USBC_Tap |
| Board ID | UT-1 |
| Dimensions | 26 x 20 mm |

## Stackup

2-layer, 1.6 mm, ENIG finish.

## Net classes

| Class | trace_width | clearance | via_dia | via_drill |
|---|---|---|---|---|
| Default | 0.2 | 0.15 | 0.6 | 0.3 |
| Power_Bulk | 0.6 | 0.2 | 0.8 | 0.4 |

## BOM

| Ref | MPN | Manufacturer | Package | Symbol | Pin Count | Role |
|-----|-----|--------------|---------|--------|-----------|------|
| U1 | AP2127K-3.3TRG1 | Diodes Incorporated | Package_TO_SOT_SMD:SOT-23-5 | Regulator_Linear:AP2127K-3.3 | 5 | 3.3 V linear regulator |
| J_USB_C | USB4125-GF-A | GCT | Connector_USB:USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal | Connector:USB_C_Receptacle_PowerOnly_6P | 7 | USB-C power input |
| J_OUT | 61300211121 | Wurth Elektronik | Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical | Connector_Generic:Conn_01x02 | 2 | 3.3 V output |
| C1 | CL10A105KB8NNNC | Samsung | Capacitor_SMD:C_0603_1608Metric | Device:C | 2 | Regulator input, 1uF 50V |
| C2 | CL10A105KB8NNNC | Samsung | Capacitor_SMD:C_0603_1608Metric | Device:C | 2 | Regulator output, 1uF 50V |
| R1 | RC0603FR-075K1L | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | CC1 pull-down, 5.1k |
| R2 | RC0603FR-075K1L | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | CC2 pull-down, 5.1k |

## U1 pinout

| Pin | Signal | Function |
|-----|--------|----------|
| 1 | VBUS | Input |
| 2 | GND | Ground |
| 3 | VBUS | Enable, tied to the input so it is always on |
| 4 | NC | Not connected |
| 5 | VCC_3V3 | Output |

## Connector J_USB_C, USB-C receptacle

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| A5 | CC1 | Tells the source a device is attached | |
| A9 | VBUS | Supply | 5V |
| A12 | GND | Ground | 0V |
| B5 | CC2 | Tells the source a device is attached | |
| B9 | VBUS | Supply | 5V |
| B12 | GND | Ground | 0V |
| SH | GND | Shield | 0V |

## Connector J_OUT, 3.3 V output

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | VCC_3V3 | Supply | 3.3V |
| 2 | GND | Ground | 0V |

## Connections

| Ref | Pin 1 | Pin 2 | Purpose |
|-----|-------|-------|---------|
| C1 | VBUS | GND | U1 input capacitor, at U1 pin 1 |
| C2 | VCC_3V3 | GND | U1 output capacitor, at U1 pin 5 |
| R1 | CC1 | GND | J_USB_C pull-down, at J_USB_C |
| R2 | CC2 | GND | J_USB_C pull-down, at J_USB_C |
````

What each part of the file does:

- **Project identity**, **Stackup** and **Net classes** become `project.yaml` in step 3.
- **BOM** names the parts. A full `Library:Name` in *Package* and *Symbol* says exactly which KiCad footprint and symbol you mean.
- **The pinout tables** say what each pin connects to. Pins that share a signal name are on the same net, so `VBUS` on `U1` and `VBUS` on `J_USB_C` are joined.
- **Connections** wires the two-pin parts. The purpose column also guides placement: "at U1 pin 1" asks for the capacitor to sit beside that pin.

## 2. Check it before running anything

```bash
blpl doctor --project-dir ~/blpl-example
```

Do this first, every time. Stage 0 skips any table it cannot classify, so a mistyped heading can cost you a connector while the pipeline still runs and emits a board that looks fine. The doctor reads the same Markdown, writes nothing, and tells you what would be lost. On the file above it has one warning:

```
doctor: OK  tables=7 (used 7, discarded 0)  errors=0 warnings=1
```

The warning is `DOC-007`: there is no `project.yaml` yet. That is the next step.

Now break the file on purpose. Change the heading `## Connector J_USB_C, USB-C receptacle` to `## USB-C receptacle pinout`, which drops the reference designator, and run the doctor again:

```
[ERROR  ] DOC-002  Pinout table under "USB-C receptacle pinout" has no refdes to anchor to — its pins will be dropped or merged into the wrong connector.
```

A pinout table belongs to the part named in its heading. The other words don't matter, but a heading with no reference designator belongs to nothing. Put the heading back before you go on.

Two more mistakes worth trying:

- Shorten the regulator's package to `SOT-23-5`. The doctor stops with `DOC-013`, because that name matches 11 footprints and it will not guess.
- Delete the *U1 pinout* section. The doctor warns with `DOC-011`: Stage 3 will stop and ask how the chip's pins map. You can answer there with [`blpl resolve-pin-map`](cli.md#resolve-pin-map).

Every check is listed in [`cli.md`](cli.md#doctor).

## 3. Make `project.yaml`

```bash
blpl init --project-dir ~/blpl-example
```

This writes `~/blpl-example/project.yaml` with the board's size, stackup and net classes, all taken from your Markdown. Values it could not find are marked `(default)` in its output, so check those on your own designs. You edit this file by hand from now on; `blpl init` leaves an existing one alone unless you pass `--force`.

Run the doctor once more and it is clean:

```
doctor: OK  tables=7 (used 7, discarded 0)  errors=0 warnings=0
```

## 4. Run the pipeline

```bash
blpl run --project-dir ~/blpl-example
```

This runs Stages 0 to 8 in order. The lines to look for, from a run with KiCad, a router and ngspice installed:

```
stage0-det: 7 components, 7 connectors  (1 .md files)
stage2: 7 hit / 0 needs_variant / 0 miss (of 7)
stage3: 7 auto-generated, 0 pending user input
stage4: 5 nets (21 pad members, 0 diff pairs)
stage5: emitted HDM with 7 components, 5 nets, 3 test points (policy: power)
autoroute: routed USBC_Tap_<timestamp>.kicad_pcb with KiCad Routing Tools, 0 connection(s) still open
stage7: PASS with warnings  klc=ok  erc=ok  drc=warning (3 warnings)  coverage=7 hit / 0 miss
stage8: PASS  emitter=0  design=5  expected=1  placeholders=0
        [spice] 3 simulated on ngspice — 3 pass, 0 warn, 0 fail
```

Your counts can differ a little, because Stage 1 asks a model and the router is a separate program with its own version.

Two places hold the results:

- `kicad/` has the current KiCad project, with its own copy of the symbols and footprints it uses, and the reports in `kicad/reports/`. Commit this folder.
- `.pipeline/` has what each stage wrote: `bom.json`, `nets.json`, `hdm.yaml` and so on. Look here when something is not what you expected.

Each stage is also a command of its own (`blpl stage4 --project-dir ...`), and `blpl run --from stage4` picks up from one. See [`pipeline-stages.md`](pipeline-stages.md) for what each one reads and writes.

## 5. Read the review

Open `kicad/reports/review.md`. Stage 7 asked whether this is a legal KiCad project. Stage 8 asks whether it is a good board, and sorts what it finds by whose job it is:

- **emitter**: BLPL lost or mangled something. These are our bugs, and they fail the run.
- **design**: a point about the board you described. Yours to judge.
- **expected**: something did not run this time, and the line says why. Here it is the parts lifecycle check, which needs a distributor's API key.

This board has no emitter defects and five design issues. Two of them are easy to fix:

- **`GP-002`**: no ground plane. The ground net is routed as tracks.
- **`PM-002`**: the output header is 0.42 mm from the board edge.

If you look at the board you will also see something the review does not mention: the USB-C connector is not at an edge, so a cable could not reach it. A clean report does not replace looking at the board.

## 6. Fix the board

Open `project.yaml`. Replace the line `  copper_zones: []` with:

```yaml
  copper_zones:
  - {net: GND, layer: B.Cu, pour: true}
```

and add this at the end of the file:

```yaml
placement:
  hints:
    J_USB_C: {edge: bottom}
    J_OUT: {edge: top}
```

The first pours ground over the back of the board. The second puts the USB-C connector and the output header at opposite edges. Run the pipeline again:

```bash
blpl run --project-dir ~/blpl-example
```

`GP-002` is gone, and the header's edge distance is now a warning at 0.61 mm where it was an error. The connector is at the front edge, as in the picture at the top. Five design issues are still listed, because a ground pour brings advice of its own (`VS-002`, no stitching vias). The rest is for you to weigh. `IO-001`, for example, asks for EMC filtering at the USB connector, which a product would want and a bench adapter may not.

All the settings are in the [user guide](user-guide.md), including placement by exact position, other board outlines, cutouts and keep-outs.

## 7. Open it in KiCad

Open `~/blpl-example/kicad/USBC_Tap.kicad_pro`. The schematic and the board are ordinary KiCad files, and you can go on working in KiCad from here. The next `blpl run` replaces the files in `kicad/`, so make changes you want to keep in `design.md` or `project.yaml`, or save the project somewhere else first.

## 8. Build the fab files

```bash
python -m blpl.core.release --project-dir ~/blpl-example
```

This needs KiCad. It checks the board against a release gate, and if the gate passes it writes one zip under `release/` with gerbers, drill files, placement, BOM, assembly files for JLCPCB and PCBWay, and the KiCad project. `CONFIRM-WITH-FAB.txt` in the zip lists what to settle with the fab first.

This example has been checked by KiCad's rules and by simulation. It has not been built, so review it as you would any design before you order one.

## What to do next

- Bigger projects: split the Markdown by subsystem (`core.md`, `power.md`, `network.md`).
- The web app, with chat, a board viewer and a Release tab: [`user-guide.md`](user-guide.md) and [`workbench.md`](workbench.md).
- Reference designs and your own symbol or footprint libraries: [`references.md`](references.md).
- Parts you can actually buy: `blpl bom-check` lists the rows that cannot be ordered yet.
- Every command and flag: [`cli.md`](cli.md).
