import { useCallback, useEffect, useRef, useState } from "react";
import { Run, del, getJSON, readSSE } from "../api";
import { parseTimestamp, stamp } from "../time";
import { Verbosity, classifyAll } from "../runlog";
import { RunLog } from "./RunLog";
import { AskChatButton } from "./AskChatButton";
import { boardArtifact } from "../board";
import { PIPELINE_ORDER } from "../stages";
import { HelpHeading } from "./Help";

/**
 * A run's kind carries the board it was about in a trailing parenthesis —
 * "stage6 (core)", "pipeline stage0→stage8 (all boards)" — because the record
 * predates boards and the backend appended rather than adding a column. Split
 * it here so the board reads as what it is: the scope of the run, not part of
 * its name. A single-board project's runs carry no parenthesis and get none.
 */
export function splitBoard(kind: string): { kind: string; board: string | null } {
  const m = /^(.*?)\s+\(([^()]+)\)$/.exec(kind);
  return m ? { kind: m[1], board: m[2] } : { kind, board: null };
}

/**
 * The durable record behind the stage runner: every run this project has ever
 * made, with its log one click away. A run that is still going can be reopened
 * from here — full replay, then the live tail — which is what makes a browser
 * refresh (or a second workstation) a non-event mid-run.
 */

export function duration(run: Pick<Run, "started_at" | "ended_at">): string {
  const started = parseTimestamp(run.started_at);
  const ended = parseTimestamp(run.ended_at);
  if (!started || !ended) return "…";
  const ms = Math.max(0, ended.getTime() - started.getTime());
  // A deterministic stage really does finish in 84 ms, and rounding that to "0s"
  // reads as "nothing happened" rather than "fast".
  if (ms < 1000) return `${(ms / 1000).toFixed(1)}s`;
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`;
}

function statusBadge(run: Run) {
  // A run that is waiting for the worker, or was told to stop and has not
  // yet, is not "running": the difference is what tells someone whether to
  // wait or to look at the worker.
  if (run.running && run.status === "queued")
    return <span className="badge" title="Waiting for the worker to take it">queued</span>;
  if (run.running && run.status === "cancelling")
    return <span className="badge warn" title="Told to stop; the stage has not ended yet">stopping</span>;
  if (run.running) return <span className="badge warn">running</span>;
  if (run.exit_code === 0) return <span className="badge ok">ok</span>;
  if (run.exit_code !== null && run.exit_code < 0) return <span className="badge">stopped</span>;
  return <span className="badge fail">exit {run.exit_code}</span>;
}

type Props = { projectId: string; reloadToken: number };

export function RunHistory({ projectId, reloadToken }: Props) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [open, setOpen] = useState<string | null>(null); // run id whose log is shown
  const [lines, setLines] = useState<string[]>([]);
  const [following, setFollowing] = useState(false);
  // Same control the stage runner has: a doctor run emits a hundred lines and
  // the history is exactly where somebody goes looking for the four that matter.
  const [verbosity, setVerbosity] = useState<Verbosity>("normal");
  const openRef = useRef<string | null>(null);

  const refresh = useCallback(
    () => getJSON<Run[]>(`/api/projects/${projectId}/runs`).then(setRuns).catch(() => setRuns([])),
    [projectId],
  );

  useEffect(() => {
    setOpen(null);
    openRef.current = null;
    refresh();
  }, [refresh]);

  // A finished stage or git sync bumps the token; a live run in the list also
  // warrants a lazy poll so its row flips to done without a manual refresh.
  useEffect(() => {
    refresh();
  }, [reloadToken, refresh]);
  useEffect(() => {
    if (!runs.some((r) => r.running)) return;
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [runs, refresh]);

  const view = async (run: Run) => {
    if (open === run.id) {
      setOpen(null);
      openRef.current = null;
      return;
    }
    setOpen(run.id);
    openRef.current = run.id;
    setLines([]);
    setFollowing(run.running);
    try {
      // One path for both finished and live runs: replay, then tail.
      await readSSE(`/api/runs/${run.id}/stream`, { method: "GET" }, (event, payload) => {
        if (openRef.current !== run.id) return; // viewer moved on; ignore stragglers
        if (event === "log") setLines((l) => [...l, payload.line]);
        else if (event === "done") {
          setFollowing(false);
          refresh();
        }
      });
    } catch (e) {
      setLines((l) => [...l, `error: ${(e as Error).message}`]);
      setFollowing(false);
    }
  };

  if (runs.length === 0) return null;

  return (
    <div className="panel">
      <HelpHeading className="panel-title" title="Run history" doc="runs">
        Every pipeline run for this project, newest first. Click one to read its log; a run of
        several stages is one row.
      </HelpHeading>
      <ul className="runs">
        {runs.map((r) => (
          <li key={r.id}>
            <button
              className={`runrow ${open === r.id ? "on" : ""}`}
              onClick={() => view(r)}
              title={r.running ? "Show this run's log, following it live" : "Show or hide this run's log"}
            >
              <span className="run-kind">{splitBoard(r.kind).kind}</span>
              {splitBoard(r.kind).board && (
                <span className="chip" title="the board this run was about">
                  {splitBoard(r.kind).board}
                </span>
              )}
              <span className="muted">{stamp(r.started_at)}</span>
              <span className="muted">{duration(r)}</span>
              {r.by && (
                <span className="muted small" title={`Started by ${r.by}`}>
                  {r.by.split("@")[0]}
                </span>
              )}
              {statusBadge(r)}
            </button>
            {r.running && (
              <button
                className="link"
                title="Stop this run on the server"
                onClick={() => del(`/api/runs/${r.id}`).then(refresh)}
              >
                Stop
              </button>
            )}
            {!r.running && r.exit_code !== null && r.exit_code > 0 && (
              <AskChatButton
                reference={runHistoryReference(r.kind, r.id, r.exit_code)}
                label="Ask chat agent about this run"
              />
            )}
            {open === r.id && (
              <a
                className="link small"
                href={`/api/runs/${r.id}/log`}
                target="_blank"
                rel="noopener noreferrer"
                title="The whole log as plain text in a new tab, every line, whatever the detail level set here"
              >
                open the full log
              </a>
            )}
            {open === r.id && (
              <RunLog
                lines={classifyAll(following ? [...lines, "…"] : lines)}
                verbosity={verbosity}
                onVerbosityChange={setVerbosity}
              />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}


/** Whether a run of this kind ran Stage 7, the only stage that writes
 *  validation_report: "stage7", or a pipeline range that reaches it. Naming the
 *  report for a doctor or stage6 run sent the agent to a stale report from some
 *  other run, or to one that does not exist (Codex, PR #50). */
export function writesValidationReport(kind: string): boolean {
  const k = splitBoard(kind).kind;
  if (k === "stage7") return true;
  const m = /^pipeline (\S+)→(\S+)$/.exec(k);
  if (!m) return false;
  const from = PIPELINE_ORDER.indexOf(m[1]);
  const to = PIPELINE_ORDER.indexOf(m[2]);
  const at = PIPELINE_ORDER.indexOf("stage7");
  return from !== -1 && to !== -1 && from <= at && at <= to;
}

/** What "Ask chat agent about this run" says about a run. An all-boards run
 *  wrote one report per board, so it names that pattern rather than a report
 *  for a board called "all boards" (Codex, PR #50).
 *
 *  A failed pipeline stops at the stage that failed, so a range that spans
 *  Stage 7 has not necessarily reached it, and the report on disk may be an
 *  older run's (Codex, PR #50). ``reachedStage7`` is what the run's own log
 *  says, when the caller has it; without it a failed range names the report
 *  only on condition that the log shows Stage 7 ran. */
export function runHistoryReference(
  kind: string,
  id: string,
  exitCode: number | null,
  reachedStage7?: boolean,
): string {
  const log = `the ${kind} run ${id} (exit ${exitCode}; read its log with read_run_log)`;
  if (!writesValidationReport(kind)) return log;
  const board = splitBoard(kind).board;
  const report =
    board === "all boards"
      ? "each board's `.pipeline/validation_report.<board>.json`"
      : `\`${boardArtifact(".pipeline/validation_report.json", board)}\``;
  const certain = reachedStage7 ?? (exitCode === 0 || splitBoard(kind).kind === "stage7");
  if (certain) return `${log} and ${report}`;
  if (reachedStage7 === false) return log;
  return `${log} and, only if that log shows Stage 7 ran, ${report}`;
}
