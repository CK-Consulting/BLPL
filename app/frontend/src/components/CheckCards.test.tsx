import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  artifactName,
  BuiltFromCard,
  ModelsCard,
  rootLabel,
  RoutingCard,
  SimulationCard,
  ValidationCards,
  type Validation,
  TypeHelp,
} from "./CheckCards";
import { RULE_HELP } from "./ruleHelp";

/** Serve pipeline files by the path asked for; anything else is a 404. */
function serve(files: Record<string, unknown>) {
  const asked: string[] = [];
  globalThis.fetch = vi.fn(async (url: string) => {
    asked.push(url);
    const name = url.split("/artifacts/")[1];
    const found = name !== undefined && name in files;
    const json = found ? files[name] : { detail: "no artifact" };
    return {
      ok: found,
      status: found ? 200 : 404,
      statusText: found ? "OK" : "Not Found",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => json,
      text: async () => JSON.stringify(json),
    };
  }) as unknown as typeof fetch;
  return asked;
}

const validation: Validation = {
  ok: false,
  klc_symbols: { ok: true, skipped: false, results: [], note: "no symbols to check" },
  erc: {
    ok: true,
    skipped: false,
    violation_count: 1,
    accepted_count: 1,
    accepted: [
      {
        rule_id: "erc:pin_to_pin",
        description: "Pins of type Bidirectional and Power output are connected",
        components: ["U1"],
        accepted_reason: "PWR_FLAG on a GPIO-fed rail",
      },
    ],
  },
  drc: {
    ok: false,
    skipped: false,
    violation_count: 2,
    unconnected_count: 1,
    open_connections: { count: 1, by_kind: { plane: 1 } },
  },
  coverage: { ok: false, skipped: false, total: 3, hit: 1, miss: 1, needs_variant: 1 },
};

const drcReport = {
  source: "core_2026-12-01_000000Z",
  violations: [
    {
      type: "clearance",
      severity: "error",
      description: "Clearance violation",
      items: [{ description: "Pad 1 of C4", pos: { x: 10, y: 20 } }],
    },
    {
      type: "clearance",
      severity: "error",
      description: "Clearance violation",
      items: [{ description: "Pad 2 of R7", pos: { x: 11, y: 21 } }],
    },
  ],
  unconnected_items: [
    { type: "unconnected_items", description: "Missing connection between items", items: [] },
  ],
  schematic_parity: [],
};

const openConnections = {
  count: 1,
  by_kind: { plane: 1 },
  items: [
    {
      net: "3V3",
      kind: "plane",
      reason: "not_reached",
      distance_mm: 3.5,
      ends: [{ what: "Pad 10 [3V3] of J_CAM" }, { what: "Pad 3 [3V3] of J_CAM" }],
      fix: "The plane does not reach this pad: check its via.",
    },
  ],
};

describe("the validation cards", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("stay closed until asked, and fetch nothing while closed", () => {
    const asked = serve({});
    render(<ValidationCards validation={validation} projectId="p" board="core" />);
    expect(screen.getByRole("button", { name: /DRC/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("2 violations · 1 unconnected")).toBeTruthy();
    expect(asked).toEqual([]);
  });

  it("DRC opens to the violations by type, the open connections by net, and the file", async () => {
    const asked = serve({
      "drc_report.core.json": drcReport,
      "open_connections.core.json": openConnections,
    });
    const opened: string[] = [];
    render(
      <ValidationCards
        validation={validation}
        projectId="p"
        board="core"
        onOpenFile={(path) => opened.push(path)}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /DRC/ }));

    expect(await screen.findByText("Rule violations (2)")).toBeTruthy();
    expect(screen.getByText("Pad 1 of C4")).toBeTruthy();
    expect(screen.getByText("Pad 2 of R7")).toBeTruthy();
    // The pipeline's explained list wins over kicad-cli's bare one.
    expect(await screen.findByText(/Pad 10 \[3V3\] of J_CAM\s+↔\s+Pad 3 \[3V3\] of J_CAM/)).toBeTruthy();
    expect(screen.getByText("The plane does not reach this pad: check its via.")).toBeTruthy();
    expect(asked).toContain("/api/projects/p/artifacts/drc_report.core.json");

    await userEvent.click(screen.getAllByRole("button", { name: "open the file" })[0]);
    expect(opened).toEqual([".pipeline/drc_report.core.json"]);
  });

  it("ERC shows a waived violation with the reason it was accepted", async () => {
    serve({ "erc_report.json": { source: "x", sheets: [{ violations: [] }] } });
    render(<ValidationCards validation={validation} projectId="p" board={null} />);
    expect(screen.getByText("1 violations · 1 accepted")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /ERC/ }));
    expect(await screen.findByText(/1 accepted in project.yaml/)).toBeTruthy();
    expect(screen.getByText("Accepted because: PWR_FLAG on a GPIO-fed rail")).toBeTruthy();
  });

  it("ERC reads a report that lists violations at the top level, with no sheets", async () => {
    serve({
      "erc_report.json": {
        violations: [
          { type: "pin_not_driven", severity: "error", description: "Input pin not driven", items: [{ description: "Symbol U2 Pin 4" }] },
        ],
      },
    });
    render(<ValidationCards validation={validation} projectId="p" board={null} />);
    await userEvent.click(screen.getByRole("button", { name: /ERC/ }));
    expect(await screen.findByText("Symbol U2 Pin 4")).toBeTruthy();
    expect(screen.queryByText("No violations.")).toBeNull();
  });

  it("ERC with no report on disk shows what kicad-cli said instead of nothing", async () => {
    serve({});
    const broken: Validation = {
      ok: false,
      erc: { ok: false, skipped: false, exit_code: 3, stderr_tail: "Failed to load schematic" },
    };
    render(<ValidationCards validation={broken} projectId="p" board={null} />);
    await userEvent.click(screen.getByRole("button", { name: /ERC/ }));
    expect(await screen.findByText(/kicad-cli wrote no ERC report/)).toBeTruthy();
    expect(screen.getByText("Failed to load schematic")).toBeTruthy();
  });

  it("Coverage lists the parts that did not resolve, not the ones that did", async () => {
    serve({
      "coverage_report.json": {
        rows: [
          { local_id: "U1", mpn: "BM20BC", status: "hit" },
          { local_id: "U7", mpn: "XYZ-1", status: "miss", symbol_query: "Vendor:XYZ" },
          { local_id: "C9", mpn: "CAP-9", status: "needs_variant" },
        ],
      },
    });
    render(<ValidationCards validation={validation} projectId="p" board={null} />);
    expect(screen.getByText("1/3 hit · 1 miss · 1 need a variant")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Coverage/ }));
    expect(await screen.findByText("U7")).toBeTruthy();
    expect(screen.getByText("needs a variant")).toBeTruthy();
    expect(screen.queryByText("U1")).toBeNull();
  });

  it("KLC says which symbols it checks when there were none", async () => {
    serve({});
    render(<ValidationCards validation={validation} projectId="p" board={null} />);
    await userEvent.click(screen.getByRole("button", { name: /KLC/ }));
    expect(screen.getByText(/Stage 3 generates a symbol only for a part with no library symbol/)).toBeTruthy();
  });

  it("KLC shows the project's own symbols for information, with what the checker said", async () => {
    serve({});
    const withProject: Validation = {
      ...validation,
      klc_project_symbols: {
        ok: false,
        skipped: false,
        results: [
          { file: "/p/libraries/symbols/BM20BC.kicad_sym", ok: false, state: "violations",
            rules: ["S4.2", "S5.1"], stdout_tail: "Violating S4.2\n  Pins should be grouped by function" },
          { file: "/p/libraries/symbols/old.kicad_sym", ok: false, state: "unreadable",
            reason: 'Version of symbol file is "20211014", not "20251024"' },
          { file: "/p/libraries/symbols/good.kicad_sym", ok: true, state: "pass" },
        ],
      },
    };
    render(<ValidationCards validation={withProject} projectId="p" board={null} />);
    // The card still passes: project symbols do not decide it.
    const head = screen.getByRole("button", { name: /KLC/ });
    expect(head.textContent).toContain("pass");
    expect(head.textContent).toContain("3 project symbols: 1 off convention, 1 not checked");
    await userEvent.click(head);
    expect(screen.getByText("BM20BC.kicad_sym")).toBeTruthy();
    expect(screen.getByText("S4.2, S5.1")).toBeTruthy();
    expect(screen.getByText(/these never fail validation/)).toBeTruthy();
    expect(screen.getByText(/A symbol\s+library saved by an older KiCad stops it/)).toBeTruthy();
    expect(screen.getByText(/Pins should be grouped by function/)).toBeTruthy();
  });
});

describe("what a violation type means", () => {
  it("is said for a type whose meaning does not depend on the design, and not invented for one unknown", () => {
    const { container, rerender } = render(<TypeHelp type="unconnected_items" />);
    expect(container.textContent).toContain("the board is not fully routed");
    expect(container.textContent).toContain("What to do:");
    rerender(<TypeHelp type="a_type_kicad_adds_next_year" />);
    expect(container.textContent).toBe("");
    rerender(<TypeHelp type={undefined} />);
    expect(container.textContent).toBe("");
  });

  it("every entry says both what it means and what to do", () => {
    for (const [type, help] of Object.entries(RULE_HELP)) {
      expect(help.means.length, type).toBeGreaterThan(20);
      expect(help.fix.length, type).toBeGreaterThan(10);
      expect(type).toMatch(/^[a-z_]+$/);
    }
  });
});

describe("the simulation card", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("opens to each subcircuit, from the board's review folder", async () => {
    const asked = serve({
      "review.core/spice.json": {
        simulation_results: [
          { subcircuit_type: "decoupling", reference: "C1/C2", rail: "3V3", status: "pass", note: "Z=0.002Ω at 1MHz" },
          { subcircuit_type: "decoupling", reference: "C9", rail: "VBAT", status: "warn", note: "converged with warnings" },
          {
            subcircuit_type: "rc_filter",
            components: ["R5", "C3"],
            status: "fail",
            expected: { fc_hz: 1000 },
            simulated: { fc_hz: 1012 },
            delta: { fc_pct: 1.2 },
          },
        ],
      },
    });
    render(
      <SimulationCard
        simulation={{ simulator: "ngspice", counts: { total: 2, pass: 1, warn: 1, fail: 0, skip: 0 } }}
        projectId="p"
        board="core"
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /ngspice/ }));
    expect(await screen.findByText("C9")).toBeTruthy();
    expect(screen.getByText("converged with warnings")).toBeTruthy();
    // The numbers, and the parts when the row has no reference of its own.
    expect(screen.getByText("R5/C3")).toBeTruthy();
    expect(screen.getByText("fc_hz: 1000")).toBeTruthy();
    expect(screen.getByText("fc_hz: 1012")).toBeTruthy();
    expect(screen.getByText("fc_pct: 1.2")).toBeTruthy();
    expect(asked).toEqual(["/api/projects/p/artifacts/review.core/spice.json"]);
  });

  it("does not read as a pass when the run failed and counted nothing", () => {
    serve({});
    render(<SimulationCard simulation={{ ok: false, reason: "ngspice crashed" }} projectId="p" board={null} />);
    expect(screen.getByText("nothing verified")).toBeTruthy();
    expect(screen.queryByText("pass")).toBeNull();
  });
});

describe("the board in 3D card", () => {
  beforeEach(() => vi.restoreAllMocks());

  const models = {
    skipped: false, ok: false, reason: "", step: "board_3d.core.step", bytes: 1_087_767,
    summary: { parts: 53, ok: 37, missing_file: 5, no_model: 1, none_needed: 10 },
    without_a_body: [
      { ref: "U2", footprint: "Seeed:Wio-LR2021_V1", state: "no_model" as const, model: null },
      { ref: "U3", footprint: "v:MAXM10", state: "missing_file" as const, model: "MAX-M10M-20B.stp" },
    ],
  };

  it("counts parts with a body, offers the file, and names the parts left out", async () => {
    serve({});
    render(<ModelsCard models={models} projectId="p" board="core" />);
    expect(screen.getByText("37 of 43 parts have a 3D model")).toBeTruthy();
    expect(screen.getByText("2 without a body")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /STEP/ }));
    const link = screen.getByRole("link", { name: "Download board_3d.core.step" });
    expect(link.getAttribute("href")).toBe("/api/projects/p/artifacts/board_3d.core.step");
    expect(link.getAttribute("download")).toBe("board_3d.core.step");
    expect(screen.getByText("The footprint names no 3D model.")).toBeTruthy();
    expect(screen.getByText("MAX-M10M-20B.stp")).toBeTruthy();
    expect(screen.getByText(/10 footprints have no body to show/)).toBeTruthy();
  });

  it("says why when nothing was exported, and is absent on a review from before it", () => {
    serve({});
    const { container, rerender } = render(
      <ModelsCard models={{ skipped: true, reason: "kicad-cli not found" }} projectId="p" board={null} />,
    );
    expect(screen.getByText("not exported")).toBeTruthy();
    expect(screen.getByText("kicad-cli not found")).toBeTruthy();
    rerender(<ModelsCard models={undefined} projectId="p" board={null} />);
    expect(container.textContent).toBe("");
  });
});

describe("artifactName", () => {
  it("puts the board in the filename at top level and in the folder below it", () => {
    expect(artifactName("drc_report.json", null)).toBe("drc_report.json");
    expect(artifactName("drc_report.json", "core")).toBe("drc_report.core.json");
    expect(artifactName("review/spice.json", null)).toBe("review/spice.json");
    expect(artifactName("review/spice.json", "core")).toBe("review.core/spice.json");
  });
});

describe("RoutingCard", () => {
  const ctx = { projectId: "p", board: "core" };

  it("goes by the open connections, not by the router having finished", async () => {
    serve({
      "autoroute_report.core.json": {
        ok: true, attempted: true, unrouted: 185, kept_attempt: 1,
        attempts: [{ unrouted: 190, search: {} }, { unrouted: 185, search: { max_ripup: 6 }, protected: true }],
        steps: ["route.py --nets RF"], log: "last lines",
      },
    });
    render(<RoutingCard {...ctx} autoroute={{ ok: true, attempted: true, unrouted: 185, segments: 4788, router: "kicad-routing-tools" }} />);
    const head = screen.getByRole("button", { name: /Autoroute/ });
    expect(head.textContent).toContain("185 not routed");
    expect(head.closest(".check-card")?.className).toContain("fail");
    await userEvent.click(head);
    expect(screen.getByText(/185 connections are still open/)).toBeTruthy();
    expect(await screen.findByText("max_ripup=6 · critical nets locked first")).toBeTruthy();
    expect(screen.getByText("kept")).toBeTruthy();
    expect(screen.getByText("The 1 routing steps that ran, in order")).toBeTruthy();
  });

  it("marks no row as kept when the kept attempt has none", async () => {
    // Counted from zero over the planned attempts; a stopped one has no row.
    serve({ "autoroute_report.core.json": { ok: true, attempted: true, unrouted: 0, kept_attempt: 2,
      attempts: [{ unrouted: 3 }, { unrouted: 3 }] } });
    render(<RoutingCard {...ctx} autoroute={{ ok: true, attempted: true, unrouted: 0 }} />);
    await userEvent.click(screen.getByRole("button", { name: /Autoroute/ }));
    expect(await screen.findByText(/The board is from planned attempt 3\./)).toBeTruthy();
    expect(screen.queryByText("kept")).toBeNull();
  });

  it("says fully routed at zero, not run when it was not attempted, and not counted when there is no count", () => {
    const { rerender } = render(<RoutingCard {...ctx} autoroute={{ ok: true, attempted: true, unrouted: 0 }} />);
    expect(screen.getByRole("button", { name: /Autoroute/ }).textContent).toContain("fully routed");
    rerender(<RoutingCard {...ctx} autoroute={{ ok: false, attempted: false, reason: "no router installed" }} />);
    const head = screen.getByRole("button", { name: /Autoroute/ });
    expect(head.textContent).toContain("not run");
    expect(head.textContent).toContain("no router installed");
    rerender(<RoutingCard {...ctx} autoroute={{ ok: true, attempted: true, unrouted: null }} />);
    expect(screen.getByRole("button", { name: /Autoroute/ }).closest(".check-card")?.className).toContain("fail");
    expect(screen.getByRole("button", { name: /Autoroute/ }).textContent).toContain("not counted");
  });

  it("shows nothing when the review carries no routing record", () => {
    const { container } = render(<RoutingCard {...ctx} autoroute={undefined} />);
    expect(container.textContent).toBe("");
  });
});

describe("BuiltFromCard", () => {
  it("lists where the libraries came from, at which commit, and what cannot be trusted", async () => {
    serve({
      "emitter_report.json": {
        pwr_flag_nets: ["GND"],
        lib_tables: {
          symbols: ["Device", "power"], footprints: ["Capacitor_SMD"], unresolved: [],
          conflicts: [{ kind: "footprints", lib: "Package_LGA", items: ["LGA-8"],
            candidates: ["/app/data/modules/vendor/Package_LGA.pretty", "/app/kicad-footprints/Package_LGA.pretty"] }],
        },
        library_provenance: [
          { root: "/app/data/projects/collar/libraries/symbols", used_for: ["symbols"],
            git: { commit: "bf5d641e572ea578e02a", dirty: true, changed_files: 2 } },
          { root: "/app/kicad-symbols", used_for: ["symbols"], git: null, reason: "not a git checkout here" },
        ],
      },
    });
    render(<BuiltFromCard projectId="p" board={null} />);
    const head = await screen.findByRole("button", { name: /Libraries/ });
    expect(head.textContent).toContain("1 with uncommitted changes");
    expect(head.textContent).toContain("2 symbol and 1 footprint libraries, from 2 places");
    await userEvent.click(head);
    expect(screen.getByText("this project: libraries/symbols")).toBeTruthy();
    expect(screen.getByText("bf5d641e57")).toBeTruthy();
    expect(screen.getByText(/2 uncommitted change\(s\): the commit does not describe what was used/)).toBeTruthy();
    expect(screen.getByText("not a git checkout here")).toBeTruthy();
    expect(screen.getByText("not recorded")).toBeTruthy();
    expect(screen.getByText(/1 library name found in more than\s+one place/)).toBeTruthy();
  });

  it("fails when a library was not found, and is absent when the board has no emitter report", async () => {
    serve({ "emitter_report.json": { lib_tables: { symbols: [], footprints: [], unresolved: [{ lib: "Seeed" }] }, library_provenance: [] } });
    const { unmount } = render(<BuiltFromCard projectId="p" board={null} />);
    const head = await screen.findByRole("button", { name: /Libraries/ });
    expect(head.closest(".check-card")?.className).toContain("fail");
    expect(head.textContent).toContain("1 library not found");
    unmount();
    serve({});
    const { container } = render(<BuiltFromCard projectId="p" board={null} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container.textContent).toBe("");
  });

  it("names a library root the way a person would", () => {
    expect(rootLabel("/app/data/projects/collar/modules/er14505-power")).toBe("this project: modules/er14505-power");
    expect(rootLabel("/app/data/modules/vendor")).toBe("shared library: vendor");
    expect(rootLabel("/app/kicad-footprints")).toBe("KiCad stock footprints");
    expect(rootLabel("/somewhere/else")).toBe("/somewhere/else");
  });
});
