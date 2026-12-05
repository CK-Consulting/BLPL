import { useEffect, useState } from "react";
import { AdminDiagnostics, getJSON } from "../api";

/**
 * What this installation is and what it is doing.
 *
 * Counts and yes/no answers only. A part the server could not read arrives as
 * null and is shown as "unknown": this is the page someone opens when
 * something is already wrong, and a blank where a number should be reads as
 * zero.
 */

const SERVICES: Record<string, { label: string; off: string }> = {
  sign_in: { label: "Sign-in (Clerk)", off: "nobody can sign in" },
  passkeys: { label: "Passkeys", off: "no relying party is set, so the origin is guessed" },
  mail: { label: "Mail", off: "no invitation email is sent" },
  blob_storage: { label: "Blob storage", off: "large files stay in git" },
  egress_enforced: { label: "Egress proxy", off: "runs are not confined to the allowed hosts" },
  workspaces: { label: "Workspaces", off: "runs execute in the server's own container" },
  scanner: { label: "Virus scanner", off: "files are recorded as unscanned" },
};

const known = (n: number | null | undefined) => (n === null || n === undefined ? "unknown" : String(n));

export function gigabytes(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

export function Overview({ onError }: { onError: (m: string) => void }) {
  const [data, setData] = useState<AdminDiagnostics | null>(null);

  const refresh = () =>
    getJSON<AdminDiagnostics>("/api/admin/diagnostics")
      .then(setData)
      .catch((e) => onError(String((e as Error).message)));
  useEffect(() => {
    refresh();
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  const runs = data.runs;
  return (
    <section>
      <div className="row">
        <h3>Installation</h3>
        <span className="spacer" />
        <button className="link" onClick={refresh} title="Ask the server again">
          Refresh
        </button>
      </div>
      <table className="admin-table">
        <tbody>
          <tr><th>Version</th><td className="mono">{data.version}</td></tr>
          <tr><th>Database schema</th><td className="mono">{data.schema ?? "unknown"}</td></tr>
          <tr><th>Accounts</th><td>{known(data.accounts)} signed in, {known(data.invited)} invited and not yet arrived</td></tr>
          <tr><th>Projects</th><td>{known(data.projects)}, of which {known(data.sealed)} sealed</td></tr>
          <tr><th>Open workspaces</th><td>{known(data.open_workspaces)}</td></tr>
          <tr>
            <th>Runs</th>
            <td>
              {runs === null
                ? "unknown"
                : Object.keys(runs).length === 0
                  ? "none yet"
                  : Object.entries(runs).sort().map(([status, n]) => `${n} ${status}`).join(", ")}
            </td>
          </tr>
          <tr>
            <th>Disk</th>
            <td>
              {data.disk === null
                ? "unknown"
                : `${gigabytes(data.disk.free)} free of ${gigabytes(data.disk.total)} at `}
              {data.disk && <span className="mono">{data.disk.path}</span>}
            </td>
          </tr>
        </tbody>
      </table>

      <h3>Services</h3>
      <table className="admin-table">
        <tbody>
          {Object.entries(SERVICES).map(([key, s]) => {
            const on = data.services[key];
            return (
              <tr key={key}>
                <th>{s.label}</th>
                <td>
                  {on === null || on === undefined ? (
                    <span className="chip">unknown</span>
                  ) : on ? (
                    <span className="badge ok">configured</span>
                  ) : (
                    <>
                      <span className="badge fail">not configured</span>{" "}
                      <span className="muted">{s.off}</span>
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
