# Pipeline settings

Every setting that changes what a pipeline stage does, stage by stage: where
it is set, its default, and whether the app has a control for it. Routing
(Stage 6a) has its own page, [routing-settings.md](routing-settings.md).

This is an inventory, written as the groundwork for a settings panel in the
app. A setting is one of four kinds:

| Kind | Meaning |
|---|---|
| `project.yaml` | A key in the project's configuration, checked against `core/schemas/project_config.v1.json`. |
| CLI | A flag of the `blpl` command. |
| env | An environment variable, set for the deployment. |
| fixed | A value in the code. Not a setting today; listed because someone tuning a board would want to know it is there. |

**In the app** says whether there is a form control. Every `project.yaml` key
can also be edited as text in the workbench, and the Board panel keeps the
keys it has no field for when it saves.

What the app can and cannot do today:

- The Board panel (Project settings) has fields for the outline, cut-outs,
  keep-outs, layer count, thickness, finish, net class width and clearance,
  impedance, and everything under `fabrication`.
- Running the pipeline from the app always runs
  `blpl run --from X --to Y --continue-on-error`, with a board when one is
  chosen. No other flag can be passed, so every CLI row below marked "no" is
  out of reach from the app altogether.
- The Board panel shows 4 layers and ENIG when a project sets neither. The
  pipeline's own fallbacks are 2 layers and "not specified". The placeholders
  are not the real defaults.

## Stage 0: markdown to design artifact

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `run --stage0 det\|llm\|both` | CLI | `det` | Deterministic parse, LLM parse, or both with a comparison. | Partly: the LLM parse and the comparison can be run as single stages; a run always uses `det`. |
| `--llm-provider`, `--llm-model`; `HDM_LLM_PROVIDER`, `HDM_LLM_MODEL` | CLI, env | `anthropic`, and a model per provider | Which model Stage 0's LLM parse and Stage 1 use. | Yes, as Task routing. |
| `HDM_LLM_CHAIN`, `HDM_LLM_CHAINS` | env | unset | Providers to fall back through, in order. | Yes, as Task routing; the backend sets them. |
| `OLLAMA_HOST` | env | unset | Where Ollama answers. | Yes, as an endpoint's address. |
| Output tokens per request | fixed | 16384, or the model's own ceiling | | No |
| Retries on malformed JSON | fixed | 3 | | No |

## Stage 1: BOM resolution

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `--full` | CLI | off | Resolves every row again, discarding reuse and hand edits. | No |
| `--source det\|llm` | CLI | `det` | Which Stage 0 artifact is read (also Stages 4 and 5). | No |
| Parts per LLM call | fixed | 12 | | No |
| Low-confidence threshold | fixed | 0.9 | Rows below it are listed after the stage. | No |

## Stage 2: library coverage

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `--symbols-root`, `--footprints-root` | CLI | the repository's KiCad libraries | Which libraries are searched. | No |
| `BLPL_MODULES_ROOT` | env | `~/.blpl/modules` | The shared vendor library. | No |
| Fuzzy match threshold | fixed | 0.5 (Jaccard) | The lowest score that counts as a fuzzy match. | No |
| Shortest MPN matched by containment | fixed | 6 characters | | No |

## Stage 3: gap fill

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `--auto-fill-gaps` | CLI | off | Generates a plain rectangular symbol for a gap whose pin count is known. | No. The stage's description mentions it; there is no switch. |
| `resolve-pin-map` | CLI | | Fills one row's pin map by hand, from a library symbol or a CSV. | No |

## Stage 4: net synthesis

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `net_class_rules` | `project.yaml` | none | Name patterns that put a net in a class, over the built-in guess. First match wins. Applied in Stage 5. | No |
| Built-in class guesses | fixed | supplies to `Power_Bulk`; USB, PCIe, RGMII and RF names to their classes | | No |
| Differential pair suffixes | fixed | `P`/`N`, `DP`/`DM`/`DN` and others | How a pair is recognised by name. | No |
| No-connect markers | fixed | `NC`, `N/C`, `DNC`, `-` and others | Pin-table cells read as not connected. | No |

## Stage 5: board description (placement, planes, test points)

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `project.name`, `project.board_id` | `project.yaml` | required | | No |
| `project.dimensions` | `project.yaml` | required | Board size; taken from the outline when there is one. | Yes |
| `project.stackup.layers` | `project.yaml` | 2 | Copper layers, 1 to 12. | Yes |
| `boundaries.board_outline` | `project.yaml` | a rectangle of the dimensions | | Yes |
| `boundaries.cutouts` | `project.yaml` | none | | Yes |
| `boundaries.keepouts` | `project.yaml` | none; an entry forbids everything on every copper layer unless it says otherwise | | Yes |
| `boundaries.copper_zones` | `project.yaml` | `auto`: on 4 or more layers, GND on In1.Cu and the busiest supply on In2.Cu | Planes: `auto`, `none`, or a list of net and layer. | No |
| `net_classes.<class>.trace_width`, `.clearance` | `project.yaml` | `Default` must exist | | Yes |
| `net_classes.<class>.via_dia`, `.via_drill` | `project.yaml` | | | No |
| `net_classes.<class>.diff_pair_width`, `.diff_pair_gap`, `.coplanar_gap` | `project.yaml` | | | Yes |
| `net_classes.<class>.impedance` | `project.yaml` | `true` means 50 ohm single-ended, 10% | | Yes |
| `controlled_impedance` | `project.yaml` | none | Puts matching nets on an impedance class. | Yes |
| `placement.hints.<ref>` | `project.yaml` | none | `x`, `y`, `rot`, `side`, `near`, `edge` for one part. | No |
| `placement.edge_margin` | `project.yaml` | 1.0 mm | Courtyard to board edge. | No |
| `test_points.policy` | `project.yaml` | `power` | `none`, `power` or `all`. | No |
| `test_points.symbol`, `.footprint` | `project.yaml` | KiCad's 1.0 mm test pad | | No |
| `test_points.include`, `.exclude`, `.include_diff_pairs` | `project.yaml` | none | | No |
| `test_points.include_controlled_impedance` | `project.yaml` | false | | Yes |
| `assembly.dnp`, `.footprint_only`, `.hand_fit` | `project.yaml` | none | How each part is built; changes the BOM and placement files. | No |
| `silkscreen.labels` | `project.yaml` | none | | No |
| `review.accept` | `project.yaml` | none | Findings that are true and intended, each with a reason. Used by Stages 5, 7 and 8. | No |
| Gap between courtyards | fixed | 0.5 mm | The placer takes it as a parameter; Stage 5 never passes one. | No |
| Size of a footprint with no geometry | fixed | 5 x 5 mm | | No |
| "Major part" area | fixed | 20 mm² | Parts at least this big are placed first. | No |
| Nets ignored when grouping parts | fixed | GND, AGND, DGND, PGND, VSS, VDD, VCC | | No |
| Parts pulled to the edge | fixed | references starting J, SW, TP, BZ, SPKR, M_, ANT | | No |
| Edge margin for those parts | fixed | 0.3 mm | Replaces `edge_margin` for them. | No |

## Stage 6: KiCad files

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `project.stackup.thickness` | `project.yaml` | 1.6 mm | | Yes |
| `project.stackup.finish` | `project.yaml` | not specified | | Yes |
| `project.stackup.prepreg`, `.core`, `.er` | `project.yaml` | 0.2104 mm prepreg; core derived; er 4.4 prepreg, 4.5 core | The dielectric stack, which sets outer-layer impedance. | No |
| `fabrication.*` | `project.yaml` | 1 oz outer, 0.5 oz inner, FR-4, tented vias | Copper weight, laminate, Tg, colours, gold fingers, via protection, castellation. | Yes, every key |
| `silkscreen.references`, `.label_size`, `.clip_to_copper`, `.marking` | `project.yaml` | `fit`; 0.8 mm; off; no marking | | No |
| Class values when a key is missing | fixed | clearance 0.2, track 0.25, via 0.6/0.3 | Written to the KiCad project. | No |
| Board-wide rules | fixed | copper to edge 0.5, hole clearance 0.25, hole to hole 0.25 mm | Written to the KiCad project and given to the router. | No |
| Silkscreen pad margin, smallest text | fixed | 0.05 mm, 0.8 mm | | No |
| Schematic grid, sheet sizes, parts per row | fixed | 1.27 mm, A4 to A0, 3 | | No |
| `HDM_KICAD_PYTHON` | env | found automatically | KiCad's own Python. | No |
| `BLPL_KICAD_PLUGIN_DIR` | env | the installed plugin | | No |

## Stage 6a: routing

See [routing-settings.md](routing-settings.md).

## Stage 7: validation

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `review.accept` with `erc:<type>` or `drc:<type>` | `project.yaml` | none | Accepts a named ERC or DRC violation. An unconnected item or a parity error cannot be accepted. | No |
| Strictness | fixed | every severity counts; zones refilled before DRC | A warning fails the stage. | No |
| Time allowed | fixed | ERC and DRC 120 s each, library check 60 s | | No |

## Stage 8: review

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `--no-emc`, `--no-spice` | CLI | both run | Skips the EMC pass or the simulations. | No |
| `--lifecycle`, `--no-lifecycle` | CLI | runs when distributor credentials exist | The distributor lifecycle audit. | No |
| `DIGIKEY_CLIENT_ID` and `_SECRET`, `MOUSER_SEARCH_API_KEY`, `ELEMENT14_API_KEY` | env | unset | Credentials for that audit. | No |
| `BLPL_KICAD_HAPPY` | env | the repository's copy | Where the analysers are. | No |
| `review.accept` | `project.yaml` | none | Accepts a review finding by rule. | No |
| Time allowed for the analysers | fixed | schematic 60 s plus 4 s a part, between 180 and 1800 s; board 300 s | | No |
| Time allowed per simulation | fixed; `blpl spice --timeout` | 5 s | | No |

## Release

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| `--lcsc`, `--odb`, `--circuithub`, `--gerber-zip`, `--seeed` | CLI | off | Optional outputs of the release package. | Yes, as tick boxes |
| `assembly.attrition.<MPN>` | `project.yaml` | a table by package size | Spare parts to order. | No |
| `assembly.seeed_fusion` | `project.yaml` | none | Seeed order data. | No |
| `bom-assembly --house`, `--lcsc` | CLI | both houses | Assembly house files. | No |

## The app and the deployment

| Setting | Kind | Default | What it does | In the app |
|---|---|---|---|---|
| Task routing | per user and per project | | Which model endpoint serves chat, Stage 0, Stage 1, vision and the review panel. | Yes |
| Auto-lock | per project; `BLPL_SANDBOX_IDLE_S` for the default | 60 minutes | When an unused project is sealed. | Yes |
| `BLPL_SANDBOX_CPUS`, `BLPL_SANDBOX_MEMORY_PER_CPU_GB` | env | 2, 2 | What a run's container may use. | No |
| `BLPL_EXTRACT_MAX_TOKENS` | env | 65536 | Output limit for datasheet extraction. | No |
| `BLPL_UPLOAD_MAX_MB` | env | 100 | Size limit per uploaded file. | No |
| `BLPL_QUARANTINE_REQUIRE_SCAN` | env | off | Holds a download that could not be virus-scanned. | No |
| `BLPL_FETCH_MAX_MB`, `BLPL_FETCH_DEADLINE_S` | env | 50, 120 | Limits on a datasheet fetch. | No |
| `BLPL_LOG_LEVEL`, `BLPL_LOG_RETAIN_DAYS` | env | , 30 | Diagnostic logging. | No |

Paths, the sandbox, the proxy, storage, sign-in and mail have their own
environment variables. They configure the installation, not the pipeline,
and are left out here.

## What the inventory shows

- The Board panel covers the board's shape, its classes' widths and its
  fabrication. The keys without a control are the ones a board is tuned
  with: planes, via sizes, placement hints,
  test points, the dielectric stack, and all of `routing`.
- No pipeline flag can be set from the app. `--full`, `--auto-fill-gaps`,
  `--no-spice` and the Stage 0 mode need a terminal.
- `review.accept` is used by three stages and has no control.
- The placer's 0.5 mm courtyard gap is the one fixed value that most plainly
  wants to be a setting: the code already takes it as a parameter.
