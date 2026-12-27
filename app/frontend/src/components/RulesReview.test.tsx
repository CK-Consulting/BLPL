import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { proofFile, RulesReview, type RulesReviewData } from "./RulesReview";

const rules = [
  { id: "P6", title: "ESD on every external line and touchable metal", skill: "protection-circuits", blocking: false },
  { id: "P5", title: "Overcurrent: a fuse or resettable fuse on every supply", skill: "protection-circuits", blocking: true },
  { id: "D-SLEEP", title: "A sleep and quiescent current budget", skill: "hardware-design", blocking: false },
];

function serve(data: RulesReviewData | null) {
  globalThis.fetch = vi.fn(async () => ({
    ok: data !== null,
    status: data !== null ? 200 : 500,
    statusText: "x",
    headers: new Headers({ "content-type": "application/json" }),
    json: async () => data ?? { detail: "boom" },
    text: async () => JSON.stringify(data ?? { detail: "boom" }),
  })) as unknown as typeof fetch;
}

const counts = (c: Partial<Record<string, number>>) =>
  ({ pass: 0, gap: 0, not_recorded: 0, not_applicable: 0, cannot_check: 0, ...c }) as never;

const single: RulesReviewData = {
  state: "ok",
  path: "design-notes/rules-review.json",
  rules,
  review: {
    project: "collar",
    commit: "7b10f28",
    reviewed_at: "2026-12-04",
    boards: ["single"],
    rules: [
      { id: "P6", board: null, status: "gap", finding: "There is no ESD part in the BOM.",
        proof: ["board.md:86-141 (no ESD row)", "BOM row D3"], action: "Add a TVS at J_DBG.", components: ["J_DBG"] },
      { id: "P5", board: null, status: "gap", finding: "Nothing limits the cell's current.",
        proof: ["board.md:91"], action: "Add a PTC after BT_POS." },
      { id: "D-SLEEP", board: null, status: "pass", finding: "The budget is in the power note.", proof: ["power/power.md:12"] },
      { id: "Z-NEW", board: null, status: "gap", finding: "From a newer BLPL." },
    ],
    questions: ["Who changes the cell?"],
  },
  summary: { counts: counts({ gap: 3, pass: 1 }), rows: 4, blocking_open: [{ id: "P5", board: null, status: "gap" }] },
  problems: ["Z-NEW: not a rule this version of BLPL knows."],
};

describe("RulesReview", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("says how to get a review when the project has none", async () => {
    serve({ state: "missing", path: "design-notes/rules-review.json", rules });
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText(/No design rules review yet/)).toBeTruthy();
    expect(screen.getByText("design-notes/rules-review.json")).toBeTruthy();
  });

  it("shows a file it cannot read as broken, with why, not as no review", async () => {
    serve({ state: "invalid", path: "design-notes/rules-review.json", rules, error: "'fine' is not one of ['pass', 'gap']" });
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText(/cannot be read as a rules review/)).toBeTruthy();
    expect(screen.getByText(/'fine' is not one of/)).toBeTruthy();
    expect(screen.queryByText(/No design rules review yet/)).toBeNull();
  });

  it("says which run's board the review read, above the verdicts, and when the board was rebuilt since", async () => {
    serve(single);
    const run = { run_id: "run_a", started: "2026-12-24T16:00:12+00:00", kind: "pipeline stage0→stage8",
                  status: "done", source: "app" };
    const later = { ...run, run_id: "run_b", started: "2026-12-25T05:13:12+00:00" };
    const { rerender } = render(
      <RulesReview projectId="p" board={null} reloadToken={0} built={run}
        source={{ present: true, reviewed_at: "2026-12-24T17:05:00Z", run, behind: null, uncertain: false }} />,
    );
    const line = await screen.findByText(/against the board from/);
    // The same stamp the run list shows, so the run can be found there.
    expect(line.textContent).toContain("Reviewed 2026-12-24_170500Z against the board from the run of 2026-12-24_160012Z");
    expect(line.getAttribute("role")).toBeNull();

    rerender(
      <RulesReview projectId="p" board={null} reloadToken={0} built={later}
        source={{ present: true, reviewed_at: "2026-12-24T17:05:00Z", run, behind: later, uncertain: false }} />,
    );
    const stale = (await screen.findAllByRole("alert")).find((a) => /rebuilt/.test(a.textContent ?? ""));
    expect(stale?.textContent).toContain("The board was rebuilt by the run of 2026-12-25_051312Z");
    expect(stale?.textContent).toContain("describes the earlier board until it is redone");
  });

  it("says so when a review records a date and no time on the day of the newest build", async () => {
    serve(single);
    const built = { run_id: "run_b", started: "2026-12-04T09:00:00+00:00", kind: "pipeline stage0→stage8",
                    status: "done", source: "app" };
    render(
      <RulesReview projectId="p" board={null} reloadToken={0} built={built}
        source={{ present: true, reviewed_at: "2026-12-04", run: null, behind: null, uncertain: true }} />,
    );
    const line = (await screen.findAllByRole("alert")).find((a) => /records no time/.test(a.textContent ?? ""));
    expect(line?.textContent).toContain("Reviewed 2026-12-04. The review does not say which run's board it read.");
    expect(line?.textContent).toContain("last built by the run of 2026-12-04_090000Z");
  });

  it("says the review could not be loaded when the request fails", async () => {
    serve(null);
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
  });

  it("puts the open blocking rules first, by id and title", async () => {
    serve(single);
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    const banner = await screen.findByRole("alert");
    expect(banner.textContent).toContain("1 blocking rule is open.");
    expect(banner.textContent).toContain("P5 Overcurrent: a fuse or resettable fuse on every supply: gap");
    expect(screen.getByText(/at commit/).textContent).toContain("read the project at commit 7b10f28");
    expect(screen.getByText("2 gap")).toBeTruthy();   // the unknown rule's row is counted apart
    expect(screen.getByText("1 pass")).toBeTruthy();
  });

  it("says of each status what the review skill means by it", async () => {
    // The skill's words: a gap is hardware, and a decision nobody wrote down
    // is "not recorded". The hint said a gap was a missing decision as well,
    // and the two could not be told apart from the page.
    const row = (id: string, status: string) => ({ id, board: null, status, finding: "x", proof: ["board.md:1"], action: "y" });
    serve({
      ...single,
      review: { ...single.review!, rules: [row("P6", "gap"), row("P5", "not_recorded"), row("D-SLEEP", "cannot_check")] as never },
      summary: { counts: counts({ gap: 1, not_recorded: 1, cannot_check: 1 }), rows: 3, blocking_open: [] },
      problems: [],
    });
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    expect((await screen.findByText("1 gap")).getAttribute("title"))
      .toBe("The hardware is wrong or missing: something on the board has to change.");
    expect(screen.getByText("1 not recorded").getAttribute("title"))
      .toBe("The rule asks for something written down, and nobody has written it. Nothing is known to be wrong.");
    expect(screen.getByText("1 could not check").getAttribute("title"))
      .toBe("The review could not inspect something it was expected to inspect.");
  });

  it("does not say no blocking rule is open of a review that did not judge one", async () => {
    serve({ ...single, review: { ...single.review, rules: [single.review.rules[0], single.review.rules[2]] },
      summary: { counts: counts({ gap: 1, pass: 1 }), rows: 2, blocking_open: [] }, problems: [] });
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    const banner = await screen.findByRole("alert");
    expect(banner.textContent).toContain("The review is incomplete.");
    expect(banner.textContent).toContain("P5 Overcurrent");
    expect(screen.queryByText(/No blocking rule is open/)).toBeNull();
  });

  it("opens a rule to its finding, what to change, and proof that opens the file it names", async () => {
    serve(single);
    const onOpenFile = vi.fn();
    render(<RulesReview projectId="p" board={null} reloadToken={0} onOpenFile={onOpenFile} />);
    await userEvent.click(await screen.findByRole("button", { name: /P6/ }));
    expect(screen.getByText("There is no ESD part in the BOM.")).toBeTruthy();
    expect(screen.getByText("Add a TVS at J_DBG.")).toBeTruthy();
    expect(screen.getByText("Parts: J_DBG")).toBeTruthy();
    expect(screen.getByText("BOM row D3")).toBeTruthy();
    const links = screen.getAllByRole("button", { name: "open board.md" });
    expect(links).toHaveLength(1);   // the BOM row names no file
    await userEvent.click(links[0]);
    expect(onOpenFile).toHaveBeenCalledWith("board.md");
    await userEvent.click(screen.getByRole("button", { name: "read it as a document" }));
    expect(onOpenFile).toHaveBeenCalledWith("design-notes/rules-review.md");
  });

  it("names a rule it does not know and keeps the file's problems and the questions within reach", async () => {
    serve(single);
    render(<RulesReview projectId="p" board={null} reloadToken={0} />);
    expect((await screen.findByText(/does not know and are not shown/)).textContent).toContain("Z-NEW");
    expect(screen.getByText("Questions for the designer (1)")).toBeTruthy();
    expect(screen.getByText("Who changes the cell?")).toBeTruthy();
    expect(screen.getByText(/The review file has 1 problem as\s+a record/)).toBeTruthy();
  });

  it("on several boards shows the active board's rows and the project-wide ones, and only its blocking rules", async () => {
    const multi: RulesReviewData = {
      ...single,
      review: {
        ...single.review,
        boards: ["core", "sb-ant"],
        rules: [
          { id: "P5", board: "core", status: "gap", finding: "Core has no fuse.", action: "Add F1." },
          { id: "P5", board: "sb-ant", status: "pass", finding: "Fed from core.", proof: ["sb-ant/board.md:3"] },
          { id: "D-SLEEP", board: null, status: "not_recorded", finding: "No budget anywhere." },
        ],
      },
      summary: { counts: counts({ gap: 1, pass: 1, not_recorded: 1 }), rows: 3, blocking_open: [{ id: "P5", board: "core", status: "gap" }] },
      problems: [],
    };
    serve(multi);
    const { rerender } = render(<RulesReview projectId="p" board="sb-ant" reloadToken={0} />);
    expect(await screen.findByText("No blocking rule is open for sb-ant.")).toBeTruthy();
    expect(screen.getByRole("button", { name: /P5.*sb-ant.*pass/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /P5.*core/ })).toBeNull();
    expect(screen.getByRole("button", { name: /D-SLEEP.*whole project.*not recorded/ })).toBeTruthy();

    rerender(<RulesReview projectId="p" board="core" reloadToken={0} />);
    expect((await screen.findByRole("alert")).textContent).toContain("P5");
  });
});

describe("proofFile", () => {
  it("finds the file a proof names and nothing where it names none", () => {
    expect(proofFile("board.md:91")).toBe("board.md");
    expect(proofFile("board.md:86-141 (no ESD/TVS row)")).toBe("board.md");
    expect(proofFile("design-notes/nfc-antenna.md")).toBe("design-notes/nfc-antenna.md");
    expect(proofFile("project.yaml: placement.hints.J1")).toBeNull();
    expect(proofFile("project.yaml:14")).toBe("project.yaml");
    expect(proofFile("BOM row D3")).toBeNull();
    expect(proofFile(".pipeline/hdm.yaml:12")).toBeNull();   // generated; the file route refuses it
    expect(proofFile("kicad/board.kicad_pcb (parsed)")).toBeNull();
  });
});
