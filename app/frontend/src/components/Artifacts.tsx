import { useEffect, useMemo, useState } from "react";
import { encodePath } from "../api";
import { Code, langOf } from "./Code";
import { JsonTree } from "./JsonTree";
import { Markdown } from "./Markdown";

/**
 * One pipeline output, rendered by type instead of dumped as raw text. The
 * list of them, grouped by run, is in Outputs.tsx.
 *
 * The pipeline's whole debugging model is "narrow to one stage, inspect
 * its artifact" — this tab is that model with eyes: Stage 0's warnings with
 * their file:line and fixes, the nets with their classes and the GPIO-map
 * findings, Stage 2's coverage verdict per part. Anything unrecognized falls
 * back to pretty text, so nothing is ever *invisible* here.
 */

export function human(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

// Files above this size get a download link instead of an inline render — a
// rotated .kicad_pcb can be megabytes, and nobody reads that in a side panel.
const MAX_INLINE = 1_500_000;

/** What the viewer needs to know about a file: where it is, how big, and its
 *  name with the board taken out (`nets.core.json` is `nets.json`), which is
 *  what decides the view. Matching the name as written is how every typed
 *  view was lost on a project with more than one board. */
export type Viewable = { path: string; size: number; plain: string };

/** `nets.core.json` → `nets.json`, `review.core/spice.json` → `review/spice.json`. */
export function plainName(path: string, board: string | null): string {
  if (!board) return path;
  const cut = path.indexOf("/");
  if (cut >= 0) {
    const head = path.slice(0, cut);
    return head.endsWith(`.${board}`) ? head.slice(0, -board.length - 1) + path.slice(cut) : path;
  }
  const dotted = `.${board}.`;
  const at = path.lastIndexOf(dotted);
  if (at > 0) return path.slice(0, at) + path.slice(at + dotted.length - 1);
  return path.endsWith(`.${board}`) ? path.slice(0, -board.length - 1) : path;
}

type Mode = "rendered" | "source";

function ModeToggle({
  mode,
  onMode,
  rendered,
}: {
  mode: Mode;
  onMode: (m: Mode) => void;
  rendered: string;
}) {
  return (
    <div className="view-toggle" role="group" aria-label="How to show this file">
      <button
        type="button"
        className={mode === "rendered" ? "on" : ""}
        aria-pressed={mode === "rendered"}
        onClick={() => onMode("rendered")}
      >
        {rendered}
      </button>
      <button
        type="button"
        className={mode === "source" ? "on" : ""}
        aria-pressed={mode === "source"}
        onClick={() => onMode("source")}
        title="The file's text, coloured"
      >
        Text
      </button>
    </div>
  );
}

export function ArtifactView({
  projectId,
  file,
  onGoTab,
}: {
  projectId: string;
  file: Viewable;
  /** Switch to another central tab, for "this is shown properly over there". */
  onGoTab?: (tab: "reports") => void;
}) {
  const url = `/api/projects/${projectId}/artifacts/${encodePath(file.path)}`;
  const [text, setText] = useState<string | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("rendered");
  const lang = langOf(file.path);

  useEffect(() => {
    if (file.size > MAX_INLINE) return;
    let live = true;
    setText(undefined);
    setError(null);
    fetch(url, { credentials: "same-origin" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`fetch failed: ${res.status}`);
        const body = await res.text();
        if (live) setText(body);
      })
      .catch((e) => live && setError((e as Error).message));
    return () => {
      live = false;
    };
  }, [url, file.size]);

  const data = useMemo(() => {
    if (lang !== "json" || text === undefined) return undefined;
    try {
      return JSON.parse(text);
    } catch {
      return undefined;
    }
  }, [lang, text]);

  if (file.size > MAX_INLINE)
    return (
      <div className="muted pad">
        {file.path} is {human(file.size)} — too large to show here.{" "}
        <a className="link" href={url} target="_blank" rel="noreferrer" title="The file as written, in a new tab">
          Open it in a new tab
        </a>
      </div>
    );
  if (error) return <div className="muted pad">{error}</div>;
  if (text === undefined) return <div className="muted pad">Loading…</div>;

  if (lang === "markdown")
    return (
      <>
        <ModeToggle mode={mode} onMode={setMode} rendered="Rendered" />
        {mode === "rendered" ? <Markdown text={text} /> : <Code text={text} lang="markdown" />}
      </>
    );

  if (data !== undefined) {
    const d = data as any;
    const typed = file.plain.startsWith("design_artifact.") ? (
      <DesignArtifactView d={d} />
    ) : file.plain === "nets.json" ? (
      <NetsView d={d} />
    ) : file.plain === "coverage_report.json" ? (
      <CoverageView d={d} />
    ) : null;
    const inReports = ["review_report.json", "validation_report.json", "review_panel.json"].includes(
      file.plain,
    );
    return (
      <>
        {inReports && (
          <div className="muted pad">
            The Reports tab shows this file as cards and tables.{" "}
            {onGoTab && (
              <button type="button" className="link" onClick={() => onGoTab("reports")}>
                Go to Reports
              </button>
            )}
          </div>
        )}
        <ModeToggle mode={mode} onMode={setMode} rendered={typed ? "Tables" : "Tree"} />
        {mode === "source" ? (
          <Code text={JSON.stringify(d, null, 2)} lang="json" />
        ) : (
          typed ?? <JsonTree data={d} />
        )}
      </>
    );
  }
  return <Code text={text} lang={lang} />;
}

// -- shared pieces ------------------------------------------------------------

// Stage 0 and Stage 4 warnings share a shape by design: code, summary, fix,
// and where in the markdown it came from. This is where the pipeline's
// no-silent-drops contract becomes something you can actually read.
function WarningsList({ warnings }: { warnings: any[] }) {
  if (!warnings || warnings.length === 0) return null;
  return (
    <section className="report-block">
      <h3>Findings ({warnings.length})</h3>
      <ul className="finding-list">
        {warnings.map((w, i) => (
          <li key={i}>
            <span className="sev warning" />
            <div>
              <code>{w.code}</code> {w.summary}
              {w.source_ref?.file && (
                <span className="muted small">
                  {" "}
                  — {w.source_ref.file}
                  {w.source_ref.line_start ? `:${w.source_ref.line_start}` : ""}
                </span>
              )}
              {w.fix && <div className="rec">{w.fix}</div>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Chips({ items }: { items: [string, number][] }) {
  return (
    <div className="chip-row">
      {items.map(([label, n]) => (
        <span key={label} className="chip">
          <span className="mono">{label}</span> {n}
        </span>
      ))}
    </div>
  );
}

// -- design_artifact.*.json ----------------------------------------------------

function DesignArtifactView({ d }: { d: any }) {
  const components: any[] = d.components ?? [];
  const connectors: any[] = d.connectors ?? [];
  const gpio: any[] = d.gpio_assignments ?? [];
  return (
    <div className="reports">
      <Chips
        items={[
          ["components", components.length],
          ["connectors", connectors.length],
          ["gpio rows", gpio.length],
          ["warnings", (d.warnings ?? []).length],
        ]}
      />
      <WarningsList warnings={d.warnings} />
      {connectors.length > 0 && (
        <section className="report-block">
          <h3>Connectors &amp; pinned parts</h3>
          {connectors.map((c) => (
            <Connector key={c.local_id} c={c} />
          ))}
        </section>
      )}
      {gpio.length > 0 && (
        <section className="report-block">
          <h3>GPIO assignments</h3>
          <div className="bom-scroll">
            <table className="bom-table">
              <thead>
                <tr><th>Host</th><th>Pin</th><th>Signal</th><th>Destination</th></tr>
              </thead>
              <tbody>
                {gpio.map((g, i) => (
                  <tr key={i}>
                    <td className="mono">{g.host}</td>
                    <td className="mono">{g.gpio}</td>
                    <td className="mono">{g.signal}</td>
                    <td className="small">{g.destination || <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {components.length > 0 && (
        <section className="report-block">
          <h3>Components</h3>
          <div className="bom-scroll">
            <table className="bom-table">
              <thead>
                <tr><th>Ref</th><th>Description</th><th>Part hint</th><th>Package</th></tr>
              </thead>
              <tbody>
                {components.map((c) => (
                  <tr key={c.local_id}>
                    <td className="mono">{c.local_id}</td>
                    <td className="small">{c.description}</td>
                    <td className="mono">{c.part_hint || <span className="muted">—</span>}</td>
                    <td className="small">{c.package_hint || <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function Connector({ c }: { c: any }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="issue-group">
      <button className="issue-head" onClick={() => setOpen((o) => !o)} title={open ? "Hide the pins" : "Show every pin Stage 0 read"}>
        <code>{c.local_id}</code>
        <span className="issue-count">{c.pin_count ?? c.pins?.length ?? 0} pins</span>
        <span className="issue-preview">{c.description ?? ""}</span>
        <span className="chevron">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="bom-scroll">
          <table className="bom-table">
            <thead>
              <tr><th>Pin</th><th>Signal</th><th>Function</th></tr>
            </thead>
            <tbody>
              {(c.pins ?? []).map((p: any, i: number) => (
                <tr key={i}>
                  <td className="mono">{p.pin}</td>
                  <td className="mono">{p.signal}</td>
                  <td className="small">{p.function || ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// -- nets.json ------------------------------------------------------------------

function NetsView({ d }: { d: any }) {
  const nets: any[] = d.nets ?? [];
  const [filter, setFilter] = useState("");
  const classes = useMemo(() => {
    const m = new Map<string, number>();
    for (const n of nets) m.set(n.class, (m.get(n.class) ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  }, [nets]);
  const shown = useMemo(() => {
    const q = filter.trim().toUpperCase();
    if (!q) return nets;
    return nets.filter(
      (n) =>
        n.name.toUpperCase().includes(q) ||
        n.class.toUpperCase().includes(q) ||
        n.members.some((m: any) => m.refdes.toUpperCase().includes(q)),
    );
  }, [nets, filter]);

  return (
    <div className="reports">
      <Chips items={[["nets", nets.length], ...classes]} />
      <WarningsList warnings={d.warnings} />
      <div className="bom-bar">
        <input
          placeholder="Filter by net, class, or refdes…"
          aria-label="Filter nets"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <span className="muted">
          {shown.length} of {nets.length} nets
        </span>
      </div>
      <div className="bom-scroll">
        <table className="bom-table">
          <thead>
            <tr><th>Net</th><th>Class</th><th>Members</th><th>Diff pair</th></tr>
          </thead>
          <tbody>
            {shown.map((n) => (
              <tr key={n.name}>
                <td className="mono">{n.name}</td>
                <td className="small">{n.class}</td>
                <td className="small mono">
                  {n.members.map((m: any) => `${m.refdes}.${m.pin}`).join("  ")}
                </td>
                <td className="mono small">{n.diff_pair_of || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// -- coverage_report.json ---------------------------------------------------------

function CoverageView({ d }: { d: any }) {
  const rows: any[] = d.rows ?? [];
  const s = d.summary ?? {};
  return (
    <div className="reports">
      <Chips
        items={[
          ["hit", s.hit ?? rows.filter((r) => r.status === "hit").length],
          ["needs_variant", s.needs_variant ?? rows.filter((r) => r.status === "needs_variant").length],
          ["miss", s.miss ?? rows.filter((r) => r.status === "miss").length],
        ]}
      />
      <div className="bom-scroll">
        <table className="bom-table">
          <thead>
            <tr><th>Ref</th><th>MPN</th><th>Status</th><th>Symbol</th><th>Footprint</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.local_id}>
                <td className="mono">{r.local_id}</td>
                <td className="mono small">{r.mpn}</td>
                <td>
                  <span className={`badge ${r.status === "hit" ? "ok" : r.status === "miss" ? "fail" : "warn"}`}>
                    {r.status}
                  </span>
                </td>
                <td className="small">
                  <Match m={r.symbol_match} />
                </td>
                <td className="small">
                  <Match m={r.footprint_match} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Match({ m }: { m: any }) {
  if (!m) return <span className="muted">none</span>;
  return (
    <span className="mono">
      {m.lib}:{m.name}
      {m.match_type === "fuzzy" && <span className="muted"> (fuzzy)</span>}
    </span>
  );
}
