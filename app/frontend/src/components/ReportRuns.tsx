import { stamp } from "../time";

// Which run each part of the Reports tab is from.
//
// The tab shows the pipeline's checks, its review, the panel's findings and a
// reviewer's rules review together, and they are written at different times.
// Only the rules review was dated, with a date and a commit hash in small grey
// text, and a commit hash is shown nowhere else in the app. A run is what a
// person can look up: by the time it started, in the run list. So every part
// names its run by that time, written the same way the run list writes it, and
// says so in a banner when the board has been rebuilt since.

export type RunRef = {
  run_id: string;
  /** The time the run list shows for the run. */
  started: string | null;
  /** "pipeline stage0→stage8" for a run from the app, the command for one from a shell. */
  kind: string | null;
  status: string | null;
  source: string | null;
};

export type Source = {
  present: boolean;
  /** When the file was last written. */
  modified: string | null;
  /** The run that left the file as it is; null when no recorded run did. */
  run: RunRef | null;
  /** The newer run that rebuilt the board, when this has not seen it. */
  behind: RunRef | null;
};

export type PanelSource = Source & {
  /** The run whose reports the panel read. */
  read: RunRef | null;
  generated_at: string | null;
};

export type RulesSource = {
  present: boolean;
  reviewed_at: string | null;
  /** The run the review says it read the board of. */
  run: RunRef | null;
  behind: RunRef | null;
  /** The review cannot be placed before or after the newest build. */
  uncertain: boolean;
};

export type ReportRunsData = {
  /** The newest run that generated or routed the board. */
  built: RunRef | null;
  checks: Source;
  review: Source;
  panel: PanelSource;
  rules: RulesSource;
  /** The panel's reviewers' answers to the design rules, written by the same run. */
  rules_panel: PanelSource;
};

/** "the run of 2026-12-25_051312Z (pipeline stage0→stage8)". */
export function RunName({ run }: { run: RunRef }) {
  return (
    <>
      the run of <code className="run-stamp">{run.started ? stamp(run.started) : run.run_id}</code>
      {run.kind ? ` (${run.kind})` : ""}
    </>
  );
}

const UNFINISHED = new Set(["queued", "running", "cancelling"]);

/** The line at the top of the tab: which run built the board everything else is about. */
export function BuiltLine({ built }: { built: RunRef | null }) {
  if (!built) return null;
  return (
    <div className="report-run">
      <strong>Board</strong> {UNFINISHED.has(built.status ?? "") ? "being built by" : "built by"}{" "}
      <RunName run={built} />. Each part below says which run it is from.
    </div>
  );
}

/** One pipeline report: the run it is from, or a banner when the board has moved on. */
export function SourceLine({
  what,
  source,
  redo,
}: {
  what: string;
  source: Source | undefined;
  /** What to do about it, when it is behind. */
  redo: string;
}) {
  if (!source || !source.present) return null;
  const from = source.run ? (
    <>
      from <RunName run={source.run} />
    </>
  ) : (
    <>
      written <code className="run-stamp">{stamp(source.modified)}</code>, by no recorded run
    </>
  );
  if (source.behind)
    return (
      <div className="report-run behind" role="alert">
        <strong>
          {what}: {from}.
        </strong>{" "}
        The board was rebuilt by <RunName run={source.behind} />, which this has not seen. {redo}
      </div>
    );
  return (
    <div className="report-run">
      <strong>{what}:</strong> {from}.
    </div>
  );
}

export function PanelLine({ panel }: { panel: PanelSource | undefined }) {
  if (!panel || !panel.present) return null;
  const own = panel.run ? (
    <>
      Panel: <RunName run={panel.run} />.
    </>
  ) : (
    <>
      Panel report written{" "}
      <code className="run-stamp">{stamp(panel.generated_at ?? panel.modified)}</code>, by no
      recorded run.
    </>
  );
  const read = panel.read ? (
    <>
      {" "}
      It read the reports left by <RunName run={panel.read} />.
    </>
  ) : (
    " No recorded run wrote the reports it read."
  );
  if (panel.behind)
    return (
      <div className="report-run behind" role="alert">
        <strong>{own}</strong>
        {read} The board has since been rebuilt or reviewed again by{" "}
        <RunName run={panel.behind} />, which the panel has not seen. Its findings are about the
        earlier board; run the panel again.
      </div>
    );
  return (
    <div className="report-run">
      {own}
      {read}
    </div>
  );
}

/** The panel's answers to the design rules: the run that asked, the run whose
 *  reports they were answered from, and a banner when the board has moved on. */
export function RulesPanelLine({ source }: { source: PanelSource | undefined }) {
  if (!source || !source.present) return null;
  const own = source.run ? (
    <>
      Asked in <RunName run={source.run} />.
    </>
  ) : (
    <>
      Asked <code className="run-stamp">{stamp(source.generated_at ?? source.modified)}</code>, by
      no recorded run.
    </>
  );
  const read = source.read ? (
    <>
      {" "}
      The rules were answered from the reports left by <RunName run={source.read} />, and the
      design documents as they were then.
    </>
  ) : (
    " No recorded run wrote the reports the rules were answered from."
  );
  if (source.behind)
    return (
      <div className="report-run behind" role="alert">
        <strong>{own}</strong>
        {read} The board has since been rebuilt or reviewed again by{" "}
        <RunName run={source.behind} />, which these answers have not seen. They are about the
        earlier board; run the panel again.
      </div>
    );
  return (
    <div className="report-run">
      {own}
      {read}
    </div>
  );
}

/** A date written alone is shown as written; a date and time, as every other time here. */
function when(text: string): string {
  return text.trim().length <= 10 ? text.trim() : stamp(text);
}

export function RulesLine({
  rules,
  built,
}: {
  rules: RulesSource | undefined;
  built: RunRef | null | undefined;
}) {
  if (!rules || !rules.present) return null;
  const reviewed = rules.reviewed_at ? (
    <>
      Reviewed <code className="run-stamp">{when(rules.reviewed_at)}</code>
    </>
  ) : (
    <>Reviewed at a time the review does not record</>
  );
  const against = rules.run ? (
    <>
      {" "}
      against the board from <RunName run={rules.run} />.
    </>
  ) : (
    ". The review does not say which run's board it read."
  );
  if (rules.behind)
    return (
      <div className="report-run behind" role="alert">
        <strong>
          {reviewed}
          {against}
        </strong>{" "}
        The board was rebuilt by <RunName run={rules.behind} />, which this review has not seen. It
        describes the earlier board until it is redone.
      </div>
    );
  if (rules.uncertain && built)
    return (
      <div className="report-run behind" role="alert">
        <strong>
          {reviewed}
          {against}
        </strong>{" "}
        The board was last built by <RunName run={built} />, and the review records no time to
        place it before or after that. Treat it as describing an earlier board until it is redone.
      </div>
    );
  return (
    <div className="report-run">
      {reviewed}
      {against}
    </div>
  );
}
