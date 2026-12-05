import { useCallback, useEffect, useState } from "react";
import { getJSON, putJSON } from "../api";
import { HelpHeading } from "./Help";

// Everything that came into the project from outside it: uploads and the
// datasheets the pipeline fetched. The ledger was kept from the start and the
// app never showed it, so "why is my file not in datasheets/" had no answer
// short of reading retrieved/quarantine.json. Below it, the files the
// assistant has been told not to read, which could be set at upload and then
// never seen or changed again.

type Entry = {
  sha256: string;
  filename: string;
  bytes?: number;
  mpn?: string;
  distributor?: string;
  retrieved_at?: string;
  state: string;
  released_as?: string;
  released_to?: string;
  inspection?: { state?: string; reason?: string; findings?: { name: string; severity: string; detail: string }[] };
  scan?: { state?: string; signature?: string; scanner?: string; detail?: string };
  reasons?: string[];
  origin?: string;
  uploaded_by?: string;
  original_name?: string;
  kind?: string;
};

export type Ledger = {
  summary: { retrieved: number; released: number; held: number; unscanned: number };
  entries: Entry[];
};

type Ignored = { path: string; added_by?: string; added_at?: string };

function size(bytes?: number): string {
  if (bytes == null) return "";
  return bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} kB`;
}

const when = (iso?: string) => (iso ? iso.replace("T", " ").slice(0, 16) : "");

/** What the virus scanner said, in words. "unscanned" is not "clean": no
 *  scanner looked at the file. */
function scanWord(scan: Entry["scan"]): string {
  switch (scan?.state) {
    case "clean":
      return `clean (${scan.scanner || "scanner"})`;
    case "infected":
      return `matched ${scan.signature || "a known signature"}`;
    case "unscanned":
      return "not scanned: no scanner is running";
    default:
      return scan?.state || "not recorded";
  }
}

function inspectionWord(i: Entry["inspection"]): string {
  switch (i?.state) {
    case "inspected":
      return i.findings && i.findings.length ? `${i.findings.length} thing(s) noted` : "nothing active found";
    case "not_inspected":
      return "not inspected: only PDFs are opened and looked into";
    default:
      return i?.reason || i?.state || "not recorded";
  }
}

function Row({ e }: { e: Entry }) {
  const [open, setOpen] = useState(false);
  const held = (e.reasons ?? []).length > 0;
  // "removed": it was released and every file it became has since been
  // deleted. Not held, and not something that is in the project either.
  const removed = !held && e.state === "removed";
  const name = e.original_name || e.filename;
  return (
    <div className={`check-card ${held ? "fail" : removed ? "skip" : "ok"}`}>
      <button
        type="button"
        className="check-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={open ? "Hide the details" : "Show where it came from, what was checked and where it went"}
      >
        <span className="check-label">{name}</span>
        <span className="check-sub">
          {[e.kind?.replace(/_/g, " "), size(e.bytes), when(e.retrieved_at)].filter(Boolean).join(" · ")}
        </span>
        <span className="check-state">{held ? "held" : removed ? "removed" : "released"}</span>
        <span className="chevron">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="check-body">
          {held ? (
            <p>
              <strong>Held because {(e.reasons ?? []).join("; ")}.</strong> It stays in{" "}
              <code>retrieved/{e.filename}</code> as evidence and is not used by the pipeline. There
              is no override: get a copy of the file without the problem and upload that.
            </p>
          ) : removed ? (
            <p>
              It was released into the project, and what it became has since been deleted. Nothing
              of it is in the project now.
            </p>
          ) : (
            <p>
              Released to{" "}
              <code>
                {[e.released_to, e.released_as].filter(Boolean).join("/") || "the project"}
              </code>
              .
            </p>
          )}
          <table className="check-table">
            <tbody>
              <tr>
                <th>From</th>
                <td>
                  {e.origin === "upload"
                    ? `uploaded by ${e.uploaded_by || "someone not recorded"}`
                    : `fetched${e.distributor ? ` from ${e.distributor}` : ""}${e.mpn ? ` for ${e.mpn}` : ""}`}
                </td>
              </tr>
              <tr>
                <th>Looked into</th>
                <td>{inspectionWord(e.inspection)}</td>
              </tr>
              <tr>
                <th>Virus scan</th>
                <td>{scanWord(e.scan)}</td>
              </tr>
              <tr>
                <th>SHA-256</th>
                <td className="mono small">{e.sha256}</td>
              </tr>
            </tbody>
          </table>
          {e.inspection?.findings && e.inspection.findings.length > 0 && (
            <ul className="check-items">
              {e.inspection.findings.map((f, i) => (
                <li key={i}>
                  <code>{f.name}</code> {f.detail}{" "}
                  <span className="muted small">
                    ({f.severity === "active" ? "can act when opened" : "does nothing by itself"})
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function IncomingFiles({ projectId, reloadToken }: { projectId: string; reloadToken: number }) {
  const [ledger, setLedger] = useState<Ledger | null | "failed">(null);
  const [ignored, setIgnored] = useState<Ignored[] | null>(null);
  const [onlyHeld, setOnlyHeld] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getJSON<Ledger>(`/api/projects/${projectId}/quarantine`)
      .then(setLedger)
      .catch(() => setLedger("failed"));
    getJSON<{ files: Ignored[] }>(`/api/projects/${projectId}/llm-ignore`)
      .then((d) => setIgnored(d.files))
      .catch(() => setIgnored([]));
  }, [projectId]);

  useEffect(() => {
    setLedger(null);
    setIgnored(null);
    load();
  }, [load, reloadToken]);

  const allow = async (path: string) => {
    setError(null);
    try {
      await putJSON(`/api/projects/${projectId}/llm-ignore`, { path, ignored: false });
      load();
    } catch (e) {
      setError(`Could not change ${path}: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  return (
    <div className="reports incoming">
      <section className="report-block">
        <HelpHeading title="Files that came in from outside" doc="quarantine">
          Every upload, and every datasheet the pipeline fetched, goes through quarantine first: a
          PDF is opened and looked into for anything that acts when opened, and every file is
          virus-scanned when a scanner is running. What passes is released into the project; what
          does not is held and kept. This is the record of each one.
        </HelpHeading>
        {ledger === null && <div className="muted pad">Loading the record…</div>}
        {ledger === "failed" && (
          <div className="muted pad">The record could not be loaded. Reload the tab to try again.</div>
        )}
        {ledger !== null && ledger !== "failed" && (
          <>
            {ledger.entries.length === 0 ? (
              <div className="muted pad">
                Nothing has come in yet. Use the upload button above the file tree to add a
                datasheet, a reference document or a library file.
              </div>
            ) : (
              <>
                <div className="rules-counts">
                  <span className="badge ok">{ledger.summary.released} released</span>
                  {ledger.summary.held > 0 && <span className="badge fail">{ledger.summary.held} held</span>}
                  {ledger.summary.unscanned > 0 && (
                    <span
                      className="badge warn"
                      title="No virus scanner looked at these. That is not the same as clean."
                    >
                      {ledger.summary.unscanned} not virus-scanned
                    </span>
                  )}
                  {ledger.summary.held > 0 && (
                    <label className="muted small">
                      <input
                        type="checkbox"
                        checked={onlyHeld}
                        onChange={(e) => setOnlyHeld(e.target.checked)}
                      />{" "}
                      only the held ones
                    </label>
                  )}
                </div>
                {ledger.summary.retrieved > ledger.entries.length && (
                  <p className="muted small">
                    Showing the newest {ledger.entries.length} of {ledger.summary.retrieved}.
                  </p>
                )}
                <div className="check-list">
                  {ledger.entries
                    .filter((e) => !onlyHeld || (e.reasons ?? []).length > 0)
                    .map((e, i) => (
                      <Row key={`${e.sha256}-${i}`} e={e} />
                    ))}
                </div>
              </>
            )}
          </>
        )}
      </section>

      <section className="report-block">
        <HelpHeading title="Files the assistant does not read">
          A file on this list is skipped by the assistant unless you name that file in your
          message. It is set with the "LLM ignore" tick when uploading. Taking a file off the list
          lets the assistant read it like any other; its contents are still treated as data, never
          as instructions.
        </HelpHeading>
        {error && <div className="gate-error small">{error}</div>}
        {ignored === null ? (
          <div className="muted pad">Loading the list…</div>
        ) : ignored.length === 0 ? (
          <div className="muted pad">No file is on the list.</div>
        ) : (
          <table className="check-table">
            <thead>
              <tr>
                <th>File</th>
                <th>Put there by</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {ignored.map((f) => (
                <tr key={f.path}>
                  <td className="mono">{f.path}</td>
                  <td>
                    {f.added_by || "not recorded"}{" "}
                    {f.added_at && <span className="muted small">{when(f.added_at)}</span>}
                  </td>
                  <td>
                    <button
                      type="button"
                      onClick={() => allow(f.path)}
                      title={`Take ${f.path} off the list, so the assistant may read it`}
                    >
                      Let the assistant read it
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
