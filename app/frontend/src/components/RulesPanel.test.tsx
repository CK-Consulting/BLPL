import userEvent from "@testing-library/user-event";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RulesPanel, type RulesPanelReport } from "./RulesPanel";

const counts = (c: Partial<Record<string, number>>) =>
  ({ pass: 0, gap: 0, not_recorded: 0, not_applicable: 0, cannot_check: 0, ...c }) as never;

const answer = (endpoint: string, status: string, extra: Record<string, unknown> = {}) => ({
  endpoint, model_id: `${endpoint}/m`, status, finding: `${endpoint} read the design.`,
  proof: [], action: "", components: [], ...extra,
}) as never;

// Two reviewers answered and a third, a small local model, was not asked.
const report: RulesPanelReport = {
  report: "rules_panel",
  generated_at: "2027-01-02T03:04:05Z",
  board: null,
  skipped: false,
  panel: [
    { endpoint: "hosted-a", model_id: "hosted-a/m", asked: true, not_asked: "", answered: 3, unread: 0, error: "" },
    { endpoint: "hosted-b", model_id: "hosted-b/m", asked: true, not_asked: "", answered: 3, unread: 0, error: "" },
    { endpoint: "local", model_id: "local/m", asked: false, answered: 0, unread: 0, error: "",
      not_asked: "the rules and the design documents need 110,000 tokens with room for the answer, and its window is 32,000" },
  ],
  rules: [
    { id: "P6", title: "ESD on every external line and touchable metal", skill: "protection-circuits",
      blocking: false, status: "pass", differ: false,
      answers: [answer("hosted-a", "pass", { proof: ["board.md:91", "BOM row D3"] }), answer("hosted-b", "pass")] },
    { id: "P5", title: "Overcurrent: a fuse or resettable fuse on every supply", skill: "protection-circuits",
      blocking: true, status: "gap", differ: true,
      answers: [
        answer("hosted-a", "pass", { finding: "F1 is a fuse at the cell.", proof: ["board.md:95"] }),
        answer("hosted-b", "gap", { finding: "Nothing shows F1 clears before the narrowest trace.",
                                    action: "Record the fusing check.", components: ["F1"] }),
      ] },
    { id: "D-SLEEP", title: "A sleep and quiescent current budget", skill: "hardware-design",
      blocking: false, status: "not_recorded", differ: false,
      answers: [answer("hosted-a", "not_recorded"), answer("hosted-b", "not_recorded")] },
  ],
  summary: {
    panelists: 3, asked: 2, answered: 2,
    counts: counts({ pass: 1, gap: 1, not_recorded: 1 }), unanswered: 0, differ: 1,
    blocking_open: [{ id: "P5", status: "gap" }],
  },
  problems: ["hosted-b: P6 says pass and cites no place it was read."],
  shown: {
    rules: ["protection-circuits", "hardware-design"],
    documents: ["board.md", "project.yaml"],
    artifacts: ["bom.json"],
    missing: ["nets.json"],
    left_out: [{ path: "design-notes/costs.md", why: "on the LLM-ignore list" }],
  },
  needs_tokens: 110000,
  trust_summary: "local was not asked the rules: its window is 32,000",
};

const run = (run_id: string, started: string, kind = "review-panel") =>
  ({ run_id, started, kind, status: "done", source: "app" });

describe("RulesPanel", () => {
  it("says how to have the rules answered when no panel has answered them", () => {
    render(<RulesPanel report="missing" />);
    expect(screen.getByText(/No review panel has answered the rules yet/)).toBeTruthy();
  });

  it("shows nothing while the answers are being fetched", () => {
    const { container } = render(<RulesPanel report={null} />);
    expect(container.textContent).toBe("");
  });

  it("says why nobody was asked, when nobody was", () => {
    render(<RulesPanel report={{ ...report, skipped: true, rules: [],
      reason: "the review panel did not sit: no pipeline artifacts to review" }} />);
    expect(screen.getByText(/The reviewers were not asked the rules: the review panel did not sit/)).toBeTruthy();
  });

  it("says a file it cannot read is broken, not that there are no answers", () => {
    render(<RulesPanel report={"<html>" as never} />);
    expect(screen.getByText(/cannot be read as a panel's answers/)).toBeTruthy();
    expect(screen.queryByText(/No review panel has answered/)).toBeNull();
  });

  it("says the same of a file with answers and none of the rest, and does not fall over", () => {
    const { rules, summary } = report;
    render(<RulesPanel report={{ rules, summary } as never} />);
    expect(screen.getByText(/cannot be read as a panel's answers/)).toBeTruthy();
  });

  it("keeps a file with a part missing or misshapen inside its own section", () => {
    // React reports what a boundary caught; that is the point of these cases.
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    const { needs_tokens: _, ...noSize } = report;
    const broken: unknown[] = [
      noSize,
      { ...report, rules: [null] },
      { ...report, panel: [null] },
      { ...report, shown: { ...report.shown, left_out: [null] } },
    ];
    for (const file of broken) {
      const { unmount } = render(
        <section>
          <RulesPanel report={file as never} />
          <p>The written review</p>
        </section>,
      );
      expect(screen.getByText(/cannot be read as a panel's answers/)).toBeTruthy();
      // What is beside it is still there.
      expect(screen.getByText("The written review")).toBeTruthy();
      unmount();
    }
    quiet.mockRestore();
  });

  it("keeps an answer that is not an answer inside the section when its rule is opened", async () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    const file = { ...report, rules: [{ ...report.rules[0], answers: [{ endpoint: "hosted-a" }] }] };
    render(
      <section>
        <RulesPanel report={file as never} />
        <p>The written review</p>
      </section>,
    );
    // Nothing is wrong with it until the answer is shown.
    await userEvent.click(screen.getByRole("button", { name: /P6/ }));
    expect(screen.getByText(/cannot be read as a panel's answers/)).toBeTruthy();
    expect(screen.getByText("The written review")).toBeTruthy();
    quiet.mockRestore();
  });

  it("shows the answers again once the file is one it can read", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    const { rerender } = render(<RulesPanel report={{ ...report, rules: [null] } as never} />);
    expect(screen.getByText(/cannot be read as a panel's answers/)).toBeTruthy();
    rerender(<RulesPanel report={report} />);
    expect(screen.getByText("Answered by the review panel: 2 of 3 reviewers")).toBeTruthy();
    expect(screen.queryByText(/cannot be read as a panel's answers/)).toBeNull();
    quiet.mockRestore();
  });

  it("names each reviewer with how many rules it answered, and why one was not asked", () => {
    render(<RulesPanel report={report} />);
    expect(screen.getByText("Answered by the review panel: 2 of 3 reviewers")).toBeTruthy();
    expect(screen.getByText("hosted-a/m · 3 of 3")).toBeTruthy();
    const local = screen.getByText("local/m · not asked");
    expect(local.getAttribute("title")).toContain("its window is 32,000");
    expect(screen.getByText("local was not asked the rules: its window is 32,000")).toBeTruthy();
  });

  it("says a blocking rule is open when any reviewer left it open", () => {
    render(<RulesPanel report={report} />);
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("1 blocking rule is open by the panel's answers");
    expect(alert.textContent).toContain("P5 Overcurrent: a fuse or resettable fuse on every supply: gap");
  });

  it("does not call the blocking rules settled when one of them has no answer", () => {
    const short = {
      ...report,
      rules: report.rules.map((r) => (r.id === "P5" ? { ...r, status: null, differ: false, answers: [] } : r)),
      summary: { ...report.summary, blocking_open: [], unanswered: 1 },
    };
    render(<RulesPanel report={short} />);
    expect(screen.getByRole("alert").textContent).toContain("No reviewer answered 1 blocking rule");
    expect(screen.queryByText(/No blocking rule is open/)).toBeNull();
  });

  it("says no blocking rule is open when every one was answered and closed", () => {
    const closed = {
      ...report,
      rules: report.rules.map((r) =>
        r.id === "P5" ? { ...r, status: "pass" as const, differ: false, answers: [r.answers[0]] } : r),
      summary: { ...report.summary, blocking_open: [], differ: 0 },
    };
    render(<RulesPanel report={closed} />);
    expect(screen.getByText("No blocking rule is open by the panel's answers.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("heads a rule by its least settled answer and marks where the reviewers differ", () => {
    render(<RulesPanel report={report} />);
    expect(screen.getByText("1 gap")).toBeTruthy();
    expect(screen.getByText("1 where reviewers differ")).toBeTruthy();
    const p5 = screen.getByRole("button", { name: /P5/ });
    expect(p5.textContent).toContain("reviewers differ");
    expect(p5.textContent).toContain("gap");
    expect(screen.getByRole("button", { name: /P6/ }).textContent).not.toContain("reviewers differ");
  });

  it("shows each reviewer's own answer under the rule, with its status", async () => {
    const onOpenFile = vi.fn();
    render(<RulesPanel report={report} onOpenFile={onOpenFile} />);
    expect(screen.queryByText("F1 is a fuse at the cell.")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /P5/ }));

    const a = screen.getByText("F1 is a fuse at the cell.").closest(".rule-answer") as HTMLElement;
    expect(within(a).getByText("hosted-a/m")).toBeTruthy();
    expect(within(a).getByText("pass")).toBeTruthy();
    const b = screen.getByText("Nothing shows F1 clears before the narrowest trace.").closest(".rule-answer") as HTMLElement;
    expect(within(b).getByText("gap")).toBeTruthy();
    expect(b.textContent).toContain("What to change: Record the fusing check.");
    expect(b.textContent).toContain("Parts: F1");

    // A place cited in a project file opens the file.
    await userEvent.click(within(a).getByRole("button", { name: "open board.md" }));
    expect(onOpenFile).toHaveBeenCalledWith("board.md");
  });

  it("names the run that asked, and says when the board has moved on since", () => {
    const own = run("run_p", "2027-01-02T03:00:00+00:00");
    const read = run("run_a", "2027-01-01T10:00:00+00:00", "pipeline stage0→stage8");
    const later = run("run_b", "2027-01-03T09:00:00+00:00", "pipeline stage0→stage8");
    const source = { present: true, modified: "2027-01-02T03:04:05Z", generated_at: "2027-01-02T03:04:05Z",
                     run: own, read, behind: null };
    const { rerender } = render(<RulesPanel report={{ ...report, summary: { ...report.summary, blocking_open: [] } }}
      source={source} />);
    const line = screen.getByText(/Asked in/).closest(".report-run") as HTMLElement;
    expect(line.textContent).toContain("Asked in the run of 2027-01-02_030000Z (review-panel).");
    expect(line.textContent).toContain("answered from the reports left by the run of 2027-01-01_100000Z");
    expect(line.getAttribute("role")).toBeNull();

    rerender(<RulesPanel report={{ ...report, summary: { ...report.summary, blocking_open: [] } }}
      source={{ ...source, behind: later }} />);
    const stale = screen.getByText(/Asked in/).closest(".report-run") as HTMLElement;
    expect(stale.getAttribute("role")).toBe("alert");
    expect(stale.textContent).toContain("rebuilt or reviewed again by the run of 2027-01-03_090000Z");
    expect(stale.textContent).toContain("run the panel again");
  });

  it("lists the answers that do not stand as answers, and what the reviewers were shown", async () => {
    render(<RulesPanel report={report} />);
    await userEvent.click(screen.getByText("1 answer does not stand as an answer"));
    expect(screen.getByText("hosted-b: P6 says pass and cites no place it was read.")).toBeTruthy();

    await userEvent.click(screen.getByText("What the reviewers were shown"));
    const shown = screen.getByText("What the reviewers were shown").closest("details") as HTMLElement;
    expect(shown.textContent).toContain("board.md, project.yaml");
    expect(shown.textContent).toContain("bom.json");
    expect(shown.textContent).toContain("Not there to show: nets.json");
    expect(shown.textContent).toContain("design-notes/costs.md (on the LLM-ignore list)");
    expect(shown.textContent).toContain("110,000 tokens");
  });
});
