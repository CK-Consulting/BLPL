import { type ReactNode, useEffect, useRef, useState } from "react";

import { ChatAbsent } from "../askChat";
import { aboutABoard, POPOUT_TITLES, type Popout as PopoutAddress, popoutPath } from "../popout";
import { UserControl } from "./AuthGate";
import { BomTable } from "./BomTable";
import { DiffView } from "./DiffView";
import { destinationFor } from "./FileTree";
import { FileView, type SaveHandle, useUnsavedGuard } from "./FileView";
import { GitHistory } from "./GitHistory";
import { IncomingFiles } from "./IncomingFiles";
import { KicadFileView } from "./KicadFileView";
import { LifecycleTable } from "./LifecycleTable";
import { Logo } from "./Logo";
import { ModuleLibrary } from "./ModuleLibrary";
import { Outputs } from "./Outputs";
import { PdfView } from "./PdfView";
import { Preflight } from "./Preflight";
import { ReleasePanel } from "./ReleasePanel";
import { Reports } from "./Reports";
import { RunHistory } from "./RunHistory";
import { ThemeSwitcher } from "./ThemeSwitcher";
import { DesignView } from "./Visualizer";

/**
 * One view of one project, in a browser tab of its own (popout.ts).
 *
 * No shell around it: no project picker, no workflow, no side panel, no chat.
 * So the page says in words what the shell would have said with its controls
 * (which project, which board, which view or file) and puts it in the tab's
 * title, which is all that is visible of a tab that is not in front.
 *
 * Nothing tells this page that the project changed, where the workspace tells
 * its views when a run ends or the chat applies an edit. Refresh is that
 * signal by hand: it is the same token the workspace bumps.
 *
 * A link inside a view that the workspace answers by changing tab (a report
 * naming the file it read) goes, in this same browser tab, to that view's own
 * address, so Back returns to where it was followed from.
 */
export function Popout({
  project,
  view,
  board: named,
  path,
  go = (to) => window.location.assign(to),
}: PopoutAddress & { go?: (to: string) => void }) {
  const [reloadToken, setReloadToken] = useState(0);
  // An address can name a board for a view that is about the whole project.
  // The view would ignore it; the page must not then say it is about it.
  const board = aboutABoard(view) ? named : null;
  const title = view === "file" && path ? path : POPOUT_TITLES[view];
  // The tab's title leads with what tells one such tab from another: a file's
  // own name, not the folders it is in.
  const short = view === "file" && path ? path.split("/").pop() ?? path : title;
  useEffect(() => {
    const was = document.title;
    document.title = `${short} · ${project} · BLPL`;
    return () => {
      document.title = was;
    };
  }, [short, project]);

  const about = { projectId: project, board, reloadToken };
  let body: ReactNode;
  // In a box that scrolls, with room around it: these lay themselves out as
  // a panel does, where the others fill whatever they are given.
  let panel = false;
  switch (view) {
    case "git":
      panel = true;
      body = <GitHistory projectId={project} />;
      break;
    case "runs":
      panel = true;
      body = <RunHistory projectId={project} reloadToken={reloadToken} />;
      break;
    case "preflight":
      body = <Preflight {...about} />;
      break;
    case "bom":
      body = <BomTable {...about} />;
      break;
    case "lifecycle":
      body = <LifecycleTable projectId={project} reloadToken={reloadToken} />;
      break;
    case "modules":
      body = <ModuleLibrary projectId={project} reloadToken={reloadToken} />;
      break;
    case "board":
      body = <DesignView {...about} part="pcb" />;
      break;
    case "schematic":
      body = <DesignView {...about} part="sch" />;
      break;
    case "artifacts":
      body = <Outputs {...about} onGoTab={(tab) => go(popoutPath(project, tab, { board }))} />;
      break;
    case "reports":
      body = <Reports {...about} onOpenFile={(file) => go(popoutPath(project, "file", { path: file }))} />;
      break;
    case "release":
      body = <ReleasePanel {...about} />;
      break;
    case "incoming":
      body = <IncomingFiles projectId={project} reloadToken={reloadToken} />;
      break;
    case "changes":
      body = <DiffView projectId={project} reloadToken={reloadToken} />;
      break;
    case "file":
      body = <FilePage project={project} path={path} reloadToken={reloadToken} />;
      break;
  }

  return (
    <div className="app popout">
      <header>
        <a className="popout-home" href="/" title="Open BLPL's project list in this tab" aria-label="BLPL project list">
          <Logo size={26} />
        </a>
        <span className="sep">/</span>
        <span className="popout-project">{project}</span>
        {board && (
          <span className="popout-board" title="The board this view is about">
            <span className="muted">board </span>
            <span>{board}</span>
          </span>
        )}
        <h1 className="popout-title">{title}</h1>
        <span className="spacer" />
        {/* The history has its own, beside the commits it reads again. */}
        {view !== "git" && (
          <button
            type="button"
            className="popout-refresh"
            title="Read this view again. This page is not told when the project changes."
            onClick={() => setReloadToken((n) => n + 1)}
          >
            Refresh
          </button>
        )}
        <ThemeSwitcher />
        <UserControl />
      </header>
      <main className="popout-body">
        <ChatAbsent.Provider value={true}>
          {panel ? <div className="viewer-pane">{body}</div> : <div className="viewer-content">{body}</div>}
        </ChatAbsent.Provider>
      </main>
    </div>
  );
}

/**
 * A file, in the viewer the centre opens it in (FileTree's destinationFor is
 * asked, so the two cannot differ), or offered to the browser where the
 * centre would have handed it over.
 */
function FilePage({ project, path, reloadToken }: { project: string; path: string | null; reloadToken: number }) {
  // The editor is the real one, so an edit can be left unsaved here too.
  // There is nowhere inside the page to go, so the only way to lose it is to
  // close or leave the page, and the guard's own warning covers that.
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const saveHandle = useRef<SaveHandle | null>(null);
  useUnsavedGuard({ dirty, saving, saveHandle });

  if (!path) return <p className="muted pad">This address names no file.</p>;
  const name = path.split("/").pop() ?? path;
  switch (destinationFor({ path, name, dir: false, role: "artifact" })) {
    case "pdf":
      // No reload signal of its own: started again when asked to read again.
      return <PdfView key={reloadToken} projectId={project} path={path} />;
    case "kicad":
      return <KicadFileView key={reloadToken} projectId={project} path={path} />;
    case "text":
      return (
        <FileView
          projectId={project}
          path={path}
          reloadToken={reloadToken}
          onSaved={() => {}}
          onDirtyChange={setDirty}
          onSavingChange={setSaving}
          saveHandle={saveHandle}
        />
      );
    default:
      return (
        <p className="muted pad">
          There is no viewer for this file here.{" "}
          <a href={`/api/projects/${project}/blob?path=${encodeURIComponent(path)}`}>Download {name}</a>
        </p>
      );
  }
}
