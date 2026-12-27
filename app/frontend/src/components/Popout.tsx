import { useEffect } from "react";

import { POPOUT_TITLES, type Popout as PopoutAddress } from "../popout";
import { UserControl } from "./AuthGate";
import { GitHistory } from "./GitHistory";
import { Logo } from "./Logo";
import { ThemeSwitcher } from "./ThemeSwitcher";

/**
 * One view of one project, in a browser tab of its own (popout.ts).
 *
 * No shell around it: no project picker, no workflow, no side panel. So the
 * page says in words which project it is about, which the shell would have
 * said with the picker, and puts it in the tab's title, which is all that is
 * visible of a tab that is not in front.
 */
export function Popout({ project, view }: PopoutAddress) {
  const title = POPOUT_TITLES[view];
  useEffect(() => {
    const was = document.title;
    document.title = `${title} · ${project} · BLPL`;
    return () => {
      document.title = was;
    };
  }, [title, project]);

  return (
    <div className="app popout">
      <header>
        <a className="popout-home" href="/" title="Open BLPL's project list in this tab" aria-label="BLPL project list">
          <Logo size={26} />
        </a>
        <span className="sep">/</span>
        <span className="popout-project">{project}</span>
        <h1 className="popout-title">{title}</h1>
        <span className="spacer" />
        <ThemeSwitcher />
        <UserControl />
      </header>
      <main className="popout-body">{view === "git" && <GitHistory projectId={project} />}</main>
    </div>
  );
}
