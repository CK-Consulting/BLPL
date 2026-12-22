import { useEffect, useState, type ReactNode } from "react";
import { ruleHelp } from "./ruleHelp";
import { encodePath, getJSON } from "../api";
import { boardArtifact } from "../board";
import { HelpHeading } from "./Help";
import { AcceptFindingDialog, type FindingRef } from "./AcceptFinding";

// The Stage 7 checks and the simulation, each as a card that opens.
//
// They used to be pills: a name, pass or fail, and a count. Everything behind
// the count — which violation, on which pad, which waiver and why, which
// subcircuit warned — was in files under .pipeline/, a folder the tree hides
// and whose layout is only in the documentation. A count nobody can open is a
// verdict without evidence, so each card now carries its own detail, says in
// one line what the check is, and names the file it read with a way to open it.

type Sev = "error" | "warning" | "info";

type Waiver = {
  description?: string;
  type?: string;
  rule_id?: string;
  components?: string[];
  accepted_reason?: string;
  /** Who accepted it and when, where the entry says. */
  accepted_by?: string;
  accepted_on?: string;
  /** For an accepted error: why it is there and what leaving it risks. */
  assessment?: string;
  severity?: Sev;
};

export type Check = {
  ok: boolean;
  /** pass, warning or fail, where the report has it: an older one only has `ok`. */
  state?: "pass" | "warning" | "fail";
  warning_count?: number;
  error_count?: number;
  skipped: boolean;
  reason?: string;
  note?: string;
  exit_code?: number;
  stdout_tail?: string;
  stderr_tail?: string;
  violation_count?: number;
  unconnected_count?: number;
  schematic_parity_count?: number;
  accepted?: Waiver[];
  accepted_count?: number;
  open_connections?: { count?: number; by_kind?: Record<string, number>; error?: string };
  results?: {
    file: string;
    ok: boolean;
    /** What the checker said, where the report has it: an older one only has `ok`. */
    state?: "pass" | "violations" | "unreadable";
    rules?: string[];
    reason?: string;
    exit_code?: number;
    stdout_tail?: string;
    stderr_tail?: string;
  }[];
};

export type Validation = {
  ok: boolean;
  state?: "pass" | "warning" | "fail";
  klc_symbols?: Check;
  /** The project's own symbols. Reported, never part of the verdict. */
  klc_project_symbols?: Check;
  erc?: Check;
  drc?: Check;
  coverage?: Check & { total?: number; hit?: number; needs_variant?: number; miss?: number };
};

// Simulation has four outcomes, not two, and the three that are not "it passed"
// all look like silence if you only count failures: nobody ran it, nothing was
// simulatable, or every testbench ran and measured nothing.
export type Simulation = {
  ok?: boolean;
  skipped?: boolean;
  nothing_to_simulate?: boolean;
  nothing_measured?: boolean;
  reason?: string;
  headline?: string;
  simulator?: string;
  parasitics?: boolean;
  parasitics_note?: string;
  counts?: { total: number; pass: number; warn: number; fail: number; skip: number };
};

/** One item kicad-cli reports: a violation, an unconnected pair, a parity error. */
type KicadItem = {
  description: string;
  severity?: Sev;
  type: string;
  items?: { description: string; pos?: { x: number; y: number } }[];
};
type ErcReport = {
  source?: string;
  sheets?: { path?: string; violations?: KicadItem[] }[];
  /** Older kicad-cli wrote the list at the top level, with no sheets. */
  violations?: KicadItem[];
};
type DrcReport = {
  source?: string;
  violations?: KicadItem[];
  unconnected_items?: KicadItem[];
  schematic_parity?: KicadItem[];
};
type OpenConnections = {
  count: number;
  by_kind?: Record<string, number>;
  items?: {
    net: string;
    kind: string;
    reason: string;
    distance_mm?: number;
    fix?: string;
    ends?: { what: string }[];
  }[];
};
type CoverageReport = {
  rows?: {
    local_id: string;
    mpn?: string;
    status: string;
    symbol_query?: string;
    footprint_query?: string;
  }[];
};
type SpiceReport = {
  simulation_results?: {
    subcircuit_type: string;
    reference?: string;
    rail?: string;
    status: string;
    note?: string;
    model_note?: string;
    components?: string[];
    expected?: Record<string, unknown>;
    simulated?: Record<string, unknown>;
    delta?: Record<string, unknown>;
  }[];
};

type Ctx = {
  projectId: string;
  board: string | null;
  /** Open a project file in the central panel; absent where nothing can. */
  onOpenFile?: (path: string) => void;
  /** Take the validation report after a finding was accepted. Without it the
   *  cards are read-only and offer no accepting. */
  onValidation?: (validation: Validation) => void;
};

type State = "ok" | "warn" | "fail" | "skip";
const STATE_WORD: Record<State, string> = { ok: "pass", warn: "warning", fail: "fail", skip: "skipped" };

function CheckCard({
  label,
  state,
  stateWord,
  sub,
  what,
  children,
}: {
  label: string;
  state: State;
  stateWord?: string;
  sub?: string;
  /** One sentence on what this check is, for someone who has not met it. */
  what: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className={`check-card ${state}`}>
      <button
        type="button"
        className="check-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={open ? `Hide the ${label} detail` : `Show what ${label} checked and what it found`}
      >
        <span className="check-name">{label}</span>
        <span className="check-state">{stateWord ?? STATE_WORD[state]}</span>
        {sub && <span className="check-sub">{sub}</span>}
        <span className="chevron">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="check-body">
          <p className="muted small">{what}</p>
          {children}
        </div>
      )}
    </div>
  );
}

/** Fetch one pipeline file while its card is open. "missing" is an answer. */
function useArtifact<T>(ctx: Ctx, name: string): T | null | "missing" {
  const [data, setData] = useState<T | null | "missing">(null);
  const file = artifactName(name, ctx.board);
  useEffect(() => {
    let live = true;
    setData(null);
    getJSON<T>(`/api/projects/${ctx.projectId}/artifacts/${encodePath(file)}`)
      .then((d) => live && setData(d))
      .catch(() => live && setData("missing"));
    return () => {
      live = false;
    };
  }, [ctx.projectId, file]);
  return data;
}

/**
 * Where a pipeline file is for a board. Top-level reports carry the board in
 * the filename; Stage 8's analyzer folder carries it in the folder name
 * (`review/spice.json` is `review.core/spice.json`).
 */
export function artifactName(name: string, board: string | null): string {
  const cut = name.indexOf("/");
  if (cut < 0) return boardArtifact(name, board);
  return `${board ? `${name.slice(0, cut)}.${board}` : name.slice(0, cut)}${name.slice(cut)}`;
}

function FileLink({ ctx, name, label }: { ctx: Ctx; name: string; label?: string }) {
  const file = artifactName(name, ctx.board);
  const path = `.pipeline/${file}`;
  return (
    <div className="check-file muted small">
      {label ?? "Read from"} <code>{path}</code>
      {ctx.onOpenFile && (
        <>
          {" "}
          <button
            type="button"
            className="link"
            onClick={() => ctx.onOpenFile!(path)}
            title={`Open ${file} in the View / Edit tab`}
          >
            open the file
          </button>
        </>
      )}
    </div>
  );
}

function Tail({ label, text }: { label: string; text?: string }) {
  if (!text || !text.trim()) return null;
  return (
    <details className="check-group">
      <summary>{label}</summary>
      <pre className="log">{text}</pre>
    </details>
  );
}

/** What a violation type means and what settles it, where that can be said
 *  without knowing the design (ruleHelp.ts). */
export function TypeHelp({ type }: { type: string | undefined }) {
  const help = ruleHelp(type);
  if (!help) return null;
  return (
    <p className="rule-help small">
      <strong>What it means:</strong> {help.means} <strong>What to do:</strong> {help.fix}
    </p>
  );
}

/** A violation as the acceptance endpoints name it: by what it says. */
function refOf(check: "erc" | "drc", it: KicadItem): FindingRef {
  return { check, type: it.type, items: (it.items ?? []).map((p) => p.description) };
}

function sameFinding(a: FindingRef, w: Waiver & { items?: { description: string }[] }): boolean {
  const said = (w.items ?? []).map((p) => p.description);
  return w.type === a.type && said.length === a.items.length && said.every((d, i) => d === a.items[i]);
}

/** kicad-cli items grouped by their type, the way they are triaged.
 *  With `accept`, each one can be accepted: only the violations get it, never
 *  an open connection or a schematic mismatch, which nothing may waive. */
function ItemGroups({
  items,
  unit,
  accept,
}: {
  items: KicadItem[];
  unit: string;
  accept?: { check: "erc" | "drc"; ctx: Ctx };
}) {
  const [accepting, setAccepting] = useState<FindingRef | null>(null);
  if (items.length === 0) return null;
  const groups = new Map<string, KicadItem[]>();
  for (const it of items) (groups.get(it.type) ?? groups.set(it.type, []).get(it.type)!).push(it);
  const ordered = [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
  return (
    <div className="check-groups">
      {ordered.map(([type, list]) => (
        <details key={type} className="check-group">
          <summary>
            <span className={`sev ${list[0].severity ?? "error"}`} />
            <code>{type}</code> <span className="issue-count">{list.length}</span>{" "}
            <span className="muted small">{list[0].description}</span>
          </summary>
          <TypeHelp type={type} />
          <ul className="check-items">
            {list.map((it, i) => (
              <li key={i}>
                {(it.items ?? []).map((part, j) => (
                  <div key={j}>
                    {part.description}
                    {part.pos && (
                      <span className="muted small mono">
                        {" "}
                        @ {part.pos.x}, {part.pos.y} {unit}
                      </span>
                    )}
                  </div>
                ))}
                {(it.items ?? []).length === 0 && <div>{it.description}</div>}
                {accept?.ctx.onValidation && (
                  <button
                    type="button"
                    className="link small"
                    onClick={() => setAccepting(refOf(accept.check, it))}
                    title={
                      (it.severity ?? "error") === "warning"
                        ? "Accept this warning as intended: your name, the date and your reason go in project.yaml"
                        : "Accept this error as it is: needs an assessment, your reason and your confirmation"
                    }
                  >
                    {(it.severity ?? "error") === "warning" ? "Accept…" : "Accept this error…"}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </details>
      ))}
      {accepting && accept && (
        <AcceptFindingDialog<Validation>
          projectId={accept.ctx.projectId}
          board={accept.ctx.board}
          finding={accepting}
          onAccepted={(v) => v && accept.ctx.onValidation?.(v)}
          onClose={() => setAccepting(null)}
        />
      )}
    </div>
  );
}

/** The violations nobody has accepted: the ones still to fix or accept. */
function stillOpen(items: KicadItem[], check: "erc" | "drc", accepted?: Waiver[]): KicadItem[] {
  if (!accepted || accepted.length === 0) return items;
  return items.filter((it) => !accepted.some((w) => sameFinding(refOf(check, it), w)));
}

function Waivers({ waivers }: { waivers?: Waiver[] }) {
  if (!waivers || waivers.length === 0) return null;
  return (
    <details className="check-group">
      <summary>
        {waivers.length} accepted in project.yaml{" "}
        <span className="muted small">— counted above, not failing the check</span>
      </summary>
      <ul className="check-items">
        {waivers.map((w, i) => (
          <li key={i}>
            <div>
              <code>{w.rule_id ?? w.type}</code>{" "}
              {w.components && w.components.length > 0 && (
                <span className="muted small mono">{w.components.join(", ")}</span>
              )}
            </div>
            <div>{w.description}</div>
            <TypeHelp type={w.type} />
            <div className="rec">Accepted because: {w.accepted_reason || "no reason recorded"}</div>
            {(w.accepted_by || w.accepted_on) && (
              <div className="muted small">
                Accepted{w.accepted_by ? ` by ${w.accepted_by}` : ""}
                {w.accepted_on ? ` on ${w.accepted_on}` : ""}
                {w.severity === "error" ? " — KiCad rates this an error" : ""}
              </div>
            )}
            {w.assessment && (
              <details className="check-group">
                <summary>Assessment</summary>
                <div className="assessment">{w.assessment}</div>
              </details>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

/** What kicad-cli said when it produced no report to read. */
function ToolOutput({ c }: { c: Check }) {
  return (
    <>
      <Tail label={`kicad-cli output (exit code ${c.exit_code ?? "?"})`} text={c.stdout_tail} />
      <Tail label="kicad-cli errors" text={c.stderr_tail} />
    </>
  );
}

function KlcFiles({ results }: { results: NonNullable<Check["results"]> }) {
  return (
    <ul className="check-items">
      {results.map((r) => {
        const state = r.state ?? (r.ok ? "pass" : "violations");
        return (
          <li key={r.file}>
            <details className="check-group" open={false}>
              <summary>
                <span className={`badge ${state === "pass" ? "ok" : state === "unreadable" ? "warn" : "fail"}`}>
                  {state === "pass" ? "pass" : state === "unreadable" ? "not checked" : "does not follow KLC"}
                </span>{" "}
                <code>{r.file.split("/").pop()}</code>
                {r.rules && r.rules.length > 0 && (
                  <span className="muted small mono"> {r.rules.join(", ")}</span>
                )}
              </summary>
              {state === "unreadable" ? (
                <p>
                  The checker could not read this file: {r.reason || "no reason given"}. A symbol
                  library saved by an older KiCad stops it; open the library in KiCad's symbol
                  editor and save it to bring it up to date.
                </p>
              ) : state === "pass" ? (
                <p className="muted small">Nothing to report.</p>
              ) : (
                <pre className="log">{(r.stdout_tail || r.stderr_tail || "").trim()}</pre>
              )}
            </details>
          </li>
        );
      })}
    </ul>
  );
}

function KlcDetail({ c, project }: { c: Check; project?: Check }) {
  const generated = c.results ?? [];
  const mine = project?.results ?? [];
  return (
    <>
      <h4>Symbols the pipeline generated</h4>
      {c.skipped ? (
        <p>Not run: {c.reason}</p>
      ) : generated.length === 0 ? (
        <p>
          None. Stage 3 generates a symbol only for a part with no library symbol (in{" "}
          <code>generated/symbols/</code>). A failure here fails validation.
        </p>
      ) : (
        <KlcFiles results={generated} />
      )}
      {project && (
        <>
          <h4>The project's own symbols</h4>
          {project.skipped ? (
            <p>Not run: {project.reason}</p>
          ) : mine.length === 0 ? (
            <p>
              None in <code>libraries/symbols/</code>.
            </p>
          ) : (
            <>
              <p className="muted small">
                For information: these never fail validation. KiCad's convention is the bar for
                KiCad's own library, and a vendor's symbol drawn its own way is still the right
                symbol. Open a file to read what the checker said about each rule.
              </p>
              <KlcFiles results={mine} />
            </>
          )}
        </>
      )}
    </>
  );
}

function ErcDetail({ c, ctx }: { c: Check; ctx: Ctx }) {
  const report = useArtifact<ErcReport>(ctx, "erc_report.json");
  if (c.skipped) return <p>Not run: {c.reason}</p>;
  if (report === null) return <p className="muted">Loading the ERC report…</p>;
  if (report === "missing")
    return (
      <>
        <p>
          kicad-cli wrote no ERC report, which usually means it could not load the schematic. Its
          own output is the only explanation:
        </p>
        <ToolOutput c={c} />
      </>
    );
  const all = [
    ...(report.violations ?? []),
    ...(report.sheets ?? []).flatMap((s) => s.violations ?? []),
  ];
  return (
    <>
      {report.source && (
        <p className="muted small">
          Schematic checked: <code>{report.source}</code>
        </p>
      )}
      {all.length === 0 && <p>No violations.</p>}
      <ItemGroups items={stillOpen(all, "erc", c.accepted)} unit="(sheet position)" accept={{ check: "erc", ctx }} />
      <Waivers waivers={c.accepted} />
      <FileLink ctx={ctx} name="erc_report.json" />
    </>
  );
}

function DrcDetail({ c, ctx }: { c: Check; ctx: Ctx }) {
  const report = useArtifact<DrcReport>(ctx, "drc_report.json");
  const open = useArtifact<OpenConnections>(ctx, "open_connections.json");
  if (c.skipped) return <p>Not run: {c.reason}</p>;
  if (report === null) return <p className="muted">Loading the DRC report…</p>;
  if (report === "missing")
    return (
      <>
        <p>kicad-cli wrote no DRC report. Its own output is the only explanation:</p>
        <ToolOutput c={c} />
      </>
    );
  const violations = report.violations ?? [];
  const toSettle = stillOpen(violations, "drc", c.accepted);
  const parity = report.schematic_parity ?? [];
  const unconnected = report.unconnected_items ?? [];
  const openItems = open && open !== "missing" ? open.items ?? [] : [];
  const kinds = c.open_connections?.by_kind ?? {};
  return (
    <>
      {report.source && (
        <p className="muted small">
          Board checked: <code>{report.source}</code>
        </p>
      )}
      {violations.length + parity.length + unconnected.length === 0 && <p>No violations.</p>}
      {toSettle.length > 0 && (
        <h4>
          Rule violations ({toSettle.length})
          {c.state && (
            <span className="muted small">
              {" "}
              — {c.error_count ? `${c.error_count} rated an error, which fails the check` : "warnings only, which do not fail the check"}
            </span>
          )}
        </h4>
      )}
      <ItemGroups items={toSettle} unit="mm" accept={{ check: "drc", ctx }} />
      {parity.length > 0 && (
        <>
          <h4>Board and schematic disagree ({parity.length})</h4>
          <ItemGroups items={parity} unit="mm" />
        </>
      )}
      {unconnected.length > 0 && (
        <>
          <h4>
            Open connections ({unconnected.length})
            {Object.keys(kinds).length > 0 && (
              <span className="muted small">
                {" "}
                —{" "}
                {Object.entries(kinds)
                  .map(([k, n]) => `${n} ${k}`)
                  .join(", ")}
              </span>
            )}
          </h4>
          {openItems.length > 0 ? (
            <OpenConnectionGroups items={openItems} />
          ) : (
            <ItemGroups items={unconnected} unit="mm" />
          )}
        </>
      )}
      <Waivers waivers={c.accepted} />
      <FileLink ctx={ctx} name="drc_report.json" />
      {openItems.length > 0 && (
        <FileLink ctx={ctx} name="open_connections.json" label="Open connections explained in" />
      )}
    </>
  );
}

/** Open connections by net: a rail open in twelve places is one thing to fix. */
function OpenConnectionGroups({ items }: { items: NonNullable<OpenConnections["items"]> }) {
  const nets = new Map<string, typeof items>();
  for (const it of items) (nets.get(it.net) ?? nets.set(it.net, []).get(it.net)!).push(it);
  const ordered = [...nets.entries()].sort((a, b) => b[1].length - a[1].length);
  return (
    <div className="check-groups">
      {ordered.map(([net, list]) => (
        <details key={net} className="check-group">
          <summary>
            <code>{net}</code> <span className="issue-count">{list.length}</span>{" "}
            <span className="muted small">{list[0].kind}</span>
          </summary>
          <ul className="check-items">
            {list.map((it, i) => (
              <li key={i}>
                <div>{(it.ends ?? []).map((e) => e.what).join("  ↔  ")}</div>
                {it.distance_mm != null && (
                  <div className="muted small">{it.distance_mm} mm apart</div>
                )}
                {it.fix && <div className="rec">{it.fix}</div>}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </div>
  );
}

function CoverageDetail({ c, ctx }: { c: NonNullable<Validation["coverage"]>; ctx: Ctx }) {
  const report = useArtifact<CoverageReport>(ctx, "coverage_report.json");
  if (c.skipped) return <p>Not run: {c.reason}</p>;
  if (report === null) return <p className="muted">Loading the coverage report…</p>;
  if (report === "missing") return <p>No coverage report on disk — run Stage 2.</p>;
  const open = (report.rows ?? []).filter((r) => r.status !== "hit");
  return (
    <>
      {open.length === 0 ? (
        <p>Every part resolved to a library symbol and footprint.</p>
      ) : (
        <table className="check-table">
          <thead>
            <tr>
              <th>Part</th>
              <th>MPN</th>
              <th>Status</th>
              <th>Symbol asked for</th>
              <th>Footprint asked for</th>
            </tr>
          </thead>
          <tbody>
            {open.map((r) => (
              <tr key={r.local_id}>
                <td className="mono">{r.local_id}</td>
                <td className="mono">{r.mpn}</td>
                <td>
                  <span className={`badge ${r.status === "miss" ? "fail" : "warn"}`}>
                    {r.status === "needs_variant" ? "needs a variant" : r.status}
                  </span>
                </td>
                <td className="mono">{r.symbol_query}</td>
                <td className="mono">{r.footprint_query}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <FileLink ctx={ctx} name="coverage_report.json" />
    </>
  );
}

function countLabel(c: Check): string {
  const parts: string[] = [];
  if (c.state && c.warning_count != null) {
    // What is left, by what it does to the verdict; the accepted ones follow.
    const errors = (c.error_count ?? 0) - (c.unconnected_count ?? 0) - (c.schematic_parity_count ?? 0);
    if (errors > 0) parts.push(`${errors} error${errors === 1 ? "" : "s"}`);
    if (c.warning_count) parts.push(`${c.warning_count} warning${c.warning_count === 1 ? "" : "s"}`);
  } else if (c.violation_count) parts.push(`${c.violation_count} violations`);
  if (c.accepted_count) parts.push(`${c.accepted_count} accepted`);
  if (c.unconnected_count) parts.push(`${c.unconnected_count} unconnected`);
  if (c.schematic_parity_count) parts.push(`${c.schematic_parity_count} schematic mismatches`);
  return parts.join(" · ");
}

/** "2 generated pass · 11 project symbols: 7 off convention, 4 not checked". */
function klcSummary(c: Check, project?: Check): string {
  const parts: string[] = [];
  const gen = c.results ?? [];
  parts.push(gen.length ? `${gen.filter((r) => r.ok).length}/${gen.length} generated pass` : "no generated symbols");
  const mine = project?.results ?? [];
  if (mine.length) {
    const off = mine.filter((r) => (r.state ?? (r.ok ? "pass" : "violations")) === "violations").length;
    const unread = mine.filter((r) => r.state === "unreadable").length;
    const bits = [off ? `${off} off convention` : "", unread ? `${unread} not checked` : ""].filter(Boolean);
    parts.push(`${mine.length} project symbol${mine.length === 1 ? "" : "s"}${bits.length ? `: ${bits.join(", ")}` : " pass"}`);
  }
  return parts.join(" · ");
}

function stateOf(c: Check): State {
  if (c.skipped) return "skip";
  // A warning is a pass with something left to look at: its own colour and
  // word, so that neither "pass" nor "fail" has to stand in for it.
  if (c.state === "warning" && c.ok) return "warn";
  return c.ok ? "ok" : "fail";
}

export function ValidationCards({
  validation,
  ...ctx
}: Ctx & { validation: Validation | null | "missing" }) {
  if (validation === null) return <div className="muted pad">Loading validation…</div>;
  if (validation === "missing")
    return <div className="muted pad">No validation yet — run <code>stage7</code>.</div>;

  const { klc_symbols: klc, erc, drc, coverage: cov } = validation;
  return (
    <section className="report-block">
      <HelpHeading title="Validation (Stage 7)" doc="stage7">
        Whether KiCad accepts what BLPL wrote: library checks on the symbols, the electrical rules on the schematic, the design rules on the board. A pass here means a legal KiCad project, not a good design.
      </HelpHeading>
      <div className="check-list">
        {klc && (
          <CheckCard
            label="KLC"
            state={stateOf(klc)}
            sub={klc.skipped ? klc.reason : klcSummary(klc, validation.klc_project_symbols)}
            what="KiCad Library Convention check: KiCad's own rules for how a symbol is drawn and named. Run on the symbols the pipeline generated, which must pass, and on the project's own, for information."
          >
            <KlcDetail c={klc} project={validation.klc_project_symbols} />
          </CheckCard>
        )}
        {erc && (
          <CheckCard
            label="ERC"
            state={stateOf(erc)}
            sub={erc.skipped ? erc.reason : countLabel(erc)}
            what="Electrical rules check on the schematic, by kicad-cli: pins that conflict, inputs nothing drives, power pins with no source."
          >
            <ErcDetail c={erc} ctx={ctx} />
          </CheckCard>
        )}
        {drc && (
          <CheckCard
            label="DRC"
            state={stateOf(drc)}
            sub={drc.skipped ? drc.reason : countLabel(drc)}
            what="Design rules check on the board, by kicad-cli: clearances, track widths, courtyards, connections not yet routed, and whether the board still matches the schematic."
          >
            <DrcDetail c={drc} ctx={ctx} />
          </CheckCard>
        )}
        {cov && (
          <CheckCard
            label="Coverage"
            state={stateOf(cov)}
            sub={
              cov.skipped
                ? cov.reason
                : cov.total != null
                  ? `${cov.hit}/${cov.total} hit · ${cov.miss} miss${
                      cov.needs_variant ? ` · ${cov.needs_variant} need a variant` : ""
                    }`
                  : ""
            }
            what="How many BOM parts resolved to a real library symbol and footprint (Stage 2). A miss becomes a placeholder part on the board."
          >
            <CoverageDetail c={cov} ctx={ctx} />
          </CheckCard>
        )}
      </div>
    </section>
  );
}

/** A subcircuit's numbers, as the simulator named them: `fc_hz: 1012`. */
function Values({ v }: { v?: Record<string, unknown> }) {
  const entries = Object.entries(v ?? {});
  if (entries.length === 0) return <span className="muted">—</span>;
  return (
    <>
      {entries.map(([k, val]) => (
        <div key={k} className="mono">
          {k}: {typeof val === "object" ? JSON.stringify(val) : String(val)}
        </div>
      ))}
    </>
  );
}

function SimulationDetail({ sim, ctx }: { sim: Simulation; ctx: Ctx }) {
  const report = useArtifact<SpiceReport>(ctx, "review/spice.json");
  const rows = report && report !== "missing" ? report.simulation_results ?? [] : [];
  return (
    <>
      {(sim.headline || sim.reason) && <p>{sim.headline || sim.reason}</p>}
      {sim.parasitics_note && <p className="muted small">{sim.parasitics_note}</p>}
      {report === null && <p className="muted">Loading the simulation results…</p>}
      {rows.length > 0 && (
        <table className="check-table">
          <thead>
            <tr>
              <th>Parts</th>
              <th>Subcircuit</th>
              <th>Rail</th>
              <th>Result</th>
              <th>Expected</th>
              <th>Simulated</th>
              <th>Difference</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td className="mono">{r.reference ?? (r.components ?? []).join("/")}</td>
                <td>{r.subcircuit_type}</td>
                <td className="mono">{r.rail}</td>
                <td>
                  <span
                    className={`badge ${
                      r.status === "pass" ? "ok" : r.status === "fail" ? "fail" : "warn"
                    }`}
                  >
                    {r.status}
                  </span>
                </td>
                <td><Values v={r.expected} /></td>
                <td><Values v={r.simulated} /></td>
                <td><Values v={r.delta} /></td>
                <td>
                  {r.note}
                  {r.model_note && <div className="muted small">Model: {r.model_note}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {report !== null && report !== "missing" && <FileLink ctx={ctx} name="review/spice.json" />}
    </>
  );
}

export function SimulationCard({
  simulation: sim,
  ...ctx
}: Ctx & { simulation: Simulation | undefined }) {
  if (!sim) return null;

  // The banner above says "no blockers" off placeholder and emitter counts
  // alone. Analog correctness is not in that verdict, so an unrun simulation
  // has to say so here rather than leaving the page reading as a clean pass.
  // The same for a run that failed outright: ok false with no counts used to
  // read as a pass with zeros.
  const c = sim.counts;
  const unverified =
    sim.skipped || sim.nothing_to_simulate || sim.nothing_measured || (sim.ok === false && !c);
  const state: State = unverified ? "skip" : c && c.fail > 0 ? "fail" : "ok";

  return (
    <section className="report-block">
      <HelpHeading title="Simulation (SPICE)" doc="simulation">
        Stage 8 simulates the circuits it recognises. Only a simulated result is verification; a part with no model, or a circuit it could not find, is reported as not checked and never as passed.
      </HelpHeading>
      <div className="check-list">
        <CheckCard
          label={sim.simulator ? sim.simulator.split("/").pop()! : "SPICE"}
          state={state}
          stateWord={unverified ? "nothing verified" : undefined}
          sub={
            unverified
              ? sim.headline || sim.reason || "Simulation did not run."
              : `${c?.total ?? 0} subcircuits ${
                  sim.parasitics ? "with PCB parasitics" : "on ideal nets"
                } — ${c?.pass ?? 0} pass, ${c?.warn ?? 0} warn, ${c?.fail ?? 0} fail, ${
                  c?.skip ?? 0
                } skip`
          }
          what="Each subcircuit the review recognised (a regulator, a filter, a decoupling group) is simulated in ngspice and compared with what the design expects."
        >
          <SimulationDetail sim={sim} ctx={ctx} />
        </CheckCard>
      </div>
    </section>
  );
}

/** Stage 8's record of the populated board's STEP file (review_report.models). */
export type Models = {
  skipped?: boolean;
  ok?: boolean;
  reason?: string;
  step?: string | null;
  bytes?: number;
  summary?: { parts: number; ok: number; missing_file: number; no_model: number; none_needed: number };
  without_a_body?: { ref: string; footprint: string; state: "missing_file" | "no_model"; model: string | null }[];
};

function megabytes(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function ModelsCard({ models, ...ctx }: Ctx & { models: Models | undefined }) {
  if (!models) return null;
  const s = models.summary;
  const missing = models.without_a_body ?? [];
  const withBody = s ? s.parts - s.none_needed : 0;
  // Not a pass or a fail of the board: a part with no model is a part the
  // enclosure cannot be designed around yet. So the word says what is true
  // of the file, and only a file that was not written at all reads as fail.
  const state: State = models.skipped ? "skip" : !models.step ? "fail" : "ok";
  const word = models.skipped
    ? "not exported"
    : !models.step
      ? "no file"
      : missing.length
        ? `${missing.length} without a body`
        : "complete";
  const file = models.step ? `/api/projects/${ctx.projectId}/artifacts/${encodePath(models.step)}` : null;

  return (
    <section className="report-block">
      <HelpHeading title="Board in 3D" doc="board3d">
        The populated board as a STEP file for mechanical CAD, and the parts that have no 3D body in it yet.
      </HelpHeading>
      <div className="check-list">
        <CheckCard
          label="STEP"
          state={state}
          stateWord={word}
          sub={
            models.skipped || !models.step
              ? models.reason || ""
              : `${s?.ok ?? 0} of ${withBody} parts have a 3D model`
          }
          what="The populated board as one STEP file, every part where the layout put it. Open it in Fusion or any mechanical CAD to design the enclosure around the real part shapes."
        >
          {file && (
            <p>
              <a className="link" href={file} download={models.step ?? undefined} title="Save the STEP file">
                Download {models.step}
              </a>{" "}
              {models.bytes ? <span className="muted small">({megabytes(models.bytes)})</span> : null}
            </p>
          )}
          {missing.length > 0 && (
            <>
              <p>
                These parts are not in the file. Give each a model: upload the STEP as a 3D model
                (the upload button above the file tree), then name it for the part under{" "}
                <strong>3D models</strong> in Project settings → Board → All settings.
              </p>
              <table className="check-table">
                <thead>
                  <tr>
                    <th>Part</th>
                    <th>Footprint</th>
                    <th>Why</th>
                  </tr>
                </thead>
                <tbody>
                  {missing.map((m) => (
                    <tr key={m.ref}>
                      <td className="mono">{m.ref}</td>
                      <td className="mono">{m.footprint}</td>
                      <td>
                        {m.state === "no_model" ? (
                          "The footprint names no 3D model."
                        ) : (
                          <>
                            The footprint names <code>{m.model}</code>, which is not there.
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          {s && s.none_needed > 0 && (
            <p className="muted small">
              {s.none_needed} footprint{s.none_needed === 1 ? " has" : "s have"} no body to show
              (fiducials, test pads, mounting holes, parts not fitted) and are not counted.
            </p>
          )}
          {!models.skipped && <FileLink ctx={ctx} name="models_report.json" label="Part by part in" />}
        </CheckCard>
      </div>
    </section>
  );
}

// -- Routing (Stage 6a) -------------------------------------------------------

export type Autoroute = {
  ok?: boolean;
  attempted?: boolean;
  reason?: string;
  unrouted?: number | null;
  segments?: number | null;
  finished_at?: string;
  router?: string;
};

type AutorouteReport = Autoroute & {
  steps?: string[];
  attempts?: { ok?: boolean; unrouted?: number | null; protected?: boolean; search?: Record<string, unknown> }[];
  kept_attempt?: number | null;
  layer_violations?: unknown[];
  layer_checked_nets?: number;
  stitching_vias?: { placed?: number; no_room?: number };
  stubs_removed?: number;
  log?: string;
};

function RoutingDetail({ ctx }: { ctx: Ctx }) {
  const report = useArtifact<AutorouteReport>(ctx, "autoroute_report.json");
  if (report === null) return <p className="muted small">Loading the routing record…</p>;
  if (report === "missing")
    return <p className="muted small">The routing record is not on disk any more.</p>;
  const attempts = report.attempts ?? [];
  const layer = report.layer_violations ?? [];
  // kept_attempt counts from zero, over the attempts that were planned. An
  // attempt that was stopped early has no row, so the number is a row here
  // only when every planned attempt before it has one. Otherwise no row is
  // marked: the wrong settings named as the ones that made the board is worse
  // than none named.
  const kept = report.kept_attempt;
  const keptRow = kept != null && kept >= 0 && kept < attempts.length ? kept : null;
  return (
    <>
      {attempts.length > 0 && (
        <>
          <h4>Attempts</h4>
          <table className="check-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Left unrouted</th>
                <th>Settings tried</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {attempts.map((a, i) => (
                <tr key={i}>
                  <td>{i + 1}</td>
                  <td>{a.unrouted ?? "not counted"}</td>
                  <td className="mono">
                    {a.search && Object.keys(a.search).length > 0
                      ? Object.entries(a.search).map(([k, v]) => `${k}=${String(v)}`).join(", ")
                      : "the project's settings"}
                    {a.protected ? " · critical nets locked first" : ""}
                  </td>
                  <td>{keptRow === i ? "kept" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {kept != null && keptRow === null && (
            <p className="muted small">
              The board is from planned attempt {kept + 1}. Some attempts were stopped early and
              have no row, so which row that is cannot be said from this record.
            </p>
          )}
          <p className="muted small">
            An attempt's count is before the finishing steps (planes, stitching), so the kept
            attempt can show more than the board ends with.
          </p>
        </>
      )}
      {layer.length > 0 && (
        <p>
          <strong>{layer.length} net(s) ended on a layer the design does not allow.</strong> See the
          record for which.
        </p>
      )}
      {(report.stitching_vias || report.stubs_removed != null) && (
        <p className="muted small">
          {report.stitching_vias
            ? `Stitching vias: ${report.stitching_vias.placed ?? 0} placed, ${report.stitching_vias.no_room ?? 0} with no room. `
            : ""}
          {report.stubs_removed != null ? `Dead-end stubs removed: ${report.stubs_removed}.` : ""}
        </p>
      )}
      {report.steps && report.steps.length > 0 && (
        <details className="check-group">
          <summary>The {report.steps.length} routing steps that ran, in order</summary>
          <ol className="check-items mono small">
            {report.steps.map((s, i) => (
              <li key={i}>{s}</li>
            ))}
          </ol>
        </details>
      )}
      <Tail label="The end of the router's output" text={report.log} />
    </>
  );
}

/** Routing, from the review's copy of Stage 6a's record. "ok" in that record
 *  means the router ran to the end, not that the board is routed: a board has
 *  come back ok with 185 connections open. So the card goes by the count. */
export function RoutingCard({ autoroute: a, ...ctx }: Ctx & { autoroute: Autoroute | undefined }) {
  if (!a) return null;
  const open = a.unrouted ?? null;
  const state: State = !a.attempted ? "skip" : a.ok === false || open === null || open > 0 ? "fail" : "ok";
  const word = !a.attempted
    ? "not run"
    : a.ok === false
      ? "failed"
      : open === null
        ? "not counted"
        : open > 0
          ? `${open} not routed`
          : "fully routed";
  const sub = !a.attempted
    ? a.reason || "Stage 6a has not run for this board."
    : [
        a.router,
        a.segments != null ? `${a.segments} track segments` : "",
        a.finished_at ? `finished ${a.finished_at.replace("T", " ").slice(0, 16)} UTC` : "",
      ]
        .filter(Boolean)
        .join(" · ");
  return (
    <section className="report-block">
      <HelpHeading title="Routing" doc="routing">
        What the autorouter did with the board, judged by the connections it left open. The settings that steer it are under routing in Project settings.
      </HelpHeading>
      <div className="check-list">
        <CheckCard
          label="Autoroute"
          state={state}
          stateWord={word}
          sub={sub}
          what="Stage 6a draws the copper between the pads. What matters is how many connections it left open: a board is routed when that is zero. The DRC card above counts the same open connections from KiCad's side."
        >
          {a.attempted && a.ok === false && a.reason && <p>{a.reason}</p>}
          {a.attempted && open !== null && open > 0 && (
            <p>
              {open} connection{open === 1 ? " is" : "s are"} still open. The router finishing is
              not the board being routed. Change the routing settings in Project settings → Board,
              or the placement, and run Stage 6a again.
            </p>
          )}
          {a.attempted && open === null && (
            <p>The record has no count of open connections, so this cannot be called routed.</p>
          )}
          {a.attempted && <RoutingDetail ctx={ctx} />}
          <FileLink ctx={ctx} name="autoroute_report.json" label="The full record is" />
        </CheckCard>
      </div>
    </section>
  );
}

// -- Built from (Stage 6's emitter report) ------------------------------------

type GitInfo = { repo?: string; commit?: string; dirty?: boolean; changed_files?: number; remote?: string | null };
type Provenance = { root: string; git: GitInfo | null; reason?: string; used_for?: string[] };
type TableNote = { kind?: string; lib?: string; items?: string[]; candidates?: string[]; chosen?: string };
type EmitterReport = {
  pwr_flag_nets?: string[];
  lib_tables?: {
    symbols?: string[];
    footprints?: string[];
    merged?: TableNote[];
    unresolved?: (TableNote | string)[];
    conflicts?: TableNote[];
  };
  library_provenance?: Provenance[];
};

/** A library root as a person would name it, not as the container mounts it. */
export function rootLabel(root: string): string {
  const m = /\/projects\/[^/]+\/(.+)$/.exec(root);
  if (m) return `this project: ${m[1]}`;
  if (/\/modules(\/|$)/.test(root)) return `shared library: ${root.split("/modules")[1].replace(/^\//, "") || "(root)"}`;
  if (/kicad-symbols/.test(root)) return "KiCad stock symbols";
  if (/kicad-footprints/.test(root)) return "KiCad stock footprints";
  return root;
}

export function BuiltFromCard(ctx: Ctx) {
  const report = useArtifact<EmitterReport>(ctx, "emitter_report.json");
  if (report === null || report === "missing") return null;
  const t = report.lib_tables ?? {};
  const unresolved = t.unresolved ?? [];
  const conflicts = t.conflicts ?? [];
  const prov = report.library_provenance ?? [];
  const dirty = prov.filter((p) => p.git?.dirty);
  const state: State = unresolved.length ? "fail" : "ok";
  const word = unresolved.length
    ? `${unresolved.length} library not found`
    : dirty.length
      ? `${dirty.length} with uncommitted changes`
      : conflicts.length
        ? `${conflicts.length} name clash${conflicts.length === 1 ? "" : "es"}`
        : "recorded";
  return (
    <section className="report-block">
      <HelpHeading title="Built from" doc="compile">
        The libraries Stage 6 compiled this board from and the commit of each, so a board can be traced to the exact symbols and footprints it used.
      </HelpHeading>
      <div className="check-list">
        <CheckCard
          label="Libraries"
          state={state}
          stateWord={word}
          sub={`${(t.symbols ?? []).length} symbol and ${(t.footprints ?? []).length} footprint libraries, from ${prov.length} places`}
          what="Which symbol and footprint libraries this board was compiled from, and at which commit of each. A library fix changes what a part means electrically, so two boards built from different commits are different boards."
        >
          {unresolved.length > 0 && (
            <p>
              <strong>Not found:</strong>{" "}
              {unresolved.map((u) => (typeof u === "string" ? u : (u.lib ?? "?"))).join(", ")}. Parts
              from these have no symbol or footprint in the board.
            </p>
          )}
          {prov.length > 0 && (
            <table className="check-table">
              <thead>
                <tr>
                  <th>From</th>
                  <th>For</th>
                  <th>Commit</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {prov.map((p, i) => (
                  <tr key={i}>
                    <td title={p.root}>{rootLabel(p.root)}</td>
                    <td>{(p.used_for ?? []).join(", ")}</td>
                    <td className="mono">
                      {p.git?.commit ? p.git.commit.slice(0, 10) : <span className="muted">not recorded</span>}
                    </td>
                    <td>
                      {p.git
                        ? p.git.dirty
                          ? `${p.git.changed_files ?? "some"} uncommitted change(s): the commit does not describe what was used`
                          : ""
                        : (p.reason ?? "")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {conflicts.length > 0 && (
            <details className="check-group">
              <summary>
                {conflicts.length} library name{conflicts.length === 1 ? "" : "s"} found in more than
                one place
              </summary>
              <ul className="check-items">
                {conflicts.map((c, i) => (
                  <li key={i}>
                    <div>
                      <code>{c.lib}</code> <span className="muted small">({c.kind})</span>
                    </div>
                    <div className="muted small">
                      In {(c.candidates ?? []).map(rootLabel).join(" and ")}. The board uses a merged
                      copy with {(c.items ?? []).join(", ") || "the parts it needs"}.
                    </div>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {report.pwr_flag_nets && report.pwr_flag_nets.length > 0 && (
            <p className="muted small">
              Power flags added on: {report.pwr_flag_nets.join(", ")}.
            </p>
          )}
          <FileLink ctx={ctx} name="emitter_report.json" />
        </CheckCard>
      </div>
    </section>
  );
}
