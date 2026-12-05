import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

// The shell's board selection is under test: the panels are stubs that say
// which board they were handed.
vi.mock("./api", async (orig) => ({
  ...(await orig<typeof import("./api")>()),
  getJSON: vi.fn(async (url: string) =>
    url === "/api/projects"
      ? [
          { id: "handheld", markdown_files: 9, has_pcb: true },
          { id: "tag", markdown_files: 3, has_pcb: true },
        ]
      : { kicad_cli: null },
  ),
}));
vi.mock("./components/AuthGate", () => ({ UserControl: () => <span>user</span>, AuthGate: ({ children }: { children: React.ReactNode }) => children }));
vi.mock("./components/Invitations", () => ({ Invitations: () => null }));
vi.mock("./components/ActiveBoard", () => ({ ActiveBoard: () => null }));
vi.mock("./components/BoardPanel", () => ({
  BoardPanel: ({ projectId, board, onBoard }: { projectId: string; board: string | null; onBoard: (n: string) => void }) => (
    <button onClick={() => onBoard("core")}>
      rail {projectId} {board ?? "none"}
    </button>
  ),
}));
vi.mock("./components/StageRunner", () => ({ StageRunner: () => null }));
vi.mock("./components/RunHistory", () => ({ RunHistory: () => null }));
vi.mock("./components/Visualizer", () => ({
  DesignView: ({ board }: { board: string | null }) => <div>view {board ?? "none"}</div>,
}));
vi.mock("./components/FileView", () => ({
  FileView: ({ path }: { path: string | null }) => <div>editor {path ?? "empty"}</div>,
  useUnsavedGuard: () => ({ guard: (go: () => void) => go(), dialog: null }),
}));
vi.mock("./components/LaunchKicad", () => ({ LaunchKicad: () => null }));
vi.mock("./components/ProjectControls", () => ({ NewProject: () => null, ProjectSettings: () => null, ProjectSync: () => null }));
vi.mock("./components/ChatPanel", () => ({ ChatPanel: () => null }));
vi.mock("./components/FileTree", async (orig) => ({
  ...(await orig<typeof import("./components/FileTree")>()),
  FileTree: ({ onOpen }: { onOpen: (n: unknown) => void }) => (
    <button onClick={() => onOpen({ path: "core/board.md", name: "board.md", dir: false, role: "design" })}>
      open a file
    </button>
  ),
}));

import { Workspace } from "./App";

it("forgets the board and the open file of one project when another is opened", async () => {
  render(<Workspace projectId="handheld" onLeave={() => {}} />);
  await userEvent.click(await screen.findByText("rail handheld none"));
  expect(screen.getByText("rail handheld core")).toBeTruthy();
  expect(screen.getByText("view core")).toBeTruthy();
  await userEvent.click(screen.getByText("open a file"));
  expect(screen.getByText("editor core/board.md")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Board" }));

  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Project" }), "tag");
  // The single-board project never hears of "core": not in the rail, not in
  // the centre panel.
  expect(screen.getByText("rail tag none")).toBeTruthy();
  expect(screen.getByText("view none")).toBeTruthy();
  // Nor does the editor keep a path from the project that was left.
  await userEvent.click(screen.getByRole("button", { name: "View/Edit" }));
  expect(screen.getByText("editor empty")).toBeTruthy();
});
