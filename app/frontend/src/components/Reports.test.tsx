import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Reports } from "./Reports";

function serve(files: Record<string, unknown>, runs: unknown = null) {
  globalThis.fetch = vi.fn(async (url: string) => {
    const name = url.split("/artifacts/")[1];
    const body = url.endsWith("/rules-review")
      ? { state: "missing", path: "design-notes/rules-review.json", rules: [] }
      : url.includes("/report-runs")
        ? runs
        : name !== undefined && name in files
          ? files[name]
          : null;
    return {
      ok: body !== null,
      status: body !== null ? 200 : 404,
      statusText: "x",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => body ?? { detail: "no artifact" },
      text: async () => JSON.stringify(body ?? { detail: "no artifact" }),
    };
  }) as unknown as typeof fetch;
}

const run = (run_id: string, started: string, kind = "pipeline stage0→stage8") =>
  ({ run_id, started, kind, status: "done", source: "app" });

describe("Reports", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("names the run each part is from, and says which parts the rebuilt board has left behind", async () => {
    const first = run("run_a", "2026-12-24T16:00:12+00:00");
    const second = run("run_b", "2026-12-25T05:13:12+00:00");
    const panelRun = run("run_p", "2026-12-24T16:21:03+00:00", "review-panel");
    serve(
      {
        // On a named board the files carry the board in their names.
        "review_report.core.json": { ok: true, skipped: false,
          summary: { emitter: 0, design: 0, expected: 0, placeholders: 0 } },
        "review_panel.core.json": {
          skipped: false, generated_at: "2026-12-24T16:22:10Z",
          panel: [{ endpoint: "a", model_id: "m1", findings: 1, error: "" }],
          summary: { panelists: 1, answered: 1, failed: 0, findings: 1, agreed: 0, single_source: 1, errors: 0 },
          findings: [{ rule_id: "x", severity: "warning", summary: "U1 has no decoupling",
                       sources: ["a"], agreement: "1 of 1", single_source: true }],
        },
      },
      {
        built: second,
        checks: { present: true, modified: "2026-12-25T05:18:00Z", run: second, behind: null },
        review: { present: true, modified: "2026-12-25T05:19:00Z", run: second, behind: null },
        panel: { present: true, modified: "2026-12-24T16:22:10Z", generated_at: "2026-12-24T16:22:10Z",
                 run: panelRun, read: first, behind: second },
        rules: { present: false, reviewed_at: null, run: null, behind: null, uncertain: false },
      },
    );
    render(<Reports projectId="p" board="core" reloadToken={0} />);
    const built = await screen.findByText(/Each part below says which run it is from/);
    expect(built.textContent).toContain("Board built by the run of 2026-12-25_051312Z (pipeline stage0→stage8)");
    expect((globalThis.fetch as unknown as { mock: { calls: string[][] } }).mock.calls
      .some(([url]) => url.endsWith("/api/projects/p/report-runs?board=core"))).toBe(true);
    // Current parts say so quietly.
    const checks = screen.getByText("Checks (Stage 7):").parentElement!;
    expect(checks.textContent).toBe("Checks (Stage 7): from the run of 2026-12-25_051312Z (pipeline stage0→stage8).");
    expect(checks.getAttribute("role")).toBeNull();
    // The panel sat before the rebuild: its findings are about the earlier board.
    const stale = await screen.findByRole("alert");
    expect(stale.textContent).toContain("Panel: the run of 2026-12-24_162103Z (review-panel).");
    expect(stale.textContent).toContain("It read the reports left by the run of 2026-12-24_160012Z");
    expect(stale.textContent).toContain("rebuilt or reviewed again by the run of 2026-12-25_051312Z");
  });

  it("shows the panel's answers to the design rules above the written review, from the board's own file", async () => {
    const panelRun = run("run_p", "2027-01-02T03:00:00+00:00", "review-panel");
    serve(
      {
        "rules_panel.core.json": {
          report: "rules_panel", generated_at: "2027-01-02T03:04:05Z", board: "core", skipped: false,
          panel: [{ endpoint: "a", model_id: "a/m", asked: true, not_asked: "", answered: 1, unread: 0, error: "" }],
          rules: [{ id: "P1", title: "Watchdog and brownout", skill: "protection-circuits", blocking: false,
                    status: "pass", differ: false,
                    answers: [{ endpoint: "a", model_id: "a/m", status: "pass", finding: "The watchdog runs.",
                                proof: ["board.md:3"], action: "", components: [] }] }],
          summary: { panelists: 1, asked: 1, answered: 1,
                     counts: { pass: 1, gap: 0, not_recorded: 0, not_applicable: 0, cannot_check: 0 },
                     unanswered: 0, differ: 0, blocking_open: [] },
          problems: [],
          shown: { rules: [], documents: ["board.md"], artifacts: [], missing: [], left_out: [] },
          needs_tokens: 40000,
        },
      },
      {
        built: null,
        checks: { present: false, modified: null, run: null, behind: null },
        review: { present: false, modified: null, run: null, behind: null },
        panel: { present: false, modified: null, generated_at: null, run: null, read: null, behind: null },
        rules: { present: false, reviewed_at: null, run: null, behind: null, uncertain: false },
        rules_panel: { present: true, modified: "2027-01-02T03:04:05Z", generated_at: "2027-01-02T03:04:05Z",
                       run: panelRun, read: null, behind: null },
      },
    );
    render(<Reports projectId="p" board="core" reloadToken={0} />);
    const heading = await screen.findByText("Answered by the review panel: 1 of 1 reviewers");
    expect(heading.closest(".rules-review")).not.toBeNull();
    expect(await screen.findByText(/Asked in/)).toBeTruthy();
    // The written review is a separate record, under its own heading, after it.
    const written = await screen.findByText("The written review");
    expect(heading.compareDocumentPosition(written) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText(/No design rules review yet/)).toBeTruthy();
  });

  it("says who rated a finding what when the reviewers that agree on it rated it differently", async () => {
    serve({
      "review_panel.json": {
        skipped: false, generated_at: "2027-01-02T03:10:00Z",
        panel: [{ endpoint: "a", model_id: "a/m1", findings: 2, error: "" },
                { endpoint: "b", model_id: "b/m2", findings: 1, error: "" }],
        summary: { panelists: 2, answered: 2, failed: 0, findings: 2, agreed: 1, single_source: 1, errors: 1 },
        findings: [
          // Listed at the worst of the two ratings; the panel says whose each was.
          { rule_id: "clearance-relaxed", severity: "error", summary: "hole clearance was relaxed",
            sources: ["a/m1", "b/m2"], agreement: "2/2", single_source: false,
            rated: { "a/m1": "warning", "b/m2": "error" } },
          { rule_id: "no-decoupling", severity: "warning", summary: "U1 has no decoupling",
            sources: ["a/m1"], agreement: "1/2", single_source: true },
        ],
      },
    });
    render(<Reports projectId="p" board={null} reloadToken={0} />);
    const both = (await screen.findByText("hole clearance was relaxed")).closest("li")!;
    expect(both.textContent).toContain("rated warning by a/m1, error by b/m2");
    const one = screen.getByText("U1 has no decoupling").closest("li")!;
    expect(one.textContent).not.toContain("rated");
  });

  it("shows the parts without a run when the run list cannot be had", async () => {
    serve({ "review_report.json": { ok: true, skipped: false,
      summary: { emitter: 0, design: 0, expected: 0, placeholders: 0 } } });
    render(<Reports projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText("No blockers.")).toBeTruthy();
    expect(screen.queryByText(/the run of/)).toBeNull();
  });

  it("shows what the project accepted with the reason for each, and why an expected finding is expected", async () => {
    serve({
      "review_report.json": {
        ok: true, skipped: false,
        summary: { emitter: 0, design: 0, expected: 1, placeholders: 0 },
        accepted: [
          { rule_id: "PM-002", severity: "error", summary: "BT_NEG is -1.29mm from board edge",
            accepted_reason: "The contacts sit at the board's ends by the enclosure's design." },
          { rule_id: "placed_off_board", severity: "error", summary: "1 part sits outside the outline" },
        ],
        expected: [{ rule_id: "lib_footprint_mismatch", count: 4 }],
        expected_reasons: { lib_footprint_mismatch: "BLPL edits pad nets after placing the footprint." },
        autoroute: { ok: true, attempted: true, unrouted: 0 },
      },
    });
    render(<Reports projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText("Accepted by the project (2)")).toBeTruthy();
    expect(screen.getByText("BLPL edits pad nets after placing the footprint.")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Autoroute/ }).textContent).toContain("fully routed");
    await userEvent.click(screen.getByTitle(/Show each accepted finding/));
    expect(screen.getByText("BT_NEG is -1.29mm from board edge")).toBeTruthy();
    expect(screen.getByText(/Accepted because: The contacts sit at the board's ends/)).toBeTruthy();
    expect(screen.getByText("Accepted because: no reason recorded")).toBeTruthy();
  });
});
