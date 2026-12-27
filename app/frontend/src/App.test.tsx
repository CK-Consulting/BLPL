import userEvent from "@testing-library/user-event";
import { act, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The shell is under test, not the panels: each is a stub that says which it
// is, and the chat keeps a counter so a test can tell a hidden pane from one
// that was unmounted and lost its state.
vi.mock("./api", async (orig) => ({
  ...(await orig<typeof import("./api")>()),
  getJSON: vi.fn(async (url: string) =>
    url === "/api/projects" ? [{ id: "tag", markdown_files: 3, has_pcb: true }] : { kicad_cli: null },
  ),
}));
vi.mock("./components/AuthGate", () => ({ UserControl: () => <span>user</span>, AuthGate: ({ children }: { children: React.ReactNode }) => children }));
vi.mock("./components/Invitations", () => ({ Invitations: () => null }));
vi.mock("./components/ActiveBoard", () => ({ ActiveBoard: () => <span>active board</span> }));
vi.mock("./components/BoardPanel", () => ({
  BoardPanel: ({ onBoard }: { onBoard: (name: string) => void }) => (
    <div>
      board panel
      <button onClick={() => onBoard("core")}>choose core</button>
    </div>
  ),
}));
vi.mock("./components/StageRunner", () => ({
  // Counts like the chat stub, standing in for a run's live output: a runner
  // that was unmounted comes back at 0.
  StageRunner: () => {
    const [n, setN] = useState(0);
    return <button onClick={() => setN(n + 1)}>run output {n}</button>;
  },
}));
vi.mock("./components/RunHistory", () => ({ RunHistory: () => <div>runs</div> }));
vi.mock("./components/Visualizer", () => ({ DesignView: () => <div>design view</div> }));
vi.mock("./components/FileView", () => ({
  // Counts, standing in for an unsaved draft: an editor that was unmounted
  // comes back at 0.
  FileView: ({ path }: { path: string | null }) => {
    const [n, setN] = useState(0);
    return (
      <div>
        <span>editor {path ?? "empty"}</span>
        <button onClick={() => setN(n + 1)}>draft {n}</button>
      </div>
    );
  },
  useUnsavedGuard: () => ({ guard: (go: () => void) => go(), dialog: null }),
}));
vi.mock("./components/LaunchKicad", () => ({ LaunchKicad: () => <a>Open in KiCad</a> }));
vi.mock("./components/ProjectControls", () => ({
  NewProject: () => null,
  ProjectSettings: ({ openRef }: { openRef?: { current: (() => void) | null } }) => {
    const [open, setOpen] = useState(false);
    if (openRef) openRef.current = () => setOpen(true);
    return open ? <div>project settings dialog</div> : <button>project settings icon</button>;
  },
  ProjectSync: ({ compact }: { compact?: boolean }) => <div>{compact ? "commit status, folded" : "commit status"}</div>,
}));
vi.mock("./components/GitHistory", () => ({
  GitHistory: () => null,
  GitHistoryButton: ({ projectId }: { projectId: string }) => <button>history of {projectId}</button>,
}));
vi.mock("./components/IncomingFiles", () => ({ IncomingFiles: () => <div>incoming view</div> }));
vi.mock("./components/DiffView", () => ({ DiffView: () => <div>changes view</div> }));
vi.mock("./components/Outputs", () => ({ Outputs: () => <div>outputs view</div> }));
vi.mock("./components/Reports", () => ({ Reports: () => <div>reports view</div> }));
vi.mock("./components/ReleasePanel", () => ({ ReleasePanel: () => <div>release view</div> }));
vi.mock("./components/Preflight", () => ({ Preflight: () => <div>preflight view</div> }));
vi.mock("./components/BomTable", () => ({ BomTable: () => <div>bom view</div> }));
vi.mock("./components/LifecycleTable", () => ({ LifecycleTable: () => <div>lifecycle view</div> }));
vi.mock("./components/ModuleLibrary", () => ({ ModuleLibrary: () => <div>modules view</div> }));
vi.mock("./components/ChatPanel", () => ({
  ChatPanel: () => {
    const [n, setN] = useState(0);
    return <button onClick={() => setN(n + 1)}>chat draft {n}</button>;
  },
}));
vi.mock("./components/FileTree", async (orig) => ({
  ...(await orig<typeof import("./components/FileTree")>()),
  FileTree: ({ onOpen }: { onOpen: (n: unknown) => void }) => (
    <button onClick={() => onOpen({ path: "board.md", name: "board.md", dir: false, role: "design" })}>
      open board.md
    </button>
  ),
}));

import { Workspace } from "./App";
import { askChat } from "./askChat";

// A viewport that can be turned: every query answers from `phone`, and
// setPhone tells each listener, as a real MediaQueryList does on a resize.
let phoneNow = false;
const listeners = new Set<() => void>();
function setPhone(phone: boolean) {
  phoneNow = phone;
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      get matches() {
        return phoneNow && query.includes("max-width: 720px");
      },
      media: query,
      addEventListener: (_: string, fn: () => void) => listeners.add(fn),
      removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
    }),
  });
  act(() => listeners.forEach((fn) => fn()));
}

// The bottom bar's own buttons: the wide header's, hidden on a phone by CSS
// that jsdom does not apply, are still in the document.
const tab = (name: string) =>
  within(screen.getByRole("navigation", { name: "Panes" })).getByRole("button", { name });
const tabReady = async (name: string) =>
  within(await screen.findByRole("navigation", { name: "Panes" })).getByRole("button", { name });
// A tab of the centre pane, by its label.
const viewTab = (name: string) => {
  const found = [...document.querySelectorAll<HTMLElement>(".tabs-row > button")].find((b) => b.textContent === name);
  if (!found) throw new Error(`no tab ${name}`);
  return found;
};
const tabOrder = () => [...document.querySelectorAll(".tabs-row > button")].map((b) => b.textContent);
const shown = (text: string | RegExp) => {
  const el = screen.getByText(text);
  return !el.closest("[hidden]");
};

describe("the workspace on a phone", () => {
  beforeEach(() => setPhone(true));
  afterEach(() => setPhone(false));

  it("puts the panes behind four tabs at the bottom, the centre pane first", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const nav = await screen.findByRole("navigation", { name: "Panes" });
    expect([...nav.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Files", "View", "Chat", "More"]);
    expect(shown("design view")).toBe(true);
    expect(shown("board panel")).toBe(false);

    await userEvent.click(tab("Files"));
    expect(shown("board panel")).toBe(true);
    expect(shown("design view")).toBe(false);
  });

  it("keeps the header's controls under More", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await userEvent.click(await tabReady("More"));
    for (const label of ["Project settings", "Share project", "New project", "Account & app settings", "← All projects"]) {
      expect(shown(label)).toBe(true);
    }
    expect(shown("commit status")).toBe(true);
    // The header's own project settings, opened from here: one instance.
    await userEvent.click(screen.getByText("Project settings"));
    expect(screen.getByText("project settings dialog")).toBeInTheDocument();
  });

  it("keeps the panels and their drafts when the layout changes under them", async () => {
    // A window resized across the line, or a tablet turned, used to swap one
    // component tree for another and lose an unsaved draft (Codex, PR #79).
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await userEvent.click(await tabReady("Chat"));
    await userEvent.click(screen.getByText("chat draft 0"));
    await userEvent.click(tab("More"));
    await userEvent.click(screen.getByText("Project settings"));

    setPhone(false);
    expect(screen.queryByRole("navigation", { name: "Panes" })).toBeNull();
    expect(screen.getByText("chat draft 1")).toBeInTheDocument();
    expect(screen.getByText("project settings dialog")).toBeInTheDocument();

    setPhone(true);
    await userEvent.click(tab("Chat"));
    expect(shown("chat draft 1")).toBe(true);
  });

  it("keeps a pane's state while another is on screen", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await userEvent.click(await tabReady("Chat"));
    await userEvent.click(screen.getByText("chat draft 0"));
    await userEvent.click(tab("Files"));
    await userEvent.click(tab("Chat"));
    expect(shown("chat draft 1")).toBe(true);
  });

  it("brings the file forward when one is opened from the tree", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await userEvent.click(await tabReady("Files"));
    await userEvent.click(screen.getByText("open board.md"));
    expect(shown("editor board.md")).toBe(true);
    expect(tab("View")).toHaveAttribute("aria-pressed", "true");
  });

  it("has the run controls and the run history among the view's tabs, and only boards and files under Files", async () => {
    // The header's workflow is not on a phone, so the tabs are the way there.
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await userEvent.click(await tabReady("Files"));
    expect(shown("board panel")).toBe(true);
    expect(shown("open board.md")).toBe(true);
    expect(shown("run output 0")).toBe(false);
    expect(screen.queryByText("runs")).toBeNull();

    await userEvent.click(tab("View"));
    await userEvent.click(viewTab("Run pipeline"));
    await userEvent.click(screen.getByText("run output 0"));
    expect(shown("run output 1")).toBe(true);
    await userEvent.click(viewTab("Run history"));
    expect(shown("runs")).toBe(true);
    expect(shown("run output 1")).toBe(false);

    // Turned to a wide screen in the middle of a run: the same runner.
    setPhone(false);
    expect(screen.getByText("run output 1")).toBeInTheDocument();
  });

  it("goes to the chat when a panel asks it about something", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("navigation", { name: "Panes" });
    act(() => askChat("`board.md`", "new"));
    expect(tab("Chat")).toHaveAttribute("aria-pressed", "true");
  });
});

describe("the workspace on a wide screen", () => {
  it("has no bottom tabs and keeps its header controls", async () => {
    setPhone(false);
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    expect(await screen.findByText("design view")).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Panes" })).toBeNull();
    expect(screen.getByText("project settings icon")).toBeInTheDocument();
  });
});


describe("the header on a wide screen", () => {
  beforeEach(() => {
    setPhone(false);
    localStorage.clear();
  });
  const workflow = () => within(screen.getByRole("banner")).getByRole("tablist", { name: "Workflow" });
  const stage = (name: string) => within(workflow()).getByRole("tab", { name });
  const follows = (...els: Element[]) =>
    els.every((el, i) => i === 0 || (els[i - 1].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0);

  it("carries the workflow after the project and before the jump, the colours and the account", async () => {
    // The workflow is what the app is about, and it sat in a bar of its own
    // under the git strip, a row away from the project it acts on.
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    expect(
      follows(
        within(header).getByTitle("All projects"),
        within(header).getByRole("combobox", { name: "Project" }),
        within(header).getByText("project settings icon"),
        workflow(),
        within(header).getByRole("button", { name: /Jump to view/ }),
        within(header).getByRole("button", { name: /Color scheme/ }),
        within(header).getByRole("button", { name: "Share project" }),
        within(header).getByText("user"),
      ),
    ).toBe(true);
  });

  it("names every stage of the work, the run and its history among them", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    const tabs = within(workflow()).getAllByRole("tab");
    expect(tabs.map((t) => t.getAttribute("aria-label"))).toEqual([
      "Design", "Build", "Run pipeline", "Run history", "Verify", "Ship",
    ]);
    // A hint on each, whatever the width has done to its label.
    for (const t of tabs) expect(t.getAttribute("title")).toBeTruthy();
    // The board is what a project opens on, and the board is Build's.
    expect(stage("Build")).toHaveAttribute("aria-selected", "true");
    expect(tabs.filter((t) => t.getAttribute("aria-selected") === "true")).toHaveLength(1);
  });

  it("opens the run controls in the centre and keeps a run's output while another view is up", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    await userEvent.click(stage("Run pipeline"));
    await userEvent.click(screen.getByText("run output 0"));
    expect(shown("run output 1")).toBe(true);
    expect(stage("Run pipeline")).toHaveAttribute("aria-selected", "true");

    // Another stage, mid-run: the runner is out of sight, not gone.
    await userEvent.click(stage("Ship"));
    expect(shown("release view")).toBe(true);
    expect(shown("run output 1")).toBe(false);
    // The history is its own view, and the only one of the two that is lit.
    await userEvent.click(stage("Run history"));
    expect(shown("runs")).toBe(true);
    expect(stage("Run history")).toHaveAttribute("aria-selected", "true");
    expect(stage("Run pipeline")).toHaveAttribute("aria-selected", "false");
    await userEvent.click(stage("Run pipeline"));
    expect(shown("run output 1")).toBe(true);
  });

  it("keeps the editor and its draft while another view is showing", async () => {
    // The editor's draft is its own state. Starting a run is what one does in
    // the middle of an edit, and the run controls are a view of the centre
    // now: a view that took the editor's place would take the draft with it
    // (Codex, PR #214).
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    await userEvent.click(screen.getByText("open board.md"));
    expect(shown("editor board.md")).toBe(true);
    await userEvent.click(screen.getByText("draft 0"));

    for (const name of ["Run pipeline", "Run history", "Build"]) {
      await userEvent.click(within(header).getByRole("tab", { name }));
      expect(shown("editor board.md")).toBe(false);
    }
    await userEvent.click(viewTab("Reports"));
    expect(shown("editor board.md")).toBe(false);

    await userEvent.click(viewTab("View/Edit"));
    expect(shown("editor board.md")).toBe(true);
    expect(screen.getByText("draft 1")).toBeInTheDocument();
  });

  it("offers the view that is showing in a browser tab of its own, about the same board and file", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    const own = () => screen.queryByRole("link", { name: "Open this view in a new tab" });

    // The project opens on the board.
    expect(own()?.getAttribute("href")).toBe("/view/tag/board");
    expect(own()?.getAttribute("target")).toBe("_blank");
    expect(own()?.getAttribute("rel")).toContain("noopener");
    expect(own()?.getAttribute("title")).toMatch(/Board/);

    await userEvent.click(screen.getAllByText("choose core")[0]);
    expect(own()?.getAttribute("href")).toBe("/view/tag/board?board=core");
    await userEvent.click(viewTab("BOM"));
    expect(own()?.getAttribute("href")).toBe("/view/tag/bom?board=core");
    await userEvent.click(viewTab("Lifecycle"));
    expect(own()?.getAttribute("href")).toBe("/view/tag/lifecycle");

    // A tab that shows a file is that file; with none open there is nothing to open.
    await userEvent.click(viewTab("View/Edit"));
    expect(own()).toBeNull();
    await userEvent.click(screen.getByText("open board.md"));
    expect(own()?.getAttribute("href")).toBe("/view/tag/file?path=board.md");

    // The run controls stay where the run was started.
    await userEvent.click(within(header).getByRole("tab", { name: "Run pipeline" }));
    expect(own()).toBeNull();
    await userEvent.click(within(header).getByRole("tab", { name: "Run history" }));
    expect(own()?.getAttribute("href")).toBe("/view/tag/runs");
  });

  it("calls each view on its own page what its tab is called", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    const { POPOUT_TITLES } = await import("./popout");
    const titles = POPOUT_TITLES as Record<string, string>;
    const seen: string[] = [];
    for (const label of ["Preflight", "BOM", "Lifecycle", "Modules", "Board", "Schematic", "Run history", "Pipeline Outputs", "Reports", "Release"]) {
      await userEvent.click(viewTab(label));
      const href = screen.getByRole("link", { name: "Open this view in a new tab" }).getAttribute("href")!;
      const view = href.split("?")[0].split("/").pop()!;
      expect(titles[view], label).toBe(label);
      seen.push(view);
    }
    expect(new Set(seen).size).toBe(seen.length);
  });

  it("unmounts the run history, which polls, when it is not the view showing", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    expect(screen.queryByText("runs")).toBeNull();
    await userEvent.click(stage("Run history"));
    expect(shown("runs")).toBe(true);
    await userEvent.click(stage("Build"));
    expect(screen.queryByText("runs")).toBeNull();
  });

  it("comes back to the tab a stage was left on, and opens a stage not yet visited on its first", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    expect(document.querySelector(".tabs-row > button.on")?.textContent).toBe("Board");
    await userEvent.click(stage("Design"));
    expect(document.querySelector(".tabs-row > button.on")?.textContent).toBe("Preflight");
    await userEvent.click(stage("Build"));
    expect(document.querySelector(".tabs-row > button.on")?.textContent).toBe("Board");
    // Verify's own tab, not the one it shares with the run.
    await userEvent.click(stage("Verify"));
    expect(document.querySelector(".tabs-row > button.on")?.textContent).toBe("Reports");
  });

  it("has no chat button of its own: the chat panel has a labelled one under the header", async () => {
    // The chat was one unlabelled icon among the header's, easy to take for
    // part of whatever sat beside it.
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    expect(within(header).queryByRole("button", { name: /chat/i })).toBeNull();
    const toggle = screen.getByRole("button", { name: "Chat agent panel" });
    expect(toggle.textContent).toContain("Chat agent panel");
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByText(/chat draft/)).toBeNull();
    await userEvent.click(toggle);
    expect(shown("chat draft 0")).toBe(true);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(toggle);
    expect(shown("chat draft 0")).toBe(false);
  });

  it("lists every view in the jump list, the ones that are not a stage's too", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    await userEvent.click(within(header).getByRole("button", { name: /Jump to view/ }));
    const list = screen.getByRole("listbox", { name: "Matching views" });
    const labels = [...list.querySelectorAll(".cmd-item-label")].map((l) => l.textContent);
    expect(labels).toEqual(expect.arrayContaining(["Run pipeline", "Run history", "Incoming files", "Changes"]));
    await userEvent.click(within(list).getByText("Changes"));
    expect(shown("changes view")).toBe(true);
  });
});

describe("the centre tabs on a wide screen", () => {
  beforeEach(() => {
    setPhone(false);
    localStorage.clear();
  });
  const stage = (name: string) =>
    within(within(screen.getByRole("banner")).getByRole("tablist", { name: "Workflow" })).getByRole("tab", { name });
  const inStage = () => [...document.querySelectorAll(".tabs-row > button.in-stage")].map((b) => b.textContent);

  it("are grouped by stage, in the order of the header, with a seam between groups", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    expect(tabOrder()).toEqual([
      "Preflight", "View/Edit",
      "BOM", "Lifecycle", "Modules", "Board", "Schematic",
      "Run pipeline", "Run history",
      "Pipeline Outputs",
      "Reports",
      "Release",
    ]);
    // What a seam stands before. Pipeline Outputs is the run's and Verify's
    // both, so it has one on each side.
    const seams = [...document.querySelectorAll(".tabs-row > .tab-sep")].map((s) => s.nextElementSibling?.textContent);
    expect(seams).toEqual(["BOM", "Run pipeline", "Pipeline Outputs", "Reports", "Release"]);
  });

  it("mark the group of the stage that is on, and keep one order whatever the stage", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    const before = tabOrder();
    expect(inStage()).toEqual(["BOM", "Lifecycle", "Modules", "Board", "Schematic"]);

    await userEvent.click(stage("Ship"));
    expect(document.querySelector(".tabs-row > button.on")?.textContent).toBe("Release");
    expect(inStage()).toEqual(["Release"]);
    // A bar that re-sorted itself around the stage moved the tabs out from
    // under the pointer each time a click crossed into another stage.
    expect(tabOrder()).toEqual(before);

    // A tab of another group is one click, and takes the stage with it.
    await userEvent.click(viewTab("Lifecycle"));
    expect(stage("Build")).toHaveAttribute("aria-selected", "true");
    expect(inStage()).toEqual(["BOM", "Lifecycle", "Modules", "Board", "Schematic"]);
  });

  it("show the outputs under the run and under Verify, whichever it was reached from", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    await userEvent.click(stage("Verify"));
    await userEvent.click(viewTab("Pipeline Outputs"));
    expect(shown("outputs view")).toBe(true);
    expect(stage("Verify")).toHaveAttribute("aria-selected", "true");
    expect(inStage()).toEqual(["Pipeline Outputs", "Reports"]);

    await userEvent.click(stage("Run pipeline"));
    await userEvent.click(viewTab("Pipeline Outputs"));
    expect(stage("Run pipeline")).toHaveAttribute("aria-selected", "true");
    expect(stage("Verify")).toHaveAttribute("aria-selected", "false");
    expect(inStage()).toEqual(["Run pipeline", "Run history", "Pipeline Outputs"]);
  });
});

describe("the left of a wide screen", () => {
  beforeEach(() => {
    setPhone(false);
    localStorage.clear();
  });
  const side = () => screen.getByRole("navigation", { name: "Side panel" });
  const sideButton = (name: string) => within(side()).getByRole("button", { name });
  const repo = () => screen.getByRole("group", { name: "Repository" });

  it("offers the files and the boards, and nothing that is a stage of the work", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    expect(within(side()).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Explorer and project files",
      "Boards and mates",
    ]);
    // The files are what it opens on.
    expect(sideButton("Explorer and project files")).toHaveAttribute("aria-pressed", "true");
    expect(shown("open board.md")).toBe(true);
    await userEvent.click(sideButton("Boards and mates"));
    expect(shown("board panel")).toBe(true);
    expect(screen.queryByText("open board.md")).toBeNull();
  });

  it("has the git row above the panel, with the incoming files and the changes beside it", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    const column = screen.getByText("commit status").closest(".side");
    expect(column).not.toBeNull();
    expect(column).toContainElement(side());
    expect(column).toContainElement(repo());
    expect(within(repo()).getAllByRole("button").map((b) => b.textContent)).toEqual([
      // The repository's history first, for this project, then its two views.
      "history of tag",
      "Incoming files",
      "Changes",
    ]);
    // Out of the stage tabs: neither is a stage of the work.
    expect(tabOrder()).not.toContain("Changes");
    expect(tabOrder()).not.toContain("Incoming files");
  });

  it("opens the changes and the incoming files in the centre, under no stage", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    const header = await screen.findByRole("banner");
    const changes = within(repo()).getByRole("button", { name: "Changes" });
    await userEvent.click(changes);
    expect(shown("changes view")).toBe(true);
    expect(changes).toHaveAttribute("aria-pressed", "true");
    expect(within(header).queryAllByRole("tab", { selected: true })).toEqual([]);
    expect(document.querySelectorAll(".tabs-row > button.on, .tabs-row > button.in-stage")).toHaveLength(0);

    await userEvent.click(within(repo()).getByRole("button", { name: "Incoming files" }));
    expect(shown("incoming view")).toBe(true);
    expect(changes).toHaveAttribute("aria-pressed", "false");
    // And a stage again from any tab.
    await userEvent.click(viewTab("Board"));
    expect(within(header).getByRole("tab", { name: "Build" })).toHaveAttribute("aria-selected", "true");
  });

  it("folds the git row to its mark when the panel is collapsed, and the same button brings both back", async () => {
    render(<Workspace projectId="tag" onLeave={() => {}} />);
    await screen.findByRole("banner");
    await userEvent.click(sideButton("Explorer and project files"));
    expect(screen.queryByText("open board.md")).toBeNull();
    expect(screen.getByText("commit status, folded")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Repository" })).toBeNull();
    await userEvent.click(sideButton("Explorer and project files"));
    expect(shown("open board.md")).toBe(true);
    expect(screen.getByText("commit status")).toBeInTheDocument();
  });
});
