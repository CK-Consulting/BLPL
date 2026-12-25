import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BuiltLine, PanelLine, RulesLine, SourceLine, type RunRef } from "./ReportRuns";

const run = (run_id: string, started: string | null, kind: string | null = "pipeline stage0→stage8"): RunRef =>
  ({ run_id, started, kind, status: "done", source: "app" });
const A = run("run_a", "2026-12-24T16:00:12+00:00");
const B = run("run_b", "2026-12-25T05:13:12+00:00");

const text = (el: JSX.Element) => render(el).container.textContent ?? "";

describe("which run a part of the Reports tab is from", () => {
  it("writes a run's time the way the run list writes it", () => {
    expect(text(<BuiltLine built={B} />)).toContain("Board built by the run of 2026-12-25_051312Z (pipeline stage0→stage8).");
    // A run that has not finished is building, not built.
    expect(text(<BuiltLine built={{ ...B, status: "running" }} />)).toContain("Board being built by the run of");
    expect(text(<BuiltLine built={null} />)).toBe("");
  });

  it("names a report's run, or the file's own time when no run left it", () => {
    const redo = "Run Stage 7 again.";
    expect(text(<SourceLine what="Checks (Stage 7)" redo={redo}
      source={{ present: true, modified: "2026-12-25T05:18:00Z", run: B, behind: null }} />))
      .toBe("Checks (Stage 7): from the run of 2026-12-25_051312Z (pipeline stage0→stage8).");
    expect(text(<SourceLine what="Checks (Stage 7)" redo={redo}
      source={{ present: true, modified: "2026-12-25T05:18:00Z", run: null, behind: null }} />))
      .toBe("Checks (Stage 7): written 2026-12-25_051800Z, by no recorded run.");
    // No file, no line: the cards below already say there is nothing yet.
    expect(text(<SourceLine what="Checks (Stage 7)" redo={redo}
      source={{ present: false, modified: null, run: null, behind: null }} />)).toBe("");
    expect(text(<SourceLine what="Checks (Stage 7)" redo={redo} source={undefined} />)).toBe("");
  });

  it("raises a report the rebuilt board has left behind to an alert, with what to do", () => {
    const { container, getByRole } = render(
      <SourceLine what="Checks (Stage 7)" redo="Run Stage 7 again."
        source={{ present: true, modified: "2026-12-24T16:05:00Z", run: A, behind: B }} />);
    expect(getByRole("alert")).toBeTruthy();
    expect(container.textContent).toBe(
      "Checks (Stage 7): from the run of 2026-12-24_160012Z (pipeline stage0→stage8). " +
      "The board was rebuilt by the run of 2026-12-25_051312Z (pipeline stage0→stage8), " +
      "which this has not seen. Run Stage 7 again.");
  });

  it("says of a panel report from before panel runs were recorded only when it was written", () => {
    const line = text(<PanelLine panel={{ present: true, modified: "2026-12-24T16:22:10Z",
      generated_at: "2026-12-24T16:22:10Z", run: null, read: A, behind: null }} />);
    expect(line).toContain("Panel report written 2026-12-24_162210Z, by no recorded run.");
    expect(line).toContain("It read the reports left by the run of 2026-12-24_160012Z");
    expect(text(<PanelLine panel={{ present: true, modified: "2026-12-24T16:22:10Z", generated_at: null,
      run: run("run_p", "2026-12-24T16:21:03+00:00", "review-panel"), read: null, behind: null }} />))
      .toBe("Panel: the run of 2026-12-24_162103Z (review-panel). No recorded run wrote the reports it read.");
  });

  it("shows a rules review's date as written, and a run with no known time by its id", () => {
    expect(text(<RulesLine built={B}
      rules={{ present: true, reviewed_at: "2026-12-23", run: null, behind: null, uncertain: false }} />))
      .toBe("Reviewed 2026-12-23. The review does not say which run's board it read.");
    expect(text(<RulesLine built={B}
      rules={{ present: true, reviewed_at: null, run: run("run_gone", null, null), behind: null, uncertain: false }} />))
      .toBe("Reviewed at a time the review does not record against the board from the run of run_gone.");
    expect(text(<RulesLine built={B} rules={{ present: false, reviewed_at: null, run: null, behind: null, uncertain: false }} />)).toBe("");
  });
});
