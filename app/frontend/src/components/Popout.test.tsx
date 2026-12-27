import userEvent from "@testing-library/user-event";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// The address decides what the page is; the views themselves are stubs that
// say what they were given.
vi.mock("./AuthGate", () => ({
  UserControl: () => <span>user</span>,
  AuthGate: ({ children }: { children: React.ReactNode }) => <div data-testid="gate">{children}</div>,
}));
vi.mock("./Dashboard", () => ({ Dashboard: () => <div>project list</div> }));
vi.mock("./GitHistory", () => ({
  GitHistory: ({ projectId }: { projectId: string }) => <div>git history of {projectId}</div>,
  GitHistoryButton: () => null,
}));
type Given = { projectId: string; board?: string | null; reloadToken?: number; path?: string | null; part?: string };
// Hoisted with the mocks that use it.
const { says } = vi.hoisted(() => ({
  says: (name: string) => (p: Given) => (
    <div>
      {[
        `${name} of ${p.projectId} board ${p.board ?? "none"} token ${p.reloadToken ?? "none"}`,
        p.part ? ` part ${p.part}` : "",
        p.path ? ` path ${p.path}` : "",
      ].join("")}
    </div>
  ),
}));
vi.mock("./Preflight", () => ({ Preflight: says("preflight") }));
vi.mock("./BomTable", () => ({ BomTable: says("bom") }));
vi.mock("./LifecycleTable", () => ({ LifecycleTable: says("lifecycle") }));
vi.mock("./ModuleLibrary", () => ({ ModuleLibrary: says("modules") }));
vi.mock("./Visualizer", () => ({ DesignView: says("design") }));
vi.mock("./ReleasePanel", () => ({ ReleasePanel: says("release") }));
vi.mock("./IncomingFiles", () => ({ IncomingFiles: says("incoming") }));
vi.mock("./DiffView", () => ({ DiffView: says("changes") }));
vi.mock("./PdfView", () => ({ PdfView: says("pdf") }));
vi.mock("./KicadFileView", () => ({ KicadFileView: says("kicad") }));
vi.mock("./FileView", async (orig) => ({
  ...(await orig<typeof import("./FileView")>()),
  FileView: says("text"),
}));
vi.mock("./Reports", () => ({
  Reports: (p: Given & { onOpenFile?: (path: string) => void }) => (
    <button onClick={() => p.onOpenFile?.(".pipeline/erc & drc.json")}>reports of {p.projectId}: open the file it read</button>
  ),
}));
vi.mock("./Outputs", () => ({
  Outputs: (p: Given & { onGoTab?: (tab: "reports") => void }) => (
    <button onClick={() => p.onGoTab?.("reports")}>outputs of {p.projectId}: go to the reports</button>
  ),
}));
// The real button, inside a view that has one: there is no chat on this page.
vi.mock("./RunHistory", async () => {
  const { AskChatButton } = await import("./AskChatButton");
  return {
    RunHistory: (p: Given) => (
      <div>
        runs of {p.projectId} token {p.reloadToken}
        <AskChatButton reference="run 12" />
      </div>
    ),
  };
});

import App from "../App";
import { popoutPath } from "../popout";
import { AskChatButton } from "./AskChatButton";
import { Popout } from "./Popout";

// The page at an address, alone: a browser tab holds one page.
const at = (address: string) => {
  cleanup();
  window.history.replaceState({}, "", address);
  return render(<App />);
};

describe("a view opened in a tab of its own", () => {
  afterEach(() => window.history.replaceState({}, "", "/"));

  it("is that one view for that project, without the shell around it", () => {
    at("/view/widget/git");

    expect(screen.getByText("git history of widget")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Commit history and git info" })).toBeInTheDocument();
    // Which project it is about, in words: there is no project picker to say it.
    expect(screen.getByText("widget")).toBeInTheDocument();
    expect(document.title).toContain("widget");
    expect(screen.queryByText("project list")).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Workflow" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Side panel" })).toBeNull();
    // Behind the same gate as everything else.
    expect(screen.getByTestId("gate")).toContainElement(screen.getByText("git history of widget"));
  });

  it("leaves every other address to the app as it was", () => {
    at("/");
    expect(screen.getByText("project list")).toBeInTheDocument();
    expect(screen.queryByText(/git history of/)).toBeNull();
  });

  it.each([
    ["preflight", "Preflight", "preflight of widget board core token 0"],
    ["bom", "BOM", "bom of widget board core token 0"],
    ["board", "Board", "design of widget board core token 0 part pcb"],
    ["schematic", "Schematic", "design of widget board core token 0 part sch"],
    ["release", "Release", "release of widget board core token 0"],
    ["lifecycle", "Lifecycle", "lifecycle of widget board none token 0"],
    ["modules", "Modules", "modules of widget board none token 0"],
    ["incoming", "Incoming files", "incoming of widget board none token 0"],
    ["changes", "Changes", "changes of widget board none token 0"],
  ])("shows %s as the centre does, about the board its address names", (view, title, shows) => {
    at(`/view/widget/${view}?board=core`);
    expect(screen.getByText(shows)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
    expect(document.title).toContain(title);
    expect(document.title).toContain("widget");
  });

  it("says which board it is about, where it is about one", () => {
    at("/view/widget/bom?board=core");
    expect(screen.getByText("core")).toBeInTheDocument();
    // With none named the view is about the project's own choice, as in the workspace.
    at("/view/widget/bom");
    expect(screen.getByText("bom of widget board none token 0")).toBeInTheDocument();
    // A view that is about the whole project names no board, whatever the address says.
    at("/view/widget/lifecycle?board=core");
    expect(screen.queryByText("core")).toBeNull();
  });

  it("opens a file in the viewer the centre would have used for it", () => {
    at(popoutPath("widget", "file", { path: "docs/board.md" }));
    expect(screen.getByText("text of widget board none token 0 path docs/board.md")).toBeInTheDocument();
    // The file is the page's name: a tab bar full of "File" says nothing.
    expect(screen.getByRole("heading", { name: "docs/board.md" })).toBeInTheDocument();
    expect(document.title).toContain("board.md");

    at(popoutPath("widget", "file", { path: "datasheets/U1.pdf" }));
    expect(screen.getByText(/^pdf of widget .* path datasheets\/U1\.pdf$/)).toBeInTheDocument();

    at(popoutPath("widget", "file", { path: "out/core.kicad_pcb" }));
    expect(screen.getByText(/^kicad of widget .* path out\/core\.kicad_pcb$/)).toBeInTheDocument();
  });

  it("offers a file it has no viewer for to the browser, and says so when no file is named", () => {
    at(popoutPath("widget", "file", { path: "fab/core.zip" }));
    const link = screen.getByRole("link", { name: /core\.zip/ });
    expect(link.getAttribute("href")).toBe("/api/projects/widget/blob?path=fab%2Fcore.zip");

    at("/view/widget/file");
    expect(screen.getByText(/names no file/)).toBeInTheDocument();
  });

  it("reads again when asked: nothing tells this page that the project changed", async () => {
    at("/view/widget/bom?board=core");
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(screen.getByText("bom of widget board core token 1")).toBeInTheDocument();
    // A viewer that takes no such signal is started again.
    at(popoutPath("widget", "file", { path: "datasheets/U1.pdf" }));
    const before = screen.getByText(/^pdf of widget/);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(screen.getByText(/^pdf of widget/)).not.toBe(before);
  });

  it("follows a view's link to another view in this same tab, by that view's own address", async () => {
    const go = vi.fn();
    render(<Popout project="widget" view="reports" board="core" path={null} go={go} />);
    await userEvent.click(screen.getByText(/open the file it read/));
    expect(go).toHaveBeenLastCalledWith(popoutPath("widget", "file", { path: ".pipeline/erc & drc.json" }));

    cleanup();
    render(<Popout project="widget" view="artifacts" board="core" path={null} go={go} />);
    await userEvent.click(screen.getByText(/go to the reports/));
    expect(go).toHaveBeenLastCalledWith("/view/widget/reports?board=core");
  });

  it("has no ask-the-chat button: the chat is in the workspace, not on this page", () => {
    at("/view/widget/runs");
    expect(screen.getByText(/runs of widget token 0/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ask chat agent/ })).toBeNull();
    // Where there is a chat, the same button is there.
    render(<AskChatButton reference="run 12" />);
    expect(screen.getByRole("button", { name: /Ask chat agent/ })).toBeInTheDocument();
  });
});
