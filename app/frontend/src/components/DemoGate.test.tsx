import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), locked: () => {} }));
vi.mock("../api", async (orig) => ({
  ...(await orig<typeof import("../api")>()),
  getJSON: api.get,
  postJSON: api.post,
  setLockedHandler: (fn: () => void) => {
    api.locked = fn;
  },
}));

import { DemoGate } from "./DemoGate";
import { viewShown } from "../demo";
import { NewProjectButton, ProjectSettings } from "./ProjectControls";
import { StageRunner } from "./StageRunner";
import { ReleasePanel } from "./ReleasePanel";
import { UserControl } from "./AuthGate";

const live = (minutes = 60) => ({
  active: true,
  project: "room-sensor-abcd1234",
  document: "room-sensor.md",
  expires_at: new Date(Date.now() + minutes * 60_000).toISOString(),
  minutes: 120,
});
const none = { active: false, project: null, document: "room-sensor.md", expires_at: null, minutes: 120 };

const gate = (onReady = vi.fn()) => {
  render(
    <DemoGate onReady={onReady}>
      <p>the workspace</p>
    </DemoGate>,
  );
  return onReady;
};

beforeEach(() => {
  localStorage.clear();
  api.get.mockReset();
  api.post.mockReset();
});
afterEach(() => vi.unstubAllEnvs());

describe("DemoGate", () => {
  it("makes no copy until someone asks for one, and says what the demo is not", async () => {
    api.get.mockResolvedValue(none);
    const onReady = gate();
    const start = await screen.findByRole("button", { name: "Start the demo" });
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByText(/deleted after 2 hours/)).toBeInTheDocument();
    expect(screen.getByText(/There is no AI model behind it/)).toBeInTheDocument();
    expect(screen.queryByText("the workspace")).toBeNull();

    api.post.mockResolvedValue(live());
    fireEvent.click(start);
    await screen.findByText("the workspace");
    expect(api.post).toHaveBeenCalledWith("/api/demo/session");
    expect(onReady).toHaveBeenCalledWith("room-sensor-abcd1234");
  });

  it("goes straight in when this browser already has a copy", async () => {
    api.get.mockResolvedValue(live());
    gate();
    await screen.findByText("the workspace");
    expect(screen.getByText(/The assistant is scripted/)).toBeInTheDocument();
    expect(localStorage.getItem("blpl.showChat")).toBe("1");
  });

  it("leaves the chat closed for someone who closed it", async () => {
    localStorage.setItem("blpl.showChat", "0");
    api.get.mockResolvedValue(live());
    gate();
    await screen.findByText("the workspace");
    expect(localStorage.getItem("blpl.showChat")).toBe("0");
  });

  it("shows why a copy could not be made", async () => {
    api.get.mockResolvedValue(none);
    api.post.mockRejectedValue(new Error("The demo is full right now."));
    gate();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The demo is full right now.");
    expect(screen.getByRole("button", { name: "Start the demo" })).toBeEnabled();
  });

  it("says the copy has ended when the server says so", async () => {
    api.get.mockResolvedValue(live());
    gate();
    await screen.findByText("the workspace");
    act(() => api.locked());
    expect(screen.getByRole("dialog", { name: "Demo ended" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start again" })).toBeInTheDocument();
  });

  it("says so by the clock too, for a page nobody is clicking on", async () => {
    api.get.mockResolvedValue(live(-1));
    gate();
    expect(await screen.findByRole("dialog", { name: "Demo ended" })).toBeInTheDocument();
  });

  it("asks before throwing the copy away", async () => {
    api.get.mockResolvedValue(live());
    // Refused, so the test does not have to follow the page load after it.
    api.post.mockRejectedValue(new Error("Too many fresh copies"));
    gate();
    fireEvent.click(await screen.findByRole("button", { name: "Reset" }));
    expect(api.post).not.toHaveBeenCalled();
    const buttons = await screen.findAllByRole("button", { name: "Reset", hidden: true });
    fireEvent.click(buttons[buttons.length - 1]);
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/demo/reset"));
    expect(await screen.findByText("Too many fresh copies")).toBeInTheDocument();
  });
});

describe("controls the demo leaves out", () => {
  // Each is checked both ways: a control that is missing everywhere would pass
  // a demo-only test.
  for (const demo of [false, true]) {
    const there = (el: unknown) => (demo ? expect(el).toBeNull() : expect(el).not.toBeNull());

    it(`${demo ? "hides" : "shows"} what needs a model, a network or an account ${demo ? "in the demo" : "otherwise"}`, async () => {
      vi.stubEnv("VITE_BLPL_DEMO", demo ? "1" : "");
      api.get.mockImplementation((path: string) =>
        path === "/api/pipeline/options"
          ? Promise.resolve([
              { id: "stage0_llm", label: "Read with a model", help: "", stages: ["stage0"], group: "s" },
              { id: "strict", label: "Strict", help: "", stages: ["stage7"], group: null },
            ])
          : new Promise(() => {}),
      );
      const { container } = render(
        <>
          <NewProjectButton onCreated={() => {}} />
          <StageRunner projectId="p" board={null} onFinished={() => {}} />
          <ReleasePanel projectId="p" board={null} reloadToken={0} />
        </>,
      );
      expect(container).not.toBeEmptyDOMElement();
      there(screen.queryByText("+ Project"));
      there(screen.queryByRole("button", { name: "Review panel" }));
      there(screen.queryByLabelText(/LCSC/));
      expect(screen.getByLabelText(/ODB\+\+/)).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Pipeline" }));
      expect(await screen.findByText("Strict")).toBeInTheDocument();
      there(screen.queryByText("Read with a model"));
    });

    it(`has ${demo ? "only the board's" : "every tab of"} project settings`, () => {
      vi.stubEnv("VITE_BLPL_DEMO", demo ? "1" : "");
      api.get.mockReturnValue(new Promise(() => {}));
      render(<ProjectSettings projectId="p" />);
      fireEvent.click(screen.getByRole("button", { name: /Project settings/ }));
      expect(screen.getByRole("tab", { name: "Board" })).toBeInTheDocument();
      expect(screen.getAllByRole("tab").length > 1).toBe(!demo);
      if (demo) {
        const asked = api.get.mock.calls.map(([path]) => String(path));
        expect(asked.filter((p) => /routing|policy|idle-seal|git\/|credential|llm-ignore/.test(p))).toEqual([]);
      }
    });
  }

  it("leaves out the views that have nothing to show in the demo", () => {
    const shown = () => ["bom", "lifecycle", "incoming", "changes"].filter((id) => viewShown({ id }));
    expect(shown()).toEqual(["bom", "lifecycle", "incoming", "changes"]);
    vi.stubEnv("VITE_BLPL_DEMO", "1");
    expect(shown()).toEqual(["bom", "changes"]);
  });

  it("has no account control in the demo", () => {
    vi.stubEnv("VITE_BLPL_DEMO", "1");
    const { container } = render(<UserControl />);
    expect(container).toBeEmptyDOMElement();
  });
});
