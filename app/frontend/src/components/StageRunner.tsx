import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { del, getJSON, type RunOption } from "../api";
import { OPTIONS_OFF, isDemo } from "../demo";
import { streamRun } from "../runStream";
import { AskChatButton } from "./AskChatButton";
import { RunLog } from "./RunLog";
import { RunProgress } from "./RunProgress";
import { Verbosity, classifyAll, progress } from "../runlog";
import { expandRange, PIPELINE_ORDER } from "../stages";
import { withBoard } from "../board";
import { runHistoryReference, splitBoard } from "./RunHistory";

/**
 * Runs pipeline work and streams its log to the screen as it happens — either a
 * single stage, or a contiguous range of stages end-to-end.
 *
 * Runs are durable server-side: the POST registers a run and the response is
 * just one reader attached to it. Losing this tab loses nothing — the run keeps
 * going, keeps recording, and Run history can reattach to it. Stop is therefore
 * an explicit DELETE on the run, not a dropped connection.
 */

// Single-stage list, ordered as you actually run them. doctor is first because it
// tells you whether the pipeline is about to silently ignore half your design.
const STAGES = [
  "doctor",
  // Writes project.yaml from the tables already in the markdown. Second because
  // doctor is what tells you it is missing, and Stage 5 halts without it.
  "init",
  "stage0-det",
  "stage1",
  "stage2",
  "stage3",
  "stage4",
  "stage5",
  "stage6",
  "stage6a",
  "stage7",
  "stage8",
];

// The stages the whole-pipeline runner spans (the CLI `run` range).
const PIPELINE_STAGES = [
  "stage0", "stage1", "stage2", "stage3", "stage4",
  "stage5", "stage6", "stage6a", "stage7", "stage8",
];

type Props = {
  projectId: string;
  board: string | null;
  /** `runId` is the run that finished, when the server named it. */
  onFinished: (label: string, exitCode: number, runId?: string | null) => void;
};

export function StageRunner({ projectId, board, onFinished }: Props) {
  const [mode, setMode] = useState<"single" | "pipeline" | "panel">("single");
  // Pipeline scope on a multi-board project: the board selected above, or every
  // board in turn followed by the cross-board check. A pipeline run is about
  // one board unless it says otherwise, and the run's label says which.
  const [scope, setScope] = useState<"board" | "all">("board");
  const [stage, setStage] = useState("doctor");
  const [from, setFrom] = useState("stage0");
  const [to, setTo] = useState("stage8");
  // The switches a pipeline run accepts, from the server, and the ones ticked.
  // Ticked options are this panel's only: they are not saved with the project,
  // so a run started elsewhere, or after a reload, is the default run again.
  const [options, setOptions] = useState<RunOption[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  useEffect(() => {
    let cancelled = false;
    getJSON<RunOption[]>("/api/pipeline/options")
      .then((o) => !cancelled && setOptions(Array.isArray(o) ? o.filter((x) => !isDemo() || !OPTIONS_OFF.has(x.id)) : []))
      // Without the list the run still works; it is the default run.
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);
  // Only what this range reaches is offered, or sent: an option for a stage
  // the run never gets to would be refused by the server, and rightly.
  const offered = useMemo(() => {
    const range = PIPELINE_ORDER.slice(PIPELINE_ORDER.indexOf(from), PIPELINE_ORDER.indexOf(to) + 1);
    return options.filter((o) => o.stages.some((s) => range.includes(s)));
  }, [options, from, to]);
  const active = useMemo(
    () => offered.filter((o) => picked.includes(o.id)).map((o) => o.id),
    [offered, picked],
  );
  const toggle = (opt: RunOption, on: boolean) =>
    setPicked((now) => {
      // Two of one group contradict each other; ticking one unticks the other.
      const rivals = opt.group ? options.filter((o) => o.group === opt.group).map((o) => o.id) : [opt.id];
      const rest = now.filter((id) => !rivals.includes(id));
      return on ? [...rest, opt.id] : rest;
    });

  const [lines, setLines] = useState<string[]>([]);
  const [running, setRunning] = useState(false);
  const [exitCode, setExitCode] = useState<number | null>(null);
  // The last run's id, kept after it ends, for "Ask chat agent about this".
  const [lastRun, setLastRun] = useState<string | null>(null);
  // The run's kind as the server records it, fixed at launch: the board and
  // scope it ran for, not whichever board is selected by the time someone asks
  // about it (Codex, PR #50).
  const [lastKind, setLastKind] = useState("");
  const [verbosity, setVerbosity] = useState<Verbosity>("normal");
  const [explain, setExplain] = useState(false);
  // What was actually launched, not what the controls currently say — changing
  // the dropdown after a run must not relabel the run you are looking at.
  const [ranStages, setRanStages] = useState<string[]>([]);
  const runIdRef = useRef<string | null>(null);

  // Classification is over the whole log and runs on every appended line, so it
  // is memoised on the line count rather than redone per render.
  const classified = useMemo(() => classifyAll(lines), [lines]);
  const states = useMemo(
    () => progress(ranStages, classified, exitCode !== null),
    [ranStages, classified, exitCode],
  );

  const run = useCallback(async () => {
    setLines([]);
    setLastRun(null);
    setExitCode(null);
    setRunning(true);

    const allBoards = mode === "pipeline" && board !== null && scope === "all";
    const where = allBoards ? " (all boards)" : board ? ` (${board})` : "";
    const label =
      (mode === "single" ? stage : mode === "panel" ? "review panel" : `${from}→${to}`) + where;
    setLastKind(
      (mode === "single" ? stage : mode === "panel" ? "review-panel" : `pipeline ${from}→${to}`) + where,
    );
    // The stages this run will announce, so the progress panel knows what it is
    // waiting for before the first header arrives.
    const stage0 = active.includes("stage0_both") ? "both" : active.includes("stage0_llm") ? "llm" : "det";
    setRanStages(
      mode === "single" ? [stage] : mode === "panel" ? ["review panel"] : expandRange(from, to, stage0),
    );
    // Every one of these resolves a board server-side and answers 400 without
    // one on a multi-board project, rather than guessing which board you meant.
    const url = withBoard(
      mode === "single"
        ? `/api/projects/${projectId}/stages/${stage}`
        : mode === "panel"
          ? `/api/projects/${projectId}/review-panel`
          : `/api/projects/${projectId}/pipeline?from_stage=${from}&to_stage=${to}` +
            active.map((id) => `&option=${encodeURIComponent(id)}`).join(""),
      allBoards ? "all" : board,
    );

    try {
      await streamRun(
        url,
        { method: "POST" },
        (event, payload) => {
          if (event === "start") {
            runIdRef.current = payload.run_id ?? null;
            setLastRun(payload.run_id ?? null);
          }
          else if (event === "log") setLines((l) => [...l, payload.line]);
          else if (event === "done") {
            setExitCode(payload.exit_code);
            onFinished(label, payload.exit_code, runIdRef.current);
          }
        },
        { onNote: (line) => setLines((l) => [...l, line]) },
      );
    } catch (e) {
      // A 400 is usually the "no usable LLM provider" guard; a 409 means the
      // project already has a run in flight (see Run history to reattach).
      setLines((l) => [...l, `error: ${(e as Error).message}`]);
    } finally {
      setRunning(false);
      runIdRef.current = null;
    }
  }, [projectId, mode, stage, from, to, onFinished, active]);

  // Stop the RUN, not the stream: the server kills the subprocess and the done
  // event arrives on this same reader with the kill's exit code.
  const stop = () => {
    if (runIdRef.current) del(`/api/runs/${runIdRef.current}`).catch(() => {});
  };

  return (
    <div className="panel">
      {board !== null && (
        <div className="active-board-line" title="Every run from this panel is about this board">
          <span className="muted small">Running against</span>{" "}
          <span className="active-board-name">{board}</span>
        </div>
      )}
      <div className="seg">
        <button
          className={mode === "single" ? "on" : ""}
          disabled={running}
          onClick={() => setMode("single")}
          title="Run one stage and inspect its artifact. Best for narrowing down a problem."
        >
          Single stage
        </button>
        <button
          className={mode === "pipeline" ? "on" : ""}
          disabled={running}
          onClick={() => setMode("pipeline")}
          title="Run a range of stages in order"
        >
          Pipeline
        </button>
        {/* A review is a model's judgement, and the demo has no model. */}
        {!isDemo() && <button
          className={mode === "panel" ? "on" : ""}
          disabled={running}
          onClick={() => setMode("panel")}
          title="Every endpoint routed to review_panel reviews the board, then answers the design rules. Uses your model quota."
        >
          Review panel
        </button>}
      </div>

      {mode === "panel" ? (
        <div className="panel">
          <p className="muted small">
            Every endpoint routed to <code>review_panel</code> reviews the same evidence, and the
            findings are merged with attribution. Different models notice different things, so a
            finding only one of them raised is kept and labelled — never dropped.
          </p>
          <p className="muted small">
            Each reviewer that answers is then asked every design rule, shown the rules and the
            design documents whole. That is the larger of the two questions. A reviewer whose
            context window is too small for them is not asked, and Reports says which.
          </p>
          <div className="row">
            <button onClick={run} disabled={running} title={running ? "A run is already going on this project. Stop it or wait." : "Run every reviewer over the current board"}>
              {running ? "Reviewing…" : "Run panel"}
            </button>
            {running && <button onClick={stop} title="Stop the run on the server">Stop</button>}
          </div>
        </div>
      ) : mode === "single" ? (
        <div className="row">
          <select
            value={stage}
            onChange={(e) => setStage(e.target.value)}
            disabled={running}
            aria-label="Stage"
            title="Which stage to run. Start with doctor after any markdown edit."
          >
            {STAGES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <button onClick={run} disabled={running} title={running ? "A run is already going on this project. Stop it or wait." : `Run ${stage} on its own`}>
            {running ? "Running…" : "Run"}
          </button>
          {running && <button onClick={stop} title="Stop the run on the server">Stop</button>}
        </div>
      ) : (
        <div className="panel">
          <p className="muted small">
            {board === null ? (
              <>Runs the stages in order for this board; each stage's artifacts replace the last run's.</>
            ) : scope === "all" ? (
              <>
                Runs the stages in order for <strong>every board</strong> in <code>project.md</code>,
                one after another, then the cross-board check that compares the mates pin by
                pin. One entry in run history, one log.
              </>
            ) : (
              <>
                Runs the stages in order for <strong>{board}</strong> only. The other boards are
                separate runs — pick each one above, or choose <em>all boards</em> here. The
                cross-board check runs only after an all-boards run or <code>blpl crossboard</code>.
              </>
            )}
          </p>
        <div className="row wrap">
          {board !== null && (
            <>
              <label className="muted">board</label>
              <select
                value={scope}
                onChange={(e) => setScope(e.target.value as "board" | "all")}
                disabled={running}
                aria-label="Boards to run"
                title="One board, or every board in turn followed by the cross-board check"
              >
                <option value="board">{board}</option>
                <option value="all">all boards, then cross-board check</option>
              </select>
            </>
          )}
          <label className="muted">from</label>
          <select
            value={from}
            onChange={(e) => setFrom(e.target.value)}
            disabled={running}
            aria-label="From stage"
            title="First stage of the run; stage0 to stage8 is the whole pipeline"
          >
            {PIPELINE_STAGES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <label className="muted">to</label>
          <select
            value={to}
            onChange={(e) => setTo(e.target.value)}
            disabled={running}
            aria-label="To stage"
            title="Last stage of the run"
          >
            {PIPELINE_STAGES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <button onClick={run} disabled={running} title={running ? "A run is already going on this project. Stop it or wait." : `Run ${from} to ${to}`}>
            {running ? "Running…" : "Run pipeline"}
          </button>
          {running && <button onClick={stop} title="Stop the run on the server">Stop</button>}
        </div>
        {offered.length > 0 && (
          <details className="run-options">
            <summary>
              Options for this run
              <span className="muted small">
                {" "}
                {active.length
                  ? `— ${offered.filter((o) => active.includes(o.id)).map((o) => o.label.toLowerCase()).join("; ")}`
                  : "— none set: the default run"}
              </span>
            </summary>
            <ul>
              {offered.map((o) => (
                <li key={o.id}>
                  <label className="inline">
                    <input
                      type="checkbox"
                      checked={active.includes(o.id)}
                      disabled={running}
                      onChange={(e) => toggle(o, e.target.checked)}
                    />
                    <span className="run-option-label">{o.label}</span>
                    <span className="muted small"> {o.stages.join(", ")}</span>
                  </label>
                  <p className="muted small">{o.help}</p>
                  {o.hint && (
                    <p className="run-option-hint small">
                      <strong>Hint.</strong> {o.hint}
                    </p>
                  )}
                </li>
              ))}
            </ul>
            <p className="muted small">
              These apply to this run only. They are not saved with the project.
            </p>
          </details>
        )}
        </div>
      )}

      {/* Two panels, deliberately separate: "where is it" is a glanceable
          question that a scrolling log answers badly, and "what did it say" is
          a reading question that a progress bar cannot answer at all. */}
      {ranStages.length > 0 && (
        <RunProgress
          states={states}
          running={running}
          finished={exitCode !== null}
          exitCode={exitCode}
          explain={explain}
          onExplainChange={setExplain}
        />
      )}
      {!running && (exitCode !== null ? exitCode !== 0 : lines.some((l) => l.startsWith("error:"))) && (
        <p className="ask-chat-row">
          <AskChatButton
            reference={runReference(lastRun, exitCode, lines, lastKind)}
            label="Ask chat agent about this run"
          />
        </p>
      )}
      <RunLog lines={classified} verbosity={verbosity} onVerbosityChange={setVerbosity} />
    </div>
  );
}


/** What "Ask chat agent about this run" refers to. The id is only ever this
 *  launch's: a launch refused before it started (a 400, a 409) has none, and
 *  naming the previous run instead pointed the agent at an unrelated one. */
export function runReference(
  runId: string | null,
  exitCode: number | null,
  lines: string[],
  kind: string,
): string {
  if (runId) {
    // The log is in hand here, so whether Stage 7 ran is known, not guessed.
    const reached =
      splitBoard(kind).kind === "stage7" ||
      classifyAll(lines).some((l) => l.kind === "stage" && l.stage === "stage7");
    return runHistoryReference(kind, runId, exitCode, reached);
  }
  const error = (lines.find((l) => l.startsWith("error:")) ?? "").slice(0, 300);
  return `a pipeline run that failed to start: ${error}`;
}
