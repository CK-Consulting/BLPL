import { useEffect, useState } from "react";
import { getJSON, postJSON, setLockedHandler } from "../api";
import { type DemoState, REPO_URL, howLong } from "../demo";
import { parseTimestamp } from "../time";
import { ConfirmDialog } from "./Dialog";
import { Logo } from "./Logo";

/**
 * The demo's front door, in place of AuthGate: no account, one button.
 *
 * A copy of the project is made when the button is pressed and not when the
 * page loads, so that a crawler or a link preview does not take one of a
 * limited number of places.
 */
export function DemoGate({
  onReady,
  children,
}: {
  /** The visitor's project, once there is one. */
  onReady: (project: string) => void;
  children: React.ReactNode;
}) {
  const [state, setState] = useState<DemoState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [ended, setEnded] = useState(false);

  const enter = (s: DemoState) => {
    if (s.active && s.project) {
      // The assistant is half of what there is to try, and its pane is closed
      // by default. A visitor who closes it has it stay closed.
      if (localStorage.getItem("blpl.showChat") === null) localStorage.setItem("blpl.showChat", "1");
      onReady(s.project);
    }
    setState(s);
  };

  useEffect(() => {
    // Any 401 means the copy is gone: it expired, or the site was redeployed.
    setLockedHandler(() => setEnded(true));
    let gone = false;
    getJSON<DemoState>("/api/demo")
      .then((s) => !gone && enter(s))
      .catch((e: Error) => !gone && setError(e.message));
    return () => {
      gone = true;
      setLockedHandler(() => {});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const s = await postJSON<DemoState>("/api/demo/session");
      // After an ended visit the workspace underneath still holds the old
      // project everywhere, so begin from a clean page.
      if (ended) window.location.assign("/");
      else enter(s);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!state && !error) return <div className="gate">Loading…</div>;

  if (!state?.active) {
    const minutes = state?.minutes ?? 120;
    return (
      <div className="gate demo-start">
        <div className="gate-card">
          <Logo size={48} withText />
          <h1>Write a board in Markdown. Get a KiCad project.</h1>
          <p className="gate-sub">
            This is the real BLPL app with a small board to play with. Edit the design,
            run the pipeline, look at the schematic and the board, and download the
            fabrication files.
          </p>
          <ul className="demo-facts">
            <li>You get your own copy. Nobody else sees it, and it is deleted after {howLong(minutes)}.</li>
            <li>
              The assistant is scripted. There is no AI model behind it here, so it knows a few
              requests and nothing else.
            </li>
            <li>Uploads, git remotes and sharing are switched off.</li>
          </ul>
          {error && <div className="gate-error" role="alert">{error}</div>}
          <button onClick={() => void start()} disabled={busy}>
            {busy ? "Making your copy…" : "Start the demo"}
          </button>
          <div className="gate-hint">
            No sign-up. BLPL is open source: <a href={REPO_URL}>see it on GitHub</a>.
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="demo-shell">
      <DemoBar state={state} onExpired={() => setEnded(true)} />
      {children}
      {ended && (
        <div className="gate gate-overlay" role="dialog" aria-modal="true" aria-label="Demo ended">
          <div className="gate-card">
            <h1>This demo copy has ended</h1>
            <p className="gate-sub">
              Copies last {howLong(state.minutes)} and are then deleted. You can start again with a
              fresh one.
            </p>
            {error && <div className="gate-error" role="alert">{error}</div>}
            <button onClick={() => void start()} disabled={busy}>
              {busy ? "Making your copy…" : "Start again"}
            </button>
            <div className="gate-hint">
              Or <a href={REPO_URL}>run BLPL yourself</a>, with no time limit.
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** What to do with ten minutes here, in the order that shows the most. */
function thingsToTry(document: string): React.ReactNode[] {
  return [
    <>
      Open <code>{document}</code> in the file list. The tables in it are the whole design.
    </>,
    <>
      Ask the assistant to <strong>add a power LED</strong>, then accept the change it proposes.
    </>,
    <>
      Under <strong>Run</strong>, choose <strong>Pipeline</strong> and run stage0 to stage8. It
      takes about half a minute, and the new parts appear on the board.
    </>,
    <>
      Break something: rename a pinout heading to <code>## Pinout</code> and run{" "}
      <strong>doctor</strong> to see it caught.
    </>,
    <>
      Under <strong>Ship</strong>, build the package and download the zip: gerbers, drill files,
      placement and a BOM.
    </>,
  ];
}

export function DemoBar({ state, onExpired }: { state: DemoState; onExpired: () => void }) {
  const [asking, setAsking] = useState(false);
  const [tips, setTips] = useState(false);
  const ends = parseTimestamp(state.expires_at);
  const [left, setLeft] = useState(() => minutesLeft(ends));

  useEffect(() => {
    const tick = () => {
      const n = minutesLeft(ends);
      setLeft(n);
      if (n !== null && n <= 0) onExpired();
    };
    tick();
    const timer = window.setInterval(tick, 15_000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.expires_at]);

  const reset = async () => {
    await postJSON("/api/demo/reset");
    window.location.assign("/");
  };

  return (
    <div className="demo-bar" role="region" aria-label="Demo">
      <strong>Demo</strong>
      <span>
        Your own copy{left !== null && `, deleted in ${left} min`}.{" "}
        <span className="demo-bar-more">The assistant is scripted: no AI model runs here.</span>
      </span>
      <span className="spacer" />
      <button className="link" aria-expanded={tips} onClick={() => setTips((on) => !on)}>
        Things to try
      </button>
      <button className="link" title="Throw this copy away and start with a fresh one" onClick={() => setAsking(true)}>
        Reset
      </button>
      <a href={REPO_URL} target="_blank" rel="noreferrer">
        GitHub
      </a>
      {tips && (
        <div className="demo-tips" role="dialog" aria-label="Things to try">
          <ol>
            {thingsToTry(state.document).map((t, i) => (
              <li key={i}>{t}</li>
            ))}
          </ol>
          <button className="link" onClick={() => setTips(false)}>
            Close
          </button>
        </div>
      )}
      {asking && (
        <ConfirmDialog
          title="Reset the demo?"
          confirmLabel="Reset"
          danger
          message="Your copy and everything you changed in it is deleted, and you get a fresh one."
          onConfirm={reset}
          onClose={() => setAsking(false)}
        />
      )}
    </div>
  );
}

function minutesLeft(ends: Date | null): number | null {
  return ends && Math.max(0, Math.ceil((ends.getTime() - Date.now()) / 60_000));
}
