import { useCallback, useEffect, useRef } from "react";
import { getJSON } from "./api";

// Noticing that a run has ended, whoever started it.
//
// The workbench re-fetched what it shows only when a run started from the
// stage runner in this browser tab finished: that component told the app, and
// nothing else did. A run started from run history, from the Release tab, in
// another tab or by a teammate ended without the Reports tab, the BOM or the
// file tree hearing of it, so they went on showing the run before until
// someone switched tabs and back.
//
// This reads the project's run list every few seconds, which is one small
// query, and says when a run that was going is no longer.

type RunRow = { id: string | number; running: boolean };

/**
 * Whether a run ended between two readings of the run list.
 *
 * A run counts when it is finished now and was either running before or not
 * in the list at all: a short run can start and end between two readings.
 * The first reading has nothing to compare with and reports nothing, or
 * opening a project would count every past run as just ended. `seen` holds
 * runs the caller has already been told about by other means.
 */
export function ended(
  before: RunRow[] | null,
  after: RunRow[],
  seen: ReadonlySet<string> = new Set(),
): boolean {
  if (before === null) return false;
  const was = new Map(before.map((r) => [String(r.id), r.running]));
  return after.some(
    (r) => !r.running && !seen.has(String(r.id)) && was.get(String(r.id)) !== false,
  );
}

/**
 * Call `onEnded` when a run of the project ends. Returns `seen`, to be called
 * with the id of a run whose end the caller has already handled (the stage
 * runner reports its own runs the moment they finish), so that run is not
 * reported a second time a few seconds later.
 */
export function useRunsEnded(
  projectId: string | null,
  onEnded: () => void,
  everyMs = 5000,
): (runId: string | null | undefined) => void {
  const callback = useRef(onEnded);
  callback.current = onEnded;
  const seen = useRef(new Set<string>());

  useEffect(() => {
    if (!projectId) return;
    let before: RunRow[] | null = null;
    let stopped = false;
    seen.current = new Set();
    const read = () => {
      // A tab nobody is looking at has nothing to refresh. The next reading
      // after it is shown again still compares against the last one taken.
      if (typeof document !== "undefined" && document.hidden) return;
      getJSON<RunRow[]>(`/api/projects/${projectId}/runs`)
        .then((rows) => {
          if (stopped || !Array.isArray(rows)) return;
          if (ended(before, rows, seen.current)) callback.current();
          before = rows;
        })
        .catch(() => {
          // The run list could not be read this time. The next reading
          // compares against the last good one, so nothing is lost.
        });
    };
    read();
    const timer = setInterval(read, everyMs);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [projectId, everyMs]);

  return useCallback((runId) => {
    if (runId) seen.current.add(String(runId));
  }, []);
}
