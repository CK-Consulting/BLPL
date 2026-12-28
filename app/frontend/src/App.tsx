import { useEffect, useRef, useState } from "react";
import { AuthGate, UserControl } from "./components/AuthGate";
import { DemoGate } from "./components/DemoGate";
import { DesignView, type Highlight } from "./components/Visualizer";
import { StageRunner } from "./components/StageRunner";
import { RunHistory } from "./components/RunHistory";
import { SettingsPanel } from "./components/Settings";
import { Sharing } from "./components/Sharing";
import { Dashboard } from "./components/Dashboard";
import { Invitations } from "./components/Invitations";
import { Logo } from "./components/Logo";
import { NewProject, ProjectSettings, ProjectSync } from "./components/ProjectControls";
import { FileView, type SaveHandle, useUnsavedGuard } from "./components/FileView";
import { LaunchKicad } from "./components/LaunchKicad";
import { KicadFileView } from "./components/KicadFileView";
import { PdfView } from "./components/PdfView";
import { Reports } from "./components/Reports";
import { BomTable } from "./components/BomTable";
import { LifecycleTable } from "./components/LifecycleTable";
import { TabBar, type TabItem } from "./components/TabBar";
import { ThemeSwitcher } from "./components/ThemeSwitcher";
import { BottomStatusDrawer } from "./components/BottomStatusDrawer";

// Named so TabBar is typed on the real set of tabs: an id that is not one of
// these is a compile error rather than a pane that silently renders nothing.
type TabId =
  | "board" | "schematic" | "preflight" | "edit" | "kicad" | "bom" | "lifecycle"
  | "modules" | "run" | "runs" | "reports" | "release" | "artifacts" | "incoming" | "changes";

// The stages of the work, in the order the header names them and the tabs
// follow. The workflow is one axis and the left of the screen another: the
// header and the tabs say what you are doing to the design, the side panel
// says which board and which file. They were mixed (the run controls and the
// run history were side panels, two tabs had a second button on the left),
// and a click on the left sometimes changed the stage and sometimes did not.
export type Stage = "design" | "build" | "run" | "verify" | "ship";
type SidePanel = "explorer" | "boards";

// Each stage's tabs, in the order they are shown. The outputs are the run's
// and Verify's both: what a run wrote is where a run ends and where checking
// it starts. The changes and the incoming files are no stage's: they are
// about the repository, and are opened from the git row.
const STAGE_TABS: Record<Stage, TabId[]> = {
  design: ["preflight", "edit"],
  build: ["bom", "lifecycle", "modules", "board", "schematic", "kicad"],
  run: ["run", "runs", "artifacts"],
  verify: ["artifacts", "reports"],
  ship: ["release"],
};
const STAGES = Object.keys(STAGE_TABS) as Stage[];

const stagesOf = (tab: TabId): Stage[] => STAGES.filter((s) => STAGE_TABS[s].includes(tab));

/** The stage a view is shown under: the stage that is on, when the view is
 *  that stage's too, else the first stage it belongs to. Null for a view that
 *  is no stage's. */
export function stageFor(tab: TabId, current: Stage | null): Stage | null {
  const mine = stagesOf(tab);
  return current && mine.includes(current) ? current : mine[0] ?? null;
}

/** Where a stage opens before it has been visited: its first tab that is its
 *  own, so Verify opens on the reports and not on the outputs it shares. */
const homeTab = (stage: Stage): TabId =>
  STAGE_TABS[stage].find((t) => stagesOf(t).length === 1) ?? STAGE_TABS[stage][0];

// What the header shows for the workflow. The run has two entries, its
// controls and its history, because each is a view in its own right and was
// a button of its own on the left; the other stages have one.
const WORKFLOW: { stage: Stage; tab?: TabId; label: string; name: string; hint: string }[] = [
  { stage: "design", label: "Design", name: "Design", hint: "Check what the pipeline will read in your documents, and view or edit them" },
  { stage: "build", label: "Build", name: "Build", hint: "The resolved parts and their lifecycle, the module library, the emitted board and schematic" },
  { stage: "run", tab: "run", label: "Run", name: "Run pipeline", hint: "Run the pipeline, or one stage of it, and watch its log" },
  { stage: "run", tab: "runs", label: "History", name: "Run history", hint: "Every run of this project, newest first, each with its log" },
  { stage: "verify", label: "Verify", name: "Verify", hint: "What the runs wrote, and the reports: checks, review, simulation and the review panel" },
  { stage: "ship", label: "Ship", name: "Ship", hint: "Build the package a fab quotes from" },
];
import { Preflight } from "./components/Preflight";
import { GitHistoryButton } from "./components/GitHistory";
import { Popout } from "./components/Popout";
import { parsePopout, popoutOfTab } from "./popout";
import { ActiveBoard } from "./components/ActiveBoard";
import { ModuleLibrary } from "./components/ModuleLibrary";
import { ReleasePanel } from "./components/ReleasePanel";
import { DiffView } from "./components/DiffView";
import { Outputs } from "./components/Outputs";
import { IncomingFiles } from "./components/IncomingFiles";
import { ChatPanel } from "./components/ChatPanel";
import { AskChatButton } from "./components/AskChatButton";
import { onAskChat } from "./askChat";
import { NavActions, useMediaQuery } from "./components/NavActions";
import {
  BoardsIcon,
  Chat as ChatIcon,
  Cog,
  DesignIcon,
  ExternalLink,
  Ellipsis,
  Folder,
  HistoryIcon,
  LayersIcon,
  Panels,
  PipelineIcon,
  PlusSquare,
  ProjectIcon,
  ReleaseIcon,
  SearchIcon,
  Share as ShareIcon,
  VerifyIcon,
} from "./components/Icons";
import { BoardPanel } from "./components/BoardPanel";
import { RailToggle, Section } from "./components/Rail";
import {
  FileTree,
  deleteRefusalForDraft,
  destinationFor,
  openFromTree,
  moveRefusalForDraft,
  type TreeNode,
} from "./components/FileTree";
import { useResizable } from "./useResizable";
import { useRunsEnded } from "./runwatch";
import { Project, getJSON } from "./api";
import { boardArtifact } from "./board";
import { isDemo, viewShown } from "./demo";

export default function App() {
  // Null means the dashboard. Opening a project is always a deliberate act:
  // reopening whatever was last open quietly puts someone else's shared design
  // on screen because you happened to look at it on Friday.
  const [open, setOpen] = useState<string | null>(null);
  // An address that names one view of one project (popout.ts) is that view
  // and nothing else. Read once: nothing in the app changes the path.
  const [popout] = useState(() => parsePopout(window.location.pathname + window.location.search));
  const page = popout ? (
    <Popout {...popout} />
  ) : open === null ? (
    <Dashboard onOpen={setOpen} />
  ) : (
    <Workspace projectId={open} onLeave={() => setOpen(null)} />
  );
  // The demo has one project and it is the visitor's own, so it opens by
  // itself: a list of one would be a page to click past.
  return isDemo() ? <DemoGate onReady={setOpen}>{page}</DemoGate> : <AuthGate>{page}</AuthGate>;
}

export function Workspace({ projectId, onLeave }: { projectId: string; onLeave: () => void }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState<string | null>(projectId);
  const [kicad, setKicad] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showNewProject, setShowNewProject] = useState(false);
  const [showSharing, setShowSharing] = useState(false);
  const [showCommand, setShowCommand] = useState(false);
  const [commandQuery, setCommandQuery] = useState("");
  const [sidePanel, setSidePanel] = useState<SidePanel>("explorer");
  const [tabChoice, setTabChoice] = useState<TabId>("board");
  // The stage the tabs are shown under. Kept, not worked out from the tab
  // alone, because the outputs are two stages' and stay under the one they
  // were reached from. Null while the view showing is no stage's.
  const [stageChoice, setStageChoice] = useState<Stage | null>("build");
  // The tab each stage was last left on, so its header button comes back to
  // it. A project opens on the board.
  const lastIn = useRef<Partial<Record<Stage, TabId>>>({ build: "board" });
  const sidebar = useResizable("blpl.sidebarWidth", 280);
  // Which board everything below the board panel is about. Null until the
  // board list loads; a single-board project settles on its one implicit board.
  //
  // Kept with the project it was chosen in, and read back only for that
  // project. Held as a bare name it outlived a switch: leaving a seven-board
  // project for a single-board one left "core" selected, so the rail showed
  // it and every tab asked the new project for a core board it does not have.
  const [boardChoice, setBoardChoice] = useState<{ project: string | null; name: string } | null>(null);
  const board = boardChoice && boardChoice.project === selected ? boardChoice.name : null;
  const setBoard = (name: string) => setBoardChoice({ project: selected, name });
  // What the tree last asked the centre panel to show. The tree is the detail
  // half of the layout; the tabs stay the project-wide half.
  // Kept with its project for the same reason as the board: a path opened in
  // one project names nothing, or something else, in the next.
  const [openFileIn, setOpenFileIn] = useState<{ project: string | null; node: TreeNode } | null>(null);
  const openFile = openFileIn && openFileIn.project === selected ? openFileIn.node : null;
  const setOpenFile = (next: TreeNode | null | ((cur: TreeNode | null) => TreeNode | null)) =>
    setOpenFileIn((cur) => {
      const mine = cur && cur.project === selected ? cur.node : null;
      const node = typeof next === "function" ? next(mine) : next;
      return node ? { project: selected, node } : null;
    });
  // The KiCad tab exists only while a KiCad file is open. Left selected after
  // the file went away (a project switch) it named a tab that is not in the
  // bar, over an empty panel, so it falls back to the board.
  const tab: TabId =
    tabChoice === "kicad" && !(openFile && destinationFor(openFile) === "kicad") ? "board" : tabChoice;
  const stage = stageFor(tab, stageChoice);
  /** Show a view. `under` names the stage when the caller knows it (a header
   *  button); otherwise the view stays under the stage that is on if it is
   *  that stage's, and takes its own stage with it if not. */
  const setTab = (next: TabId, under?: Stage) => {
    const s = stageFor(next, under ?? stage);
    if (s) lastIn.current[s] = next;
    setStageChoice(s);
    setTabChoice(next);
  };
  // The path the open file had before a rename, so the editor knows a new path
  // is the same document and keeps its unsaved draft instead of reloading.
  const [renamedFrom, setRenamedFrom] = useState<string | null>(null);
  // Whether the editor holds unsaved work, so the tree can refuse a rename
  // that would hide it.
  const [editorDirty, setEditorDirty] = useState(false);
  // The path whose save has been sent and not yet answered. Dirty alone is not
  // enough: it stays true until the PUT returns, and a rename in that window
  // raced the save (Codex, PR #17).
  const [editorSaving, setEditorSaving] = useState<string | null>(null);
  // Everything that takes the editor's project away from it asks first when
  // there is unsaved work (Codex, PR #17): the header selector, a new project
  // that would open itself, the way back to the dashboard, closing the tab.
  const editorSave = useRef<SaveHandle | null>(null);
  const unsaved = useUnsavedGuard({ dirty: editorDirty, saving: editorSaving, saveHandle: editorSave });
  const [railCollapsed, setRailCollapsed] = useState(
    () => localStorage.getItem("blpl.railCollapsed") === "1",
  );
  const toggleRail = () =>
    setRailCollapsed((v) => {
      localStorage.setItem("blpl.railCollapsed", v ? "0" : "1");
      return !v;
    });
  const selectSide = (panel: SidePanel) => {
    if (!railCollapsed && sidePanel === panel) {
      toggleRail();
      return;
    }
    setSidePanel(panel);
    if (railCollapsed) {
      localStorage.setItem("blpl.railCollapsed", "0");
      setRailCollapsed(false);
    }
  };
  // Keyboard shortcut (Cmd/Ctrl+K) for jumping straight to any workspace view or drawer.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setShowCommand((open) => !open);
        setCommandQuery("");
      } else if (e.key === "Escape") {
        setShowCommand(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // Right-anchored: the chat dock grows leftward, so its handle has to measure
  // from the right edge or the drag reads backwards.
  const chat = useResizable("blpl.chatWidth", 420, 260, 1000, "right");
  // Off by default so the workspace opens exactly as it did before; the
  // preference sticks per browser once you turn it on.
  const [showChat, setShowChat] = useState(
    () => localStorage.getItem("blpl.showChat") === "1",
  );
  // "Ask chat agent about this" from any panel opens the chat pane; the chat
  // itself takes the request once it has a conversation (askChat.ts).
  useEffect(
    () =>
      onAskChat(() => {
        localStorage.setItem("blpl.showChat", "1");
        setShowChat(true);
      }),
    [],
  );
  const toggleChat = () => {
    setShowChat((on) => {
      localStorage.setItem("blpl.showChat", on ? "0" : "1");
      return !on;
    });
  };

  // Bumped whenever a stage finishes or a git sync lands, so the viewer
  // re-fetches a freshly emitted board. This is the loop the app exists to
  // shorten: edit markdown → run → see the board.
  const [reloadToken, setReloadToken] = useState(0);
  // What the assistant last pointed at. Held here rather than in the chat so
  // the board keeps the highlight while you switch tabs to look at it.
  const [highlight, setHighlight] = useState<Highlight | null>(null);

  const refresh = () =>
    getJSON<Project[]>("/api/projects").then((p) => {
      setProjects(p);
      // Never falls back to p[0]: the project on screen is the one that was
      // chosen, and silently substituting another is how you end up editing
      // something you did not open.
      setSelected((cur) => cur ?? projectId);
    });

  useEffect(() => {
    refresh();
    getJSON<{ kicad_cli: string | null }>("/api/health").then((h) => setKicad(h.kicad_cli));
  }, []);

  const bump = () => setReloadToken((n) => n + 1);
  // A run can end without this tab having started it: from run history, the
  // Release tab, another tab or a teammate. Whatever shows a run's results
  // re-fetches then too, not only after a run started from the stage runner.
  const runSeen = useRunsEnded(selected, () => {
    bump();
    refresh();
  });
  // The git strip and the settings panel each fetch status on their own, so
  // a remote saved in one never reached the other: the strip kept saying
  // "local only" and disabled the push the new remote was waiting for.
  const [gitToken, setGitToken] = useState(0);

  // On a phone the three panes cannot sit side by side, so they become one
  // screen each behind a bar of tabs at the bottom, and a fourth holds what
  // the header carries on a wide screen. Every pane stays mounted and only
  // the active one is shown: unmounted, the editor would drop an unsaved
  // draft and the chat a reply still streaming.
  const phone = useMediaQuery(PHONE_QUERY);
  const [pane, setPane] = useState<PhonePane>("view");
  const toView = () => phone && setPane("view");

  // Opening a file in the central panel, from the tree or from a link in a
  // tab. Text and PDFs go to View/Edit (a PDF to the pane that says whether
  // the server will let it render), a KiCad file to its renderer, anything
  // else to the browser. Each pane switch asks first if there are unsaved
  // edits; see openFromTree. On a phone the file is on another screen, so
  // that screen comes forward.
  const openNode = (n: TreeNode) =>
    openFromTree(n, openFile?.path ?? null, unsaved.guard, {
      pane: (node, where) => {
        setRenamedFrom(null);
        setOpenFile(node);
        setTab(where);
        toView();
      },
      browser: (node) =>
        window.open(
          `/api/projects/${selected}/blob?path=${encodeURIComponent(node.path)}`,
          "_blank",
        ),
    });
  // A report names the file it read; this opens it. Reports live under
  // .pipeline/, which the tree hides, so a link is the only way most people
  // will ever reach one.
  const openPath = (path: string) =>
    openNode({ path, name: path.split("/").pop() ?? path, dir: false, role: "artifact" });
  useEffect(() => (phone ? onAskChat(() => setPane("chat")) : undefined), [phone]);

  const projectPicker = (
    <select
      aria-label="Project"
      title="Switch project. ⚠ marks one with a problem."
      value={selected ?? ""}
      onChange={(e) => {
        // Controlled, so the select shows the old project until the
        // switch actually happens: Cancel leaves it where it was.
        const next = e.target.value;
        if (next !== selected) unsaved.guard(() => setSelected(next), `switching to ${next}`);
      }}
      disabled={projects.length === 0}
    >
      {projects.map((p) => (
        <option key={p.id} value={p.id}>
          {p.fab?.blocked ? "⚠ " : ""}
          {p.id} ({p.markdown_files} md{p.has_pcb ? ", board" : ""})
          {/* Said in the picker, before anything is tried: a save the server
              will refuse should not be the way someone finds out. */}
          {p.privileges && !p.privileges.includes("write") ? " · read-only" : ""}
        </option>
      ))}
    </select>
  );
  const backToProjects = (
    <button
      className="link dash-back"
      onClick={() => unsaved.guard(onLeave, "going back to all projects")}
      title="All projects"
    >
      ← <Logo size={phone ? 24 : 30} />
    </button>
  );
  // The board every tab below is about, where the eye lands first. On a
  // project with seven boards "which one am I building" is the question
  // behind every stage run, and a highlighted item in the rail did not
  // answer it loudly enough. The board's fabricability hangs under this
  // selector rather than floating in the bar: it is a fact about one board,
  // and a permanent warning beside the account menu reads as a property of
  // the application.
  const activeBoard = selected && (
    <ActiveBoard
      projectId={selected}
      board={board}
      onBoard={setBoard}
      fab={projects.find((p) => p.id === selected)?.fab}
    />
  );
  const openProjectSettings = useRef<(() => void) | null>(null);
  const projectSettings = () =>
    selected && (
      <ProjectSettings
        projectId={selected}
        board={board}
        onRemoteChanged={() => setGitToken((n) => n + 1)}
        onFilesChanged={bump}
        openRef={openProjectSettings}
      />
    );
  // The chat stays mounted once it has been on screen, and is hidden rather
  // than removed when closed: so its draft survives the layout changing, and
  // closing the pane on a wide screen no longer throws a draft away either.
  const [chatMounted, setChatMounted] = useState(false);
  useEffect(() => {
    if (phone || showChat) setChatMounted(true);
  }, [phone, showChat]);

  // One fixed order, grouped by stage in the order of the header. The bar
  // never re-sorts itself around the stage: that moved the tabs out from under
  // the pointer each time a click crossed into another stage.
  const stageTabs: TabItem<TabId>[] = (
    [
      {
        id: "preflight",
        label: "Preflight",
        hint: "What the pipeline would lose or misread in your markdown. Check it after every edit.",
      },
      { id: "edit", label: "View/Edit", hint: "The open file, rendered; design documents can be edited here" },
      { id: "bom", label: "BOM", hint: "The parts Stage 1 resolved, with CSV and purchasing exports" },
      { id: "lifecycle", label: "Lifecycle", hint: "Each part's lifecycle status, and what you found when you checked" },
      { id: "modules", label: "Modules", hint: "Reusable blocks lifted from finished boards, and their ports" },
      { id: "board", label: "Board", hint: "The emitted board, in 2D and 3D" },
      { id: "schematic", label: "Schematic", hint: "The emitted schematic, page by page, with a PDF of every page" },
      // Only while a KiCad file is open. A tab that is empty most of the time
      // is a tab people learn to skip past, and the Board tab already answers
      // "show me this project's board"; this one answers "show me the file I
      // just clicked".
      ...(openFile && destinationFor(openFile) === "kicad"
        ? [{ id: "kicad" as const, label: "KiCad", hint: "The KiCad file you opened from the tree" }]
        : []),
      { id: "run", label: "Run pipeline", hint: "Run the pipeline, or one stage of it, and watch its log" },
      { id: "runs", label: "Run history", hint: "Every run of this project, newest first, each with its log" },
      { id: "artifacts", label: "Pipeline Outputs", hint: "The files each pipeline run wrote, grouped by run, with what each one is" },
      { id: "reports", label: "Reports", hint: "Stage 7 checks, the Stage 8 review, simulation and the review panel" },
      { id: "release", label: "Release", hint: "Build the package a fab quotes from: gerbers, drill, placement, BOMs" },
    ] satisfies TabItem<TabId>[]
  ).filter(viewShown).map((item) => ({ ...item, groups: stagesOf(item.id) }));
  // The repository's views: opened from the git row, shown in the centre.
  const repoViews = ([
    { id: "incoming", label: "Incoming files", hint: "Uploads and fetched datasheets: what was checked, what was held and why, and the files the assistant does not read" },
    { id: "changes", label: "Changes", hint: "Everything changed since the last commit, as diffs" },
  ] satisfies TabItem<TabId>[]).filter(viewShown);
  const allViews = [...stageTabs, ...repoViews];
  const ownTab = selected && popoutOfTab(selected, tab, { board, path: openFile?.path ?? null });
  const activeTabMeta = allViews.find((item) => item.id === tab);

  const enterStage = (next: Stage) => {
    // The KiCad tab is there only while its file is open, so what was
    // remembered may have gone.
    const last = lastIn.current[next];
    setTab(last && stageTabs.some((item) => item.id === last) ? last : homeTab(next), next);
  };

  const fileTreeEl = selected && (
    <FileTree
      projectId={selected}
      reloadToken={reloadToken}
      onChanged={refresh}
      // The open file follows a rename and closes on a delete; otherwise the
      // editor would save the old name back into existence on the next
      // keystroke.
      onMoved={(from, to) => {
        if (openFile && (openFile.path === from || openFile.path.startsWith(`${from}/`))) {
          setRenamedFrom(openFile.path);
        }
        setOpenFile((f) => {
          if (!f) return f;
          if (f.path === from) return { ...f, path: to, name: to.split("/").pop() ?? to };
          if (f.path.startsWith(`${from}/`)) return { ...f, path: to + f.path.slice(from.length) };
          return f;
        });
      }}
      canMove={(from, to) =>
        moveRefusalForDraft(openFile?.path ?? null, editorDirty, from, to, editorSaving)
      }
      canDelete={(path) =>
        deleteRefusalForDraft(openFile?.path ?? null, editorDirty, path, editorSaving)
      }
      onDeleted={(path) =>
        setOpenFile((f) =>
          f && (f.path === path || f.path.startsWith(`${path}/`)) ? null : f,
        )
      }
      onOpen={openNode}
    />
  );

  const stageRunnerEl = selected && (
    <StageRunner
      projectId={selected}
      board={board}
      onFinished={(_label, _exitCode, runId) => {
        // Told at once, so the run watcher need not report this run again.
        runSeen(runId);
        bump();
        refresh();
      }}
    />
  );

  const runHistoryEl = selected && <RunHistory projectId={selected} reloadToken={reloadToken} />;

  // The left of the screen says which board and which file, and nothing
  // else. On a phone both are one pane; on a wide screen the icon column
  // chooses between the files (with the boards above them) and the boards
  // alone. Unmounted when out of sight, as a folded section is: they poll,
  // and a hidden one would go on fetching unseen.
  const railBody = selected && (
    phone ? (
      <>
        <BoardPanel projectId={selected} board={board} onBoard={setBoard} />
        <Section id="files" title="Files">{fileTreeEl}</Section>
      </>
    ) : (
      <>
        {!railCollapsed && sidePanel === "boards" && (
          <BoardPanel projectId={selected} board={board} onBoard={setBoard} />
        )}
        {!railCollapsed && sidePanel === "explorer" && (
          <>
            {/* Board first: it scopes everything under it. A stage run, a BOM
                and a file are all statements about one board, so the control
                that decides which board sits above them. */}
            <BoardPanel projectId={selected} board={board} onBoard={setBoard} />
            <Section id="files" title="Files">{fileTreeEl}</Section>
          </>
        )}
      </>
    )
  );

  const viewerBody = selected && (
    <>
      <TabBar
        items={stageTabs}
        active={tab}
        onSelect={(id) => setTab(id)}
        stage={stage}
      />
      <div className="ask-chat-row">
        {/* Going back and forth between tabs to compare two views is what a
            second browser tab is for. A link, so that it can also be opened
            in a window, copied, or kept: the address names the project, the
            view, and the board or file it is about (popout.ts). */}
        {ownTab && (
          <a
            className="pop-out worded"
            href={ownTab}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open this view in a new tab"
            title={`Open ${allViews.find((v) => v.id === tab)?.label ?? "this view"} in a separate browser tab, to keep beside this one`}
          >
            <ExternalLink size={14} />
            <span>New tab</span>
          </a>
        )}
        <AskChatButton reference={askReference(tab, openFile?.path ?? null, board)} />
        {/* Said in words, beside the other chat control. As one unlabelled
            icon among the header's it read as part of whatever sat next to
            it. On a phone the chat is a pane with its own tab. */}
        {!phone && (
          <button
            type="button"
            className={`chat-toggle${showChat ? " on" : ""}`}
            aria-label="Chat agent panel"
            aria-pressed={showChat}
            title={showChat ? "Hide the chat agent panel" : "Show the chat agent panel"}
            onClick={toggleChat}
          >
            <ChatIcon size={14} />
            <span>Chat agent panel</span>
          </button>
        )}
      </div>
      <div className="viewer-content">
        {/* Always mounted, shown or not. The runner holds a run's live output
            and is what refreshes the project when the run ends, so unmounting
            it for another view drops both in the middle of a run. Idle it
            costs nothing: it neither polls nor streams until a run is
            started. */}
        <div className="viewer-pane" hidden={tab !== "run"}>
          {stageRunnerEl}
        </div>
        {/* The history polls, so it is there only while it is the view. */}
        {tab === "runs" && <div className="viewer-pane">{runHistoryEl}</div>}
        {tab === "board" && (
          <DesignView
            projectId={selected}
            board={board}
            reloadToken={reloadToken}
            highlight={highlight}
            part="pcb"
          />
        )}
        {tab === "schematic" && (
          <DesignView
            projectId={selected}
            board={board}
            reloadToken={reloadToken}
            highlight={highlight}
            part="sch"
          />
        )}
        {tab === "preflight" && (
          <Preflight projectId={selected} board={board} reloadToken={reloadToken} />
        )}
        {tab === "edit" && openFile && destinationFor(openFile) === "pdf" && (
          <PdfView projectId={selected} path={openFile.path} />
        )}
        {/* Mounted whatever view is showing, like the run controls. The draft
            is the editor's own state, so a view that took its place took the
            draft with it, without a word. That was true of every tab; it
            became pressing when the run controls and the run history became
            tabs, because starting a run is what one does in the middle of an
            edit (Codex, PR #214). Hidden, it still reports unsaved work, so
            leaving the project asks first from any view. */}
        {!(openFile && destinationFor(openFile) === "pdf") && (
          <div className="viewer-keep" hidden={tab !== "edit"}>
            <FileView
              projectId={selected}
              onSaved={refresh}
              reloadToken={reloadToken}
              path={
                openFile && destinationFor(openFile) === "text" ? openFile.path : null
              }
              renamedFrom={renamedFrom}
              onDirtyChange={setEditorDirty}
              onSavingChange={setEditorSaving}
              saveHandle={editorSave}
            />
          </div>
        )}
        {tab === "kicad" && openFile && (
          <KicadFileView projectId={selected} path={openFile.path} />
        )}
        {tab === "bom" && (
          <BomTable projectId={selected} board={board} reloadToken={reloadToken} />
        )}
        {tab === "lifecycle" && (
          <LifecycleTable projectId={selected} reloadToken={reloadToken} />
        )}
        {tab === "modules" && <ModuleLibrary projectId={selected} reloadToken={reloadToken} />}
        {tab === "reports" && (
          <Reports
            projectId={selected}
            board={board}
            reloadToken={reloadToken}
            onOpenFile={openPath}
          />
        )}
        {tab === "release" && <ReleasePanel projectId={selected} board={board} reloadToken={reloadToken} />}
        {tab === "artifacts" && (
          <Outputs
            projectId={selected}
            board={board}
            reloadToken={reloadToken}
            onGoTab={(id) => setTab(id)}
          />
        )}
        {tab === "incoming" && <IncomingFiles projectId={selected} reloadToken={reloadToken} />}
        {tab === "changes" && <DiffView projectId={selected} reloadToken={reloadToken} />}
      </div>
      {!phone && (
        <BottomStatusDrawer
          projectId={selected}
          board={board}
          reloadToken={reloadToken}
          preflightShowing={tab === "preflight"}
          runsShowing={tab === "runs"}
          onOpenPreflightTab={() => setTab("preflight")}
          onOpenReportsTab={() => setTab("reports")}
        />
      )}
    </>
  );

  const chatBody = selected && (
    <ChatPanel
      projectId={selected}
      onApplied={() => {
        bump();
        refresh();
      }}
      onHighlight={(designators, nets) => {
        setHighlight((h) => ({ designators, nets, seq: (h?.seq ?? 0) + 1 }));
        setTab("board");
        toView();
      }}
    />
  );

  const dialogs = (
    <>
      {showNewProject && (
        <NewProject
          onClose={() => setShowNewProject(false)}
          onCreated={(id) => {
            setShowNewProject(false);
            // Created either way; only opening it waits on the unsaved edits.
            refresh().then(() => unsaved.guard(() => setSelected(id), `opening ${id}`));
          }}
        />
      )}
      {unsaved.dialog}
      {showSettings && <SettingsPanel onClose={() => setShowSettings(false)} />}
      {showSharing && selected && (
        <div className="modal-backdrop" onClick={() => setShowSharing(false)}>
          <div className="modal small" onClick={(e) => e.stopPropagation()}>
            <header className="modal-head">
              <h2>Share {selected}</h2>
              <button className="link" onClick={() => setShowSharing(false)} title="Close sharing">
                Close
              </button>
            </header>
            <div className="modal-body">
              <Sharing projectId={selected} />
            </div>
          </div>
        </div>
      )}
      {showCommand && selected && (
        <div className="modal-backdrop" onClick={() => setShowCommand(false)}>
          <div className="modal small cmd-palette" role="dialog" aria-label="Jump to workspace view" onClick={(e) => e.stopPropagation()}>
            <div className="cmd-search">
              <SearchIcon size={15} />
              <input
                autoFocus
                type="search"
                value={commandQuery}
                onChange={(e) => setCommandQuery(e.target.value)}
                placeholder="Jump to a view, tool, or panel…"
                aria-label="Filter views"
              />
            </div>
            <div className="cmd-list" role="listbox" aria-label="Matching views">
              {allViews
                .filter((item) => {
                  const q = commandQuery.trim().toLowerCase();
                  return !q || item.label.toLowerCase().includes(q) || (item.hint?.toLowerCase().includes(q) ?? false);
                })
                .map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`cmd-item${item.id === tab ? " on" : ""}`}
                    onClick={() => {
                      setTab(item.id);
                      setShowCommand(false);
                      toView();
                    }}
                  >
                    <span className="cmd-item-label">{item.label}</span>
                    <span className="cmd-item-mode">{stageFor(item.id, null) ?? "repository"}</span>
                  </button>
                ))}
            </div>
          </div>
        </div>
      )}
    </>
  );

  const noProjects = (
    <div className="empty">
      No projects yet. Use <strong>+ Project</strong> to clone a git remote or start a local one.
    </div>
  );

  // One tree for both layouts, every long-lived panel keyed in one place:
  // the breakpoint changes classes and what is hidden, never which components
  // exist. Two trees, one per layout, remounted the editor and the chat when
  // a window was resized across the line or a tablet turned, and an unsaved
  // edit went with them without a word (Codex, PR #79).
  return (
    <div className={phone ? "app phone" : "app"}>
      {!isDemo() && <Invitations onChanged={refresh} />}
      <header>
        {backToProjects}
        <span className="sep wide-only">/</span>
        {projectPicker}
        {/* One instance, here, on both layouts. On a phone its button is
            hidden and More opens it, so a dialog with board edits in it
            survives the layout changing under it. */}
        {projectSettings()}
        {activeBoard}
        {/* The workflow is what the app is for, so it is in the header, after
            the project it acts on. It was a bar of its own two rows down. */}
        {!phone && selected && (
          <>
            <span className="workflow-caption">Workflow</span>
            <div className="workflow" role="tablist" aria-label="Workflow">
              {WORKFLOW.map((w) => {
                // Exactly one entry is lit while a stage is on. The run has
                // two: its history when that is the view, its controls for
                // anything else of the run's.
                const active =
                  stage === w.stage && (w.tab === undefined || (w.tab === "runs") === (tab === "runs"));
                const icon =
                  w.tab === "run" ? <PipelineIcon size={14} /> :
                  w.tab === "runs" ? <HistoryIcon size={14} /> :
                  w.stage === "design" ? <DesignIcon size={14} /> :
                  w.stage === "build" ? <LayersIcon size={14} /> :
                  w.stage === "verify" ? <VerifyIcon size={14} /> :
                  <ReleaseIcon size={14} />;
                return (
                  <button
                    key={w.name}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    // The label folds away on a narrow window; the name and
                    // the hint do not.
                    aria-label={w.name}
                    className={`stage-btn${active ? " on" : ""}`}
                    title={`${w.name}: ${w.hint}`}
                    onClick={() => (w.tab ? setTab(w.tab, w.stage) : enterStage(w.stage))}
                  >
                    {icon}
                    <span className="stage-label">{w.label}</span>
                  </button>
                );
              })}
            </div>
            <div className="workflow-crumb" aria-live="polite">
              <span className="muted">›</span>
              <strong>{stage ? WORKFLOW.find((w) => w.stage === stage)?.label : "Repository"}</strong>
              {activeTabMeta && (
                <>
                  <span className="muted">·</span>
                  <span>{activeTabMeta.label}</span>
                </>
              )}
            </div>
          </>
        )}
        <span className="spacer wide-only" />
        {!phone && selected && (
          <button
            type="button"
            className="cmd-trigger"
            aria-label="Jump to view"
            onClick={() => {
              setCommandQuery("");
              setShowCommand(true);
            }}
            title="Jump to any workspace view (Ctrl+K / Cmd+K)"
          >
            <SearchIcon size={13} />
            <span>Jump to view</span>
            <kbd>⌘K</kbd>
          </button>
        )}
        <span className="wide-only">
          <ThemeSwitcher />
        </span>
        {/* None of these exist in the demo: no KiCad desktop, one project, no
            accounts. The server refuses them there; this is so nobody finds
            out by clicking. */}
        {!isDemo() && (<>
        <span className="wide-only">
          <LaunchKicad className="link kicad-launch" version={kicad} projectId={selected} board={board} />
        </span>
        <span className="wide-only">
          <NavActions
            actions={[
              {
                id: "new-project",
                label: "New project",
                icon: <PlusSquare />,
                onSelect: () => setShowNewProject(true),
                title: "Clone a git remote, or start a local project",
              },
              {
                id: "share",
                label: "Share project",
                icon: <ShareIcon />,
                onSelect: () => setShowSharing(true),
                disabled: !selected,
                title: selected ? `Invite someone to ${selected}` : "Select a project first",
              },
              {
                id: "settings",
                label: "Account & app settings",
                icon: <Cog />,
                onSelect: () => setShowSettings(true),
                title: "Endpoints, task routing, git credentials, passkeys — your defaults across every project",
              },
            ]}
          />
        </span>
        </>)}
        {/* Clerk owns sign-out, the account menu, and everything under it, so
            there is nothing here for the app to reimplement. */}
        <span className="wide-only">
          <UserControl />
        </span>
      </header>

      {selected ? (
        <>
          <main className={phone ? "phone-panes" : undefined}>
            {/* The left of a wide screen: the git row, and under it the panel
                that says which board and which file. On a phone the column is
                not drawn (its two parts are panes of their own), but it is the
                same place in the tree either way, so a commit dialog the git
                row has open is not lost to a rotation. */}
            <div className={`side${!phone && railCollapsed ? " folded" : ""}`}>
              {/* The head of the More tab on a phone. */}
              <div className="sync-slot" hidden={phone && pane !== "more"}>
                <ProjectSync
                  projectId={selected}
                  onChanged={bump}
                  reloadToken={gitToken}
                  // Folded with the panel, to a mark that still says when
                  // something wants attention and that brings the panel back.
                  compact={!phone && railCollapsed}
                  onExpand={toggleRail}
                />
                {/* The repository's own views. They were tabs of Verify and of
                    Ship, and are neither: what came in and what changed are
                    about the repository, like the row they now sit under. */}
                <div className="repo-views" role="group" aria-label="Repository" hidden={!phone && railCollapsed}>
                  <GitHistoryButton projectId={selected} reloadToken={reloadToken + gitToken} />
                  {repoViews.map((v) => (
                    <button
                      key={v.id}
                      type="button"
                      className={`repo-view${tab === v.id ? " on" : ""}`}
                      aria-pressed={tab === v.id}
                      title={v.hint}
                      onClick={() => {
                        setTab(v.id);
                        toView();
                      }}
                    >
                      {v.label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="side-body">
                {!phone && (
                  <nav className="activity-rail" aria-label="Side panel">
                    <button
                      type="button"
                      className={`activity-btn${!railCollapsed && sidePanel === "explorer" ? " on" : ""}`}
                      aria-label="Explorer and project files"
                      aria-pressed={!railCollapsed && sidePanel === "explorer"}
                      title="Explorer & Files"
                      onClick={() => selectSide("explorer")}
                    >
                      <Folder size={17} />
                    </button>
                    <button
                      type="button"
                      className={`activity-btn${!railCollapsed && sidePanel === "boards" ? " on" : ""}`}
                      aria-label="Boards and mates"
                      aria-pressed={!railCollapsed && sidePanel === "boards"}
                      title="Boards & Mates"
                      onClick={() => selectSide("boards")}
                    >
                      <BoardsIcon size={17} />
                    </button>
                  </nav>
                )}
                <aside
                  key="rail"
                  className="rail"
                  style={phone ? undefined : { width: sidebar.width }}
                  hidden={phone ? pane !== "files" : railCollapsed}
                >
                  {!phone && (
                    <div className="rail-top">
                      <span className="rail-drawer-label">
                        {sidePanel === "explorer" ? "Explorer" : "Boards & Mates"}
                      </span>
                      <RailToggle collapsed={false} onToggle={toggleRail} />
                    </div>
                  )}
                  {railBody}
                </aside>
              </div>
            </div>
            {!phone && !railCollapsed && (
              <div
                key="rail-resizer"
                className="resizer"
                onMouseDown={sidebar.onMouseDown}
                onDoubleClick={sidebar.reset}
                title="Drag to resize · double-click to reset"
              />
            )}
            <section key="viewer" className="viewer" hidden={phone && pane !== "view"}>
              {viewerBody}
            </section>
            {!phone && showChat && (
              <div
                key="chat-resizer"
                className="resizer"
                onMouseDown={chat.onMouseDown}
                onDoubleClick={chat.reset}
                title="Drag to resize · double-click to reset"
              />
            )}
            {chatMounted && (
              <aside
                key="chat"
                className="chat-dock"
                style={phone ? undefined : { width: chat.width }}
                hidden={phone ? pane !== "chat" : !showChat}
              >
                {chatBody}
              </aside>
            )}
            {phone && (
              <section key="more" className="more-pane" hidden={pane !== "more"}>
                <div className="more-list">
                  <button className="more-item" onClick={() => openProjectSettings.current?.()}>
                    <ProjectIcon size={18} />
                    <span>Project settings</span>
                  </button>
                  {!isDemo() && (<>
                  <button className="more-item" onClick={() => setShowSharing(true)}>
                    <ShareIcon size={18} />
                    <span>Share project</span>
                  </button>
                  <button className="more-item" onClick={() => setShowNewProject(true)}>
                    <PlusSquare size={18} />
                    <span>New project</span>
                  </button>
                  <button className="more-item" onClick={() => setShowSettings(true)}>
                    <Cog size={18} />
                    <span>Account &amp; app settings</span>
                  </button>
                  <LaunchKicad className="more-item kicad-launch" version={kicad} projectId={selected} board={board} />
                  </>)}
                  <button
                    className="more-item"
                    onClick={() => unsaved.guard(onLeave, "going back to all projects")}
                  >
                    <span>← All projects</span>
                  </button>
                  <div className="more-account">
                    <ThemeSwitcher />
                  </div>
                  {!isDemo() && (
                    <div className="more-account">
                      <UserControl />
                      <span className="muted small">Account</span>
                    </div>
                  )}
                </div>
              </section>
            )}
          </main>
          {phone && (
            <nav className="phone-tabs" aria-label="Panes">
              {PHONE_PANES.map(({ id, label, icon }) => (
                <button
                  key={id}
                  className={pane === id ? "on" : ""}
                  aria-pressed={pane === id}
                  onClick={() => setPane(id)}
                >
                  {icon}
                  <span>{label}</span>
                </button>
              ))}
            </nav>
          )}
        </>
      ) : (
        noProjects
      )}
      {dialogs}
    </div>
  );
}

type PhonePane = "files" | "view" | "chat" | "more";

/** The width at which the panes stop sitting side by side. A phone in either
 *  orientation, not a narrow desktop window: that keeps its panes and folds its
 *  tabs (TabBar) and header actions (NavActions) instead. */
export const PHONE_QUERY = "(max-width: 720px), (max-height: 500px) and (pointer: coarse)";

const PHONE_PANES: { id: PhonePane; label: string; icon: React.ReactNode }[] = [
  { id: "files", label: "Files", icon: <Folder size={20} /> },
  { id: "view", label: "View", icon: <Panels size={20} /> },
  { id: "chat", label: "Chat", icon: <ChatIcon size={20} /> },
  { id: "more", label: "More", icon: <Ellipsis size={20} /> },
];


/** What "Ask chat agent about this" refers to on each tab: the file it shows,
 *  or the artifact behind it, qualified by the active board as the panels
 *  load them (`<board>/kicad/`, `.pipeline/<name>.<board>.json`). */
export function askReference(tab: string, openPath: string | null, board: string | null = null): string {
  const art = (name: string) => `\`${boardArtifact(name, board)}\``;
  const kicad = board ? `\`${board}/kicad/\`` : "`kicad/`";
  switch (tab) {
    case "edit":
    case "kicad":
      return openPath ? `\`${openPath}\`` : "";
    case "board":
      return `the emitted board under ${kicad}`;
    case "schematic":
      return `the emitted schematic under ${kicad}`;
    case "preflight":
      return "the Preflight checks";
    case "bom":
      return art(".pipeline/bom.json");
    case "lifecycle":
      return "`docs/lifecycle.md` (`lifecycle.md` in projects from before it moved)";
    case "modules":
      return "the module library";
    case "reports":
      // The files the Reports tab shows, so a question is answered from what
      // is on screen (Codex, PR #50).
      return `the reports (${art(".pipeline/review_report.json")}, ${art(".pipeline/validation_report.json")}, ${art(".pipeline/review_panel.json")})`;
    case "release":
      return "the release package";
    case "artifacts":
      return "the pipeline artifacts in `.pipeline/`";
    case "incoming":
      return "the quarantine ledger (`retrieved/quarantine.json`) and the LLM-ignore list";
    case "changes":
      return "the uncommitted changes";
    default:
      return "";
  }
}
