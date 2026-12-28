import { useCallback, useEffect, useRef, useState } from "react";
import { del, getJSON, readSSE } from "../api";
import { isDemo } from "../demo";
import { withBoard } from "../board";
import { HelpHeading } from "./Help";

/**
 * The last screen before a board leaves for a fab.
 *
 * Its job is to make one fact impossible to miss: whether this package may be
 * sent. A board that opens and renders perfectly can still fail fabrication
 * checks, so "it looks finished" is worth nothing here — the gate's verdict
 * is the headline, and the download sits underneath it wearing the same
 * verdict, because the zip is what actually gets emailed to a board house.
 *
 * Everything the release takes is a control here, not a flag: the board on
 * screen, and whether to look up JLCPCB part numbers. The package used to be
 * reachable only as `blpl release --lcsc`, and its refusals told the user to
 * re-run it that way — from a shell nobody using the app has.
 */

export type Manifest = {
  exists: boolean;
  release?: string;
  created?: string;
  quotable?: boolean;
  gate?: { ok?: boolean; skipped?: boolean; reason?: string; checks?: GateCheck[] };
  steps?: { step: string; ok: boolean; detail: string; outputs: string[] }[];
  files?: { path: string; bytes: number; sha256: string }[];
  incomplete?: string[];
  tools?: { kicad_cli?: string };
  // Absent from packages built before the options were recorded.
  options?: { lcsc?: boolean; odb?: boolean; step?: boolean; circuithub?: boolean; gerber_zip?: boolean; seeed?: boolean };
};

type GateCheck = { category?: string; check_id?: string; status?: string; message?: string };

/**
 * What the newest package was built with, in one line under its download.
 * A package built before the options were recorded says so rather than
 * guessing; an ODB++ job that was asked for and not produced says that too,
 * since "requested" and "inside the zip" are different claims.
 */
export function builtWith(m: Manifest): string {
  if (!m.options) return "Built before its options were recorded: LCSC lookup and ODB++ unknown.";
  const optional = (asked: boolean | undefined, step: string, what: string) => {
    if (!asked) return `no ${what}`;
    const ran = m.steps?.find((s) => s.step === step);
    return ran && !ran.ok ? `${what} requested but not produced (see below)` : `${what} included`;
  };
  const lcsc = m.options.lcsc ? "LCSC part numbers looked up" : "no LCSC part number lookup";
  // Packages from before the CircuitHub option record only lcsc and odb, and
  // say nothing about it rather than "no CircuitHub package".
  const parts = [lcsc, optional(m.options.odb, "odb", "ODB++ package")];
  if (m.options.circuithub !== undefined) {
    parts.push(optional(m.options.circuithub, "circuithub", "CircuitHub design package"));
  }
  // Likewise the gerber zip and Seeed Fusion options, added later still.
  if (m.options.gerber_zip !== undefined) {
    parts.push(optional(m.options.gerber_zip, "gerber-zip", "gerber zip"));
  }
  if (m.options.seeed !== undefined) {
    parts.push(optional(m.options.seeed, "seeed-bom", "Seeed Fusion package"));
  }
  if (m.options.step !== undefined) {
    parts.push(threeD(m));
  }
  return `Built with ${parts.join(", ")}.`;
}

/**
 * The 3D option, which writes two files, each its own step: the board with its
 * parts, and the same with its copper drawn in. One can fail without the
 * other, and "3D files included" over a package holding one of them is the
 * claim builtWith exists to not make. A package from before the detailed file
 * has only the plain step and is described as it is.
 */
function threeD(m: Manifest): string {
  if (!m.options?.step) return "no 3D board files";
  const failed = (name: string) => {
    const ran = m.steps?.find((s) => s.step === name);
    return ran ? !ran.ok : false;
  };
  if (!m.steps?.some((s) => s.step === "step-detailed"))
    return failed("step") ? "3D board file requested but not produced (see below)" : "3D board file included";
  const plain = failed("step");
  const detailed = failed("step-detailed");
  if (plain && detailed) return "3D board files requested but not produced (see below)";
  if (plain) return "detailed 3D board file included, the plain one requested but not produced (see below)";
  if (detailed) return "3D board file included, the detailed one requested but not produced (see below)";
  return "3D board files included";
}

function human(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** One package still on the server, as `/releases` lists it. */
type Earlier = {
  created: string;
  latest: boolean;
  quotable?: boolean;
  options?: Manifest["options"];
  incomplete?: string[];
  /** Each export of the build and whether it worked, so "requested" is not
   *  read as "inside the zip". */
  steps?: { step: string; ok: boolean }[];
  bytes?: number;
  /** The build left no manifest: it did not finish. */
  unreadable?: boolean;
};

/**
 * The packages built before the newest one. A build never removes the one
 * before it, and the package a fabricator was sent last month is the one a
 * question about that order is about, so each stays downloadable under the
 * time it was built. Folded away: most visits want the newest.
 */
function EarlierPackages({
  rows,
  projectId,
  board,
}: {
  rows: Earlier[];
  projectId: string;
  board: string | null;
}) {
  const older = rows.filter((r) => !r.latest);
  if (older.length === 0) return null;
  return (
    <details className="release-earlier">
      <summary>Earlier packages ({older.length})</summary>
      <table className="release-earlier-table">
        <thead>
          <tr>
            <th>Built</th>
            <th>Gate</th>
            <th>Built with</th>
            <th>Size</th>
          </tr>
        </thead>
        <tbody>
          {older.map((r) => (
            <tr key={r.created}>
              <td className="mono">
                {r.bytes !== undefined ? (
                  <a
                    className="link"
                    href={withBoard(`/api/projects/${projectId}/release/${r.created}.zip`, board)}
                  >
                    release_{r.created}.zip
                  </a>
                ) : (
                  <span title="The folder of this build is on the server; its zip is not.">{r.created}</span>
                )}
              </td>
              <td>
                {r.unreadable
                  ? "did not finish"
                  : r.quotable
                    ? "cleared for quoting"
                    : "not cleared"}
                {r.incomplete && r.incomplete.length > 0 && (
                  <span className="muted small"> · did not export: {r.incomplete.join(", ")}</span>
                )}
              </td>
              <td className="muted small">{r.unreadable ? "" : builtWith({ exists: true, options: r.options, steps: r.steps?.map((s) => ({ ...s, detail: "", outputs: [] })) })}</td>
              <td className="muted small">{r.bytes !== undefined ? human(r.bytes) : "no zip"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

export function ReleasePanel({
  projectId,
  board,
  reloadToken,
}: {
  projectId: string;
  board: string | null;
  reloadToken: number;
}) {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [earlier, setEarlier] = useState<Earlier[]>([]);
  const [lines, setLines] = useState<string[]>([]);
  const [running, setRunning] = useState(false);
  const [lcsc, setLcsc] = useState(false);
  const [odb, setOdb] = useState(false);
  const [circuithub, setCircuithub] = useState(false);
  const [gerberZip, setGerberZip] = useState(false);
  const [seeed, setSeeed] = useState(false);
  const [step3d, setStep3d] = useState(false);
  const runIdRef = useRef<string | null>(null);
  const logRef = useRef<HTMLPreElement | null>(null);

  const load = useCallback(() => {
    getJSON<Manifest>(withBoard(`/api/projects/${projectId}/release`, board))
      .then(setManifest)
      .catch(() => setManifest({ exists: false }));
    getJSON<{ releases?: Earlier[] }>(withBoard(`/api/projects/${projectId}/releases`, board))
      .then((d) => setEarlier(Array.isArray(d?.releases) ? d.releases : []))
      .catch(() => setEarlier([]));
  }, [projectId, board]);

  useEffect(load, [load, reloadToken]);
  // Follow the build as it logs: the newest line is the one being waited on.
  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [lines]);

  const build = async () => {
    setLines([]);
    setRunning(true);
    try {
      const query = [lcsc && "lcsc=true", odb && "odb=true", circuithub && "circuithub=true",
        gerberZip && "gerber_zip=true", seeed && "seeed=true", step3d && "step=true"]
        .filter(Boolean).join("&");
      const url = withBoard(`/api/projects/${projectId}/release${query ? `?${query}` : ""}`, board);
      await readSSE(url, { method: "POST" }, (event, payload) => {
        if (event === "start") runIdRef.current = payload.run_id ?? null;
        else if (event === "log") setLines((l) => [...l, payload.line]);
        else if (event === "done") load();
      });
    } catch (e) {
      setLines((l) => [...l, `error: ${(e as Error).message}`]);
    } finally {
      setRunning(false);
      runIdRef.current = null;
    }
  };

  const stop = () => {
    if (runIdRef.current) del(`/api/runs/${runIdRef.current}`).catch(() => {});
  };

  const gate = manifest?.gate;
  const failedChecks = (gate?.checks ?? []).filter(
    (c) => (c.status ?? "").toLowerCase() === "fail" || (c.status ?? "").toLowerCase() === "warn",
  );

  return (
    <div className="release">
      <div className="row">
        <button
          onClick={build}
          disabled={running}
          title="Run the fab gate over the Stage 8 analysis, then export gerbers, drill, placement, BOMs and the KiCad project into one zip"
        >
          {running ? "Building…" : "Build release package"}
        </button>
        {running && (
          <button onClick={stop} title="Stop the build on the server">
            Stop
          </button>
        )}
        {/* Asks JLCPCB's catalogue, and the demo has no way out to it. */}
        {!isDemo() && <label title="Fill the assembly BOM's LCSC column from JLCPCB's catalogue, for an order assembled there">
          <input type="checkbox" checked={lcsc} disabled={running} onChange={(e) => setLcsc(e.target.checked)} />{" "}
          Look up LCSC part numbers
        </label>}
        <label title="Also export the board as an ODB++ job, a single archive many fabs' CAM reads in place of gerbers, drill and placement, and put it in the package as odb/<project>-odb.zip">
          <input type="checkbox" checked={odb} disabled={running} onChange={(e) => setOdb(e.target.checked)} />{" "}
          Include ODB++ package as a .zip file
        </label>
        <label title="Also write a design package for CircuitHub's quote: the native KiCad project (project, board, schematics) and a BOM in columns its import reads, zipped as circuithub/<project>-circuithub.zip. Parts not fitted by the assembler are marked DNP.">
          <input type="checkbox" checked={circuithub} disabled={running}
            onChange={(e) => setCircuithub(e.target.checked)} />{" "}
          Export CircuitHub design package
        </label>
        <label title="Also zip the gerbers and drill files into one <project>-gerbers.zip at the top of the package, which is what most fabs' upload fields take">
          <input type="checkbox" checked={gerberZip || seeed} disabled={running || seeed}
            onChange={(e) => setGerberZip(e.target.checked)} />{" "}
          Include gerbers as a .zip file
        </label>
        <label title="Also write seeed/ for a Seeed Fusion PCB/PCBA order: the BOM in Seeed's template (Seeed SKUs from project.yaml assembly.seeed_fusion.sku), the pick-and-place file, top and bottom assembly drawings and a 3D model zipped for the assembly upload, and ORDER-NOTES.txt with the MCU model. Includes the gerber zip.">
          <input type="checkbox" checked={seeed} disabled={running} onChange={(e) => setSeeed(e.target.checked)} />{" "}
          Build for Seeed Studio Fusion PCB/PCBA
        </label>
        <label title="Also export the assembled board in 3D, as two STEP files in the package: 3d/<project>.step, the board with its parts, for the enclosure's CAD; and 3d/<project>-detailed.step, the same with the copper on every layer, the silkscreen and the solder mask drawn in, which is several times the size. Parts not fitted are left out; a part whose 3D model is not in the libraries is missing from both, and the step lists those parts.">
          <input type="checkbox" checked={step3d} disabled={running} onChange={(e) => setStep3d(e.target.checked)} />{" "}
          3D board files (STEP)
        </label>
      </div>
      {manifest?.exists && (
        <div className="release-download">
          <a
            className="link"
            href={withBoard(`/api/projects/${projectId}/release/latest.zip`, board)}
            title="The newest package for this board. If the gate refused it, READ-ME-FIRST.txt inside says why."
          >
            Download latest package: release_{manifest.created}.zip
          </a>
          <div className="muted small">{builtWith(manifest)}</div>
        </div>
      )}

      <EarlierPackages rows={earlier} projectId={projectId} board={board} />

      {manifest?.exists && (
        <div className={`fab-banner ${manifest.quotable ? "ok" : "danger"}`}>
          {manifest.quotable ? (
            <>
              <strong>Cleared for quoting.</strong> The release gate passed against the Stage 8
              analysis. Built {manifest.created}.
            </>
          ) : (
            <>
              <strong>NOT cleared for fabrication.</strong>{" "}
              {gate?.skipped
                ? `The gate could not run: ${gate.reason}. That is not the same as passing — nothing has been checked.`
                : "The gate ran and did not pass."}{" "}
              The package was still written, and carries a README saying this.
            </>
          )}
        </div>
      )}

      {failedChecks.length > 0 && (
        <section className="report-block">
          <HelpHeading title="Gate checks that did not pass" doc="release">
            A release is only packaged from a board that passed validation and review. Each line
            is a check that stopped it, or that was overridden to let it through.
          </HelpHeading>
          <ul className="finding-list">
            {failedChecks.map((c, i) => (
              <li key={`${c.check_id}-${i}`} className="finding">
                <div className="row wrap">
                  <span className={`badge ${(c.status ?? "").toLowerCase() === "fail" ? "fail" : "warn"}`}>
                    {c.status}
                  </span>
                  <code>{c.check_id}</code>
                  <span className="muted small">{c.category}</span>
                </div>
                <div>{c.message}</div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {manifest?.steps && manifest.steps.length > 0 && (
        <section className="report-block">
          <h3>What went into the package</h3>
          <ul className="finding-list">
            {manifest.steps.map((s) => (
              <li key={s.step} className="finding">
                <div className="row wrap">
                  {/* A step that wrote its file and then failed its check is
                      not "missing": fab/impedance.md was in the package, listed
                      a few lines below a badge saying it was not. Missing is a
                      step with nothing to show for it. */}
                  <span className={`badge ${s.ok ? "ok" : "fail"}`}>
                    {s.ok ? "ok" : s.outputs.length > 0 ? "failed check" : "missing"}
                  </span>
                  <strong>{s.step}</strong>
                  {s.outputs.length > 0 && (
                    <span className="muted small">{s.outputs.length} file(s)</span>
                  )}
                </div>
                {s.detail && <div className="muted small">{s.detail}</div>}
              </li>
            ))}
          </ul>
          {manifest.tools?.kicad_cli && (
            <p className="muted small">Exported with {manifest.tools.kicad_cli}</p>
          )}
        </section>
      )}

      {manifest?.files && manifest.files.length > 0 && (
        <section className="report-block">
          <h3>Contents ({manifest.files.length} files)</h3>
          <ul className="artifact-list wide">
            {manifest.files.map((f) => (
              <li key={f.path} className="row wrap">
                <span className="mono">{f.path}</span>
                <span className="muted small">{human(f.bytes)}</span>
                {/* The checksum is what lets a fab prove the zip they built from
                    is the zip that was sent. */}
                <span className="muted small mono">{f.sha256.slice(0, 12)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!manifest?.exists && !running && (
        <p className="muted pad">
          No release yet{board ? ` for ${board}` : ""}. Building one runs the fabrication gate over the Stage 8 analysis, then
          exports gerbers, drill files, placement, a grouped BOM, and the native KiCad project, with
          an ODB++ job if you ask for one, checksummed, in one zip.
        </p>
      )}

      {lines.length > 0 && <pre className="log" ref={logRef}>{lines.join("\n")}</pre>}
    </div>
  );
}
