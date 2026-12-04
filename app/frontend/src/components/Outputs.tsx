import { useEffect, useState } from "react";
import { getJSON } from "../api";
import { withBoard } from "../board";
import { stamp } from "../time";
import { STAGE_INFO } from "../stages";
import { ArtifactView, human, plainName, type Viewable } from "./Artifacts";
import { splitBoard } from "./RunHistory";

/**
 * What the pipeline wrote, grouped by the run that wrote it.
 *
 * This was a flat list of every file in .pipeline/, newest first: a name, a
 * size and a time. Nothing said which files came from the same run, and
 * nothing said what `hdm.core.yaml` or `emitter_report.json` held. Now a run
 * is a card, as in the run history; it opens to its stages and each stage to
 * the files it wrote, each with a plain title and a sentence on what it is.
 * A file a later run has overwritten says so, so the row that opens "the DRC
 * report" is always the newest run's.
 */

type OutFile = {
  path: string;
  size: number | null;
  modified: string | null;
  /** The size on disk now. For an overwritten file this is not `size`. */
  disk_size: number | null;
  state: "current" | "replaced" | "gone";
  stage: string;
  title: string;
  what: string;
  shown_in: string;
  board: string | null;
  known: boolean;
};
type Work = { count: number; bytes: number };
type Step = { step: string; board: string | null; exit_code: number | null; files: OutFile[]; work: Work };
type OutRun = {
  run_id: string;
  source: "app" | "cli";
  command: string | null;
  board: string | null;
  started: string | null;
  ended: string | null;
  exit_code: number | null;
  kind: string | null;
  status: string | null;
  by: string | null;
  steps: Step[];
};
type Unrecorded = { stage: string; files: OutFile[]; work: Work; older: Work };
type Listing = { runs: OutRun[]; unrecorded: Unrecorded[] };

const UNRECORDED = "unrecorded";

function stageLabel(step: string): string {
  const info = STAGE_INFO[step];
  return info ? `${step} — ${info.summary}` : step || "Not a file the pipeline is known to write";
}

function runBadge(r: OutRun) {
  if (r.ended === null) return <span className="badge warn">did not finish</span>;
  if (r.exit_code === 0) return <span className="badge ok">ok</span>;
  if (r.exit_code !== null && r.exit_code < 0) return <span className="badge">stopped</span>;
  return <span className="badge fail">exit {r.exit_code ?? "?"}</span>;
}

function WorkNote({ work }: { work: Work }) {
  if (!work || work.count === 0) return null;
  return (
    <div
      className="muted small out-work"
      title="Files a tool wrote for its own use: the router's attempts, the simulator's netlists. They are in the file tree under .pipeline/ with hidden files shown."
    >
      + {work.count} working file{work.count === 1 ? "" : "s"} ({human(work.bytes)}), not listed
    </div>
  );
}

function FileRow({
  f,
  selected,
  onSelect,
}: {
  f: OutFile;
  selected: boolean;
  onSelect: (f: OutFile) => void;
}) {
  const gone = f.state === "gone";
  return (
    <li>
      <button
        type="button"
        className={`out-file ${selected ? "on" : ""} ${f.state}`}
        disabled={gone}
        onClick={() => onSelect(f)}
        title={
          gone
            ? "This file is no longer on disk"
            : f.state === "replaced"
              ? "A later run wrote over this file. Opening it shows the newer contents."
              : f.what || "Open this file"
        }
      >
        <span className="out-title">
          {f.title || f.path}
          {f.board && <span className="chip">{f.board}</span>}
          {f.state === "replaced" && <span className="badge warn">overwritten since</span>}
          {gone && <span className="badge">no longer on disk</span>}
        </span>
        {f.what && <span className="out-what">{f.what}</span>}
        <span className="out-meta mono">
          {f.path}
          {f.size != null && ` · ${human(f.size)}`}
        </span>
      </button>
    </li>
  );
}

export function Outputs({
  projectId,
  board,
  reloadToken,
  onGoTab,
}: {
  projectId: string;
  board: string | null;
  reloadToken: number;
  onGoTab?: (tab: "reports") => void;
}) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [selected, setSelected] = useState<OutFile | null>(null);

  useEffect(() => {
    let live = true;
    getJSON<Listing>(withBoard(`/api/projects/${projectId}/outputs`, board))
      .then((r) => {
        if (!live) return;
        setListing(r);
        // The newest run opens itself: it is what was just run. With no
        // recorded run yet, the earlier outputs are all there is.
        setOpen((cur) => cur ?? r.runs[0]?.run_id ?? (r.unrecorded.length ? UNRECORDED : null));
      })
      .catch(() => live && setListing({ runs: [], unrecorded: [] }));
    return () => {
      live = false;
    };
  }, [projectId, board, reloadToken]);

  useEffect(() => {
    setSelected(null);
    setOpen(null);
  }, [projectId, board]);

  if (listing === null) return <div className="muted pad">Loading…</div>;
  if (listing.runs.length === 0 && listing.unrecorded.length === 0)
    return (
      <div className="muted pad">
        Nothing yet. The pipeline's outputs appear here after the first run — start one from the
        Pipeline section on the left.
      </div>
    );

  const toggle = (id: string) => setOpen((cur) => (cur === id ? null : id));
  const view: Viewable | null =
    // Opening a file reads what is on disk now, so the viewer is told that
    // size: an overwritten report may have grown past what it will draw.
    selected && selected.disk_size != null
      ? { path: selected.path, size: selected.disk_size, plain: plainName(selected.path, selected.board) }
      : null;

  return (
    <div className="artifacts outputs">
      <ul className="runs out-runs">
        {listing.runs.map((r) => {
          const named = r.kind ? splitBoard(r.kind) : { kind: `blpl ${r.command ?? ""}`, board: r.board };
          const count = r.steps.reduce((n, s) => n + s.files.length, 0);
          return (
            <li key={r.run_id}>
              <button
                type="button"
                className={`runrow ${open === r.run_id ? "on" : ""}`}
                aria-expanded={open === r.run_id}
                onClick={() => toggle(r.run_id)}
                title={`Show or hide the ${count} file${count === 1 ? "" : "s"} this run wrote`}
              >
                <span className="run-kind">{named.kind}</span>
                {named.board && (
                  <span className="chip" title="the board this run was about">
                    {named.board}
                  </span>
                )}
                <span className="muted">{stamp(r.started)}</span>
                {r.source === "cli" ? (
                  <span className="muted small" title="Run from a command line, not from this app">
                    command line
                  </span>
                ) : (
                  r.by && <span className="muted small">{r.by}</span>
                )}
                {runBadge(r)}
              </button>
              {open === r.run_id &&
                r.steps.map((s, i) => (
                  <div key={i} className="out-step">
                    <div className="out-step-head">
                      {stageLabel(s.step)}
                      {s.board && !named.board && <span className="chip">{s.board}</span>}
                      {s.exit_code !== null && s.exit_code !== 0 && (
                        <span className="badge fail">exit {s.exit_code}</span>
                      )}
                    </div>
                    <ul className="out-files">
                      {s.files.map((f) => (
                        <FileRow
                          key={f.path}
                          f={f}
                          selected={selected?.path === f.path}
                          onSelect={setSelected}
                        />
                      ))}
                    </ul>
                    <WorkNote work={s.work} />
                  </div>
                ))}
            </li>
          );
        })}
        {listing.unrecorded.length > 0 && (
          <li>
            <button
              type="button"
              className={`runrow ${open === UNRECORDED ? "on" : ""}`}
              aria-expanded={open === UNRECORDED}
              onClick={() => toggle(UNRECORDED)}
              title="Files on disk that no recorded run accounts for: written before runs were recorded, or changed outside one"
            >
              <span className="run-kind">Earlier outputs</span>
              <span className="muted small">not tied to a recorded run</span>
            </button>
            {open === UNRECORDED &&
              listing.unrecorded.map((g) => (
                <div key={g.stage} className="out-step">
                  <div className="out-step-head">{stageLabel(g.stage)}</div>
                  <ul className="out-files">
                    {g.files.map((f) => (
                      <FileRow
                        key={f.path}
                        f={f}
                        selected={selected?.path === f.path}
                        onSelect={setSelected}
                      />
                    ))}
                  </ul>
                  {g.older.count > 0 && (
                    <div
                      className="muted small out-work"
                      title="Every compile leaves a new set of KiCad files. Only the newest set of each board is listed here; the rest are in the file tree under .pipeline/ with hidden files shown."
                    >
                      + {g.older.count} file{g.older.count === 1 ? "" : "s"} from older compiles (
                      {human(g.older.bytes)}), not listed
                    </div>
                  )}
                  <WorkNote work={g.work} />
                </div>
              ))}
          </li>
        )}
      </ul>
      <div className="artifact-view">
        {view && selected ? (
          <>
            <div className="out-viewing">
              <strong>{selected.title || selected.path}</strong>{" "}
              <span className="muted small mono">.pipeline/{selected.path}</span>
              {selected.what && <div className="muted small">{selected.what}</div>}
            </div>
            <ArtifactView
              key={`${projectId}:${view.path}:${reloadToken}`}
              projectId={projectId}
              file={view}
              onGoTab={onGoTab}
            />
          </>
        ) : (
          <div className="muted pad">
            Open a run on the left, then a file, to read it here. Markdown is shown rendered, and
            JSON as a tree you can fold; both have a Text view.
          </div>
        )}
      </div>
    </div>
  );
}
