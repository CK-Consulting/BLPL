import { useState } from "react";
import { Preflight } from "./Preflight";
import { RunHistory } from "./RunHistory";
import { PanelBottom } from "./Icons";

export type BottomDrawerTab = "logs" | "preflight";

const STORAGE_KEY = "blpl.bottomDrawerOpen";

/**
 * Collapsible bottom status area carrying Pipeline logs and Preflight
 * diagnostics without leaving the active board or editor view.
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
  /** The same view is already on screen: the Preflight tab, or the run
   *  history drawer. A second copy here would fetch and poll everything the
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
        <div className="bottom-drawer-body">
          {activeTab === "logs" ? (
            runsShowing ? (
              <p className="muted small bottom-drawer-note">Run history is open in the side panel.</p>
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
