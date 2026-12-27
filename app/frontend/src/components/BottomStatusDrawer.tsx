import { useState } from "react";
import { Preflight } from "./Preflight";
import { RunHistory } from "./RunHistory";
import { ExternalLink, PanelBottom } from "./Icons";
import { popoutPath } from "../popout";
import { useVerticalResizable } from "../useResizable";

export type BottomDrawerTab = "logs" | "preflight";

const STORAGE_KEY = "blpl.bottomDrawerOpen";

/**
 * Collapsible bottom status area carrying Pipeline logs and Preflight
 * diagnostics without leaving the active board or editor view.
 *
 * Its height is set from the grip along its top edge and remembered. The three
 * columns could all be dragged and this could not: it was a fixed 185px, which
 * is about seven lines of a run's log. It grows upward from the foot of the
 * centre column, the same shape as the chat composer, so it uses the same hook
 * and the same separator: drag it, or focus it and use the arrows.
 */
export function BottomStatusDrawer({
  projectId,
  board,
  reloadToken,
  preflightShowing = false,
  runsShowing = false,
  onOpenPreflightTab,
  onOpenReportsTab,
}: {
  projectId: string;
  board: string | null;
  reloadToken: number;
  /** The same view is already on screen: the Preflight tab, or the Run
   *  history tab. A second copy here would fetch and poll everything the
   *  first does, to show it twice. */
  preflightShowing?: boolean;
  runsShowing?: boolean;
  onOpenPreflightTab: () => void;
  onOpenReportsTab: () => void;
}) {
  const [open, setOpen] = useState<boolean>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [activeTab, setActiveTab] = useState<BottomDrawerTab>("preflight");
  const box = useVerticalResizable("blpl.bottomDrawerHeight", 185, 96);

  const setExpanded = (next: boolean) => {
    setOpen(next);
    try {
      localStorage.setItem(STORAGE_KEY, next ? "1" : "0");
    } catch {
      // Ignore storage errors.
    }
  };

  const selectTab = (tab: BottomDrawerTab) => {
    setActiveTab(tab);
    if (!open) setExpanded(true);
  };

  return (
    <section
      className={`bottom-drawer${open ? " open" : " closed"}`}
      aria-label="Workspace status drawer"
    >
      {open && (
        <div
          className="bottom-drawer-grip"
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize the status area"
          aria-valuenow={box.height}
          aria-valuemin={box.min}
          aria-valuemax={box.max}
          tabIndex={0}
          title="Drag or use ↑ ↓ to resize · double-click to reset"
          onMouseDown={box.onMouseDown}
          onKeyDown={box.onKeyDown}
          onDoubleClick={box.reset}
        />
      )}
      <div className="bottom-drawer-head">
        <span className="bottom-drawer-title">
          <PanelBottom size={14} />
          <span>Status</span>
        </span>
        <div className="bottom-drawer-tabs" role="tablist" aria-label="Status views">
          <button
            type="button"
            role="tab"
            aria-selected={open && activeTab === "logs"}
            className={`bottom-drawer-tab${open && activeTab === "logs" ? " on" : ""}`}
            onClick={() => selectTab("logs")}
          >
            Pipeline logs
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={open && activeTab === "preflight"}
            className={`bottom-drawer-tab${open && activeTab === "preflight" ? " on" : ""}`}
            onClick={() => selectTab("preflight")}
          >
            Preflight diagnostics
          </button>
        </div>
        <span className="spacer" />
        <button
          type="button"
          className="link small bottom-drawer-jump"
          onClick={activeTab === "preflight" ? onOpenPreflightTab : onOpenReportsTab}
          title={activeTab === "preflight" ? "Open full Preflight tab" : "Open full Reports tab"}
        >
          {activeTab === "preflight" ? "Full Preflight" : "Reports"} ↗
        </button>
        {/* The open view, in a browser tab of its own (popout.ts): the run
            history for the logs, Preflight about this board. */}
        {open && (
          <a
            className="pop-out"
            href={activeTab === "logs" ? popoutPath(projectId, "runs") : popoutPath(projectId, "preflight", { board })}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open this status view in a separate tab"
            title={`Open ${activeTab === "logs" ? "the run history" : "Preflight"} in a separate browser tab`}
          >
            <ExternalLink size={14} />
          </a>
        )}
        <button
          type="button"
          className="bottom-drawer-toggle"
          aria-expanded={open}
          aria-label={open ? "Collapse status drawer" : "Expand status drawer"}
          title={open ? "Collapse status drawer" : "Expand status drawer"}
          onClick={() => setExpanded(!open)}
        >
          {open ? "▾" : "▴"}
        </button>
      </div>
      {open && (
        <div className="bottom-drawer-body" style={{ height: box.height }}>
          {activeTab === "logs" ? (
            runsShowing ? (
              <p className="muted small bottom-drawer-note">Run history is open in the tab above.</p>
            ) : (
              <RunHistory projectId={projectId} reloadToken={reloadToken} />
            )
          ) : preflightShowing ? (
            <p className="muted small bottom-drawer-note">Preflight is open in the tab above.</p>
          ) : (
            <Preflight projectId={projectId} board={board} reloadToken={reloadToken} />
          )}
        </div>
      )}
    </section>
  );
}
