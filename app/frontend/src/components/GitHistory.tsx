import { useEffect, useId, useRef, useState } from "react";

import { getJSON, type GitStatus } from "../api";
import { POPOUT_TITLES, popoutPath } from "../popout";
import { ExternalLink } from "./Icons";

// What the git row cannot say in one line: where this branch pushes, how far
// it is from there, and what was committed lately and by whom. The row has
// badges for the states that want attention; this is the place to look when
// the question is "what happened", which until now meant a terminal on the
// server.

export type GitCommit = {
  sha: string;
  short: string;
  subject: string;
  author: string;
  /** ISO 8601, with the offset the commit was made in. */
  date: string;
  /** Whether origin has it; null where that cannot be said (no remote, or a
   *  remote the status reports a problem with). */
  pushed: boolean | null;
};
export type GitLog = { branch: string; commits: GitCommit[]; more: boolean };

const TITLE = POPOUT_TITLES.git;
/** As many as are read at a glance. The answer says when there are more. */
const LIMIT = 30;

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** A commit's time in the reader's own zone; as written if it will not parse. */
function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** How the branch stands against origin, in the git row's own words. */
function against(st: GitStatus): string {
  if (st.remote_problem) return st.remote_problem;
  if (st.unpublished)
    return `Never pushed: ${count(st.ahead, "commit", "commits")} origin does not have`;
  const parts = [
    st.ahead > 0 && `${count(st.ahead, "commit", "commits")} not pushed`,
    st.behind > 0 && `${count(st.behind, "commit", "commits")} to pull`,
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "Nothing to push or pull";
}

type Props = { projectId: string; reloadToken?: number };

/** A project's own: keyed, so that what was read for one project is gone the
 *  moment it is asked about another, and not shown under the new name until
 *  the answer lands, or for good if it never does. */
export function GitHistory(props: Props) {
  return <HistoryOf key={props.projectId} {...props} />;
}

function HistoryOf({ projectId, reloadToken = 0 }: Props) {
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [log, setLog] = useState<GitLog | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [logError, setLogError] = useState<string | null>(null);
  // A tab of its own is not told when the repository changes, so it can ask.
  const [asked, setAsked] = useState(0);

  useEffect(() => {
    let stale = false;
    setStatusError(null);
    setLogError(null);
    // Two questions, answered apart: the commits failing to load must not
    // take the branch and the remote off the page with them.
    getJSON<GitStatus>(`/api/projects/${projectId}/git/status`)
      .then((s) => !stale && setStatus(s))
      .catch((e) => !stale && setStatusError(String(e.message ?? e)));
    getJSON<GitLog>(`/api/projects/${projectId}/git/log?limit=${LIMIT}`)
      .then((l) => !stale && setLog(l))
      .catch((e) => {
        if (stale) return;
        setLog(null);
        setLogError(String(e.message ?? e));
      });
    return () => {
      stale = true;
    };
  }, [projectId, reloadToken, asked]);

  return (
    <div className="git-history-body">
      {statusError && <p className="git-history-error">{statusError}</p>}
      {!status && !statusError && <p className="muted">Loading…</p>}
      {status && (
        <ul className="git-facts" aria-label="Git info">
          <li>
            <span className="git-fact-name">Branch</span>
            <span className="mono">{status.branch || "(none)"}</span>
          </li>
          <li>
            <span className="git-fact-name">Remote</span>
            {status.has_remote ? (
              <span>
                {status.remote_name && <span className="muted">{status.remote_name} </span>}
                <span className="mono git-remote-url">{status.remote_url}</span>
              </span>
            ) : (
              <span>No remote. History lives on this server only.</span>
            )}
          </li>
          {status.has_remote && (
            <li>
              <span className="git-fact-name">Against origin</span>
              <span>{against(status)}</span>
            </li>
          )}
          <li>
            <span className="git-fact-name">Working copy</span>
            <span>{status.dirty ? "There are uncommitted changes" : "No uncommitted changes"}</span>
          </li>
        </ul>
      )}

      <div className="git-commits-head">
        <strong>Recent commits</strong>
        <button
          type="button"
          className="link small"
          title="Read the branch and its commits again"
          onClick={() => setAsked((n) => n + 1)}
        >
          Refresh
        </button>
      </div>
      {logError && <p className="git-history-error">{logError}</p>}
      {!log && !logError && <p className="muted">Loading…</p>}
      {log && log.commits.length === 0 && <p className="muted">No commits yet.</p>}
      {log && log.commits.length > 0 && (
        <ol className="git-commits" aria-label="Recent commits">
          {log.commits.map((c) => (
            <li key={c.sha} className="git-commit">
              <div className="git-commit-line">
                <code className="git-commit-hash" title={c.sha}>{c.short}</code>
                <span className="git-commit-subject">{c.subject}</span>
                {c.pushed === false && (
                  <span className="badge warn" title="This commit is on this server only until it is pushed">
                    not pushed
                  </span>
                )}
              </div>
              <div className="git-commit-meta muted">
                <span>{c.author}</span>
                <span aria-hidden="true"> · </span>
                <time dateTime={c.date} title={c.date}>{when(c.date)}</time>
              </div>
            </li>
          ))}
        </ol>
      )}
      {log?.more && (
        <p className="muted small">
          The latest {log.commits.length} commits. Older ones are in the repository's history.
        </p>
      )}
    </div>
  );
}

/**
 * The git row's button for it, and the panel it opens under the row.
 *
 * A panel and not a view of the centre: the question is asked in passing, in
 * the middle of something else, and should not cost the tab that is open. For
 * keeping it in sight there is the link in its head, which opens the same
 * thing in a browser tab of its own.
 *
 * Closes as Menu does, for the same reasons: Escape (focus back to the
 * button), a press anywhere else (mousedown, so a press that starts inside
 * and ends outside leaves it open), and its own button.
 */
export function GitHistoryButton({ projectId, reloadToken = 0 }: Props) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <span className="git-history" ref={wrap}>
      <button
        ref={trigger}
        type="button"
        className={`repo-view${open ? " on" : ""}`}
        aria-label={TITLE}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls={open ? id : undefined}
        title="The branch, where it pushes, and the latest commits"
        onClick={() => setOpen((v) => !v)}
      >
        Commit history
      </button>
      {open && (
        <div id={id} className="git-history-pop" role="dialog" aria-label={TITLE}>
          <div className="git-history-head">
            <strong>{TITLE}</strong>
            <a
              className="pop-out"
              href={popoutPath(projectId, "git")}
              target="_blank"
              rel="noopener noreferrer"
              aria-label="Open in a separate tab"
              title="Open in a separate browser tab, to keep beside the workspace"
            >
              <ExternalLink size={14} />
            </a>
            <button type="button" className="link" aria-label="Close" title="Close" onClick={() => setOpen(false)}>
              ×
            </button>
          </div>
          <GitHistory projectId={projectId} reloadToken={reloadToken} />
        </div>
      )}
    </span>
  );
}
