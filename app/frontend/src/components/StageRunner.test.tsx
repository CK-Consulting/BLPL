import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StageRunner } from "./StageRunner";

describe("the pipeline runner's controls", () => {
  it("names its stage pickers, which had only a detached label beside them", async () => {
    render(<StageRunner projectId="p" board={null} onFinished={() => {}} />);
    expect(screen.getByRole("combobox", { name: "Stage" })).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Pipeline" }));
    expect(screen.getByRole("combobox", { name: "From stage" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "To stage" })).toBeTruthy();
  });

  it("says which stages a pipeline run covers before it is started", async () => {
    render(<StageRunner projectId="p" board={null} onFinished={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Pipeline" }));
    const run = screen.getByRole("button", { name: "Run pipeline" });
    expect(run.getAttribute("title")).toBe("Run stage0 to stage8");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "From stage" }), "stage5");
    expect(run.getAttribute("title")).toBe("Run stage5 to stage8");
  });
});

import { afterEach, vi } from "vitest";
import { fireEvent, waitFor } from "@testing-library/react";

/**
 * `blpl run` has flags that change what its stages do, and the app passed none
 * of them: re-resolving the BOM or skipping the simulations needed a shell.
 */
describe("the review panel", () => {
  it("says a panel run also asks each reviewer the design rules, and what that takes", async () => {
    render(<StageRunner projectId="p" board={null} onFinished={() => {}} />);
    const mode = screen.getByRole("button", { name: "Review panel" });
    expect(mode.getAttribute("title")).toContain("then answers the design rules");
    await userEvent.click(mode);
    const said = screen.getByText(/Each reviewer that answers is then asked every design rule/);
    // The second question is the larger one, and is what a quota is spent on.
    expect(said.textContent).toContain("the rules and the design documents whole");
    expect(said.textContent).toContain("A reviewer whose context window is too small for them is not asked");
  });
});

describe("options for one pipeline run", () => {
  const OPTIONS = [
    { id: "stage0_llm", stages: ["stage0", "stage1", "stage4", "stage5"], label: "Use a model's reading of the design", help: "Stage 0 also reads the markdown with a model.", hint: "Uses model quota.", group: "stage0" },
    { id: "stage0_both", stages: ["stage0", "stage1", "stage4", "stage5"], label: "Use a model's reading, and compare", help: "And reports where they disagree.", hint: "", group: "stage0" },
    { id: "full", stages: ["stage1"], label: "Re-resolve every part", help: "Stage 1 looks up every BOM row again.", hint: "This discards corrections made by hand.", group: "" },
    { id: "no_spice", stages: ["stage8"], label: "Skip the simulations", help: "Stage 8 does not simulate.", hint: "", group: "" },
  ];

  function stub() {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes("/api/pipeline/options")) {
        return new Response(JSON.stringify(OPTIONS), { status: 200, headers: { "content-type": "application/json" } });
      }
      if (init?.method === "POST") calls.push(String(url));
      return new Response("", { status: 400 });
    }));
    return calls;
  }

  afterEach(() => vi.unstubAllGlobals());

  async function pipeline() {
    render(<StageRunner projectId="p" board={null} onFinished={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Pipeline" }));
    await waitFor(() => expect(screen.getByText("Options for this run")).toBeTruthy());
  }

  it("says what each does, and a hint on when to use it", async () => {
    stub();
    await pipeline();
    expect(screen.getByText("Stage 1 looks up every BOM row again.")).toBeTruthy();
    expect(screen.getByText("This discards corrections made by hand.")).toBeTruthy();
    expect(screen.getByText(/none set: the default run/)).toBeTruthy();
  });

  it("offers only what the range reaches", async () => {
    stub();
    await pipeline();
    expect(screen.getByLabelText(/Re-resolve every part/)).toBeTruthy();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "From stage" }), "stage6");
    expect(screen.queryByLabelText(/Re-resolve every part/)).toBeNull();
    expect(screen.getByLabelText(/Skip the simulations/)).toBeTruthy();
  });

  it("sends the ticked options with the run, and not one the range no longer reaches", async () => {
    const calls = stub();
    await pipeline();
    fireEvent.click(screen.getByLabelText(/Re-resolve every part/));
    fireEvent.click(screen.getByLabelText(/Skip the simulations/));
    expect(screen.getByText(/re-resolve every part; skip the simulations/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Run pipeline" }));
    await waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0]).toContain("option=full");
    expect(calls[0]).toContain("option=no_spice");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "From stage" }), "stage6");
    await userEvent.click(screen.getByRole("button", { name: "Run pipeline" }));
    await waitFor(() => expect(calls.length).toBe(2));
    expect(calls[1]).not.toContain("option=full");
    expect(calls[1]).toContain("option=no_spice");
  });

  it("unticks the other of a pair that contradict each other", async () => {
    stub();
    await pipeline();
    const llm = screen.getByLabelText(/Use a model's reading of the design/) as HTMLInputElement;
    const both = screen.getByLabelText(/Use a model's reading, and compare/) as HTMLInputElement;
    fireEvent.click(llm);
    fireEvent.click(both);
    expect(both.checked).toBe(true);
    expect(llm.checked).toBe(false);
  });
});
