import { useEffect, useState } from "react";
import { AdminCommit, AdminHistory, getJSON } from "../api";
import { stamp } from "../time";

/**
 * Every change made from the admin interface, as the git history it is.
 *
 * A card per commit: what changed in a line, who, when. Opening one shows
 * the diff. Below, the files as they stand now, which is what the diffs add
 * up to. Any admin can read this.
 */

const FILE_ABOUT: Record<string, string> = {
  "settings.json": "Settings changed from here, over the deployment's values",
  "network.json": "Hosts administrators allowed for every run",
  "admins.json": "Who holds the admin role and what each may change",
};

/** How one line of a unified diff is drawn. Exported for the test. */
export function lineKind(line: string): string {
  if (line.startsWith("@@")) return "hunk";
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") || line.startsWith("index "))
    return "meta";
  if (line.startsWith("+")) return "add-line";
  if (line.startsWith("-")) return "del-line";
  return "ctx";
}

function Commit({ commit, onError }: { commit: AdminCommit; onError: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<string | null>(null);

  const toggle = () => {
    setOpen(!open);
    if (diff === null)
      getJSON<{ diff: string }>(`/api/admin/history/${commit.sha}`)
        .then((c) => setDiff(c.diff))
        .catch((e) => onError(String((e as Error).message)));
  };

  return (
    <li className="diff-file">
      <button className="diff-file-head" aria-expanded={open} onClick={toggle} title="Show what this change did">
        <span>{commit.summary}</span>
        <span className="spacer" />
        {!commit.made_here && (
          <span className="chip" title="This commit did not come from the admin interface">
            from outside
          </span>
        )}
        <span className="mono muted">{commit.by}</span>
        <span className="muted">{stamp(commit.at)}</span>
        <span className="mono muted">{commit.sha.slice(0, 7)}</span>
      </button>
      {open &&
        (diff === null ? (
          <div className="diff-omitted muted">Loading…</div>
        ) : (
          <pre className="diff-body">
            {diff.split("\n").map((line, i) => (
              <div key={i} className={`dl ${lineKind(line)}`}>
                {line || " "}
              </div>
            ))}
          </pre>
        ))}
    </li>
  );
}

export function History({ onError }: { onError: (m: string) => void }) {
  const [data, setData] = useState<AdminHistory | null>(null);

  const refresh = () =>
    getJSON<AdminHistory>("/api/admin/history")
      .then(setData)
      .catch((e) => onError(String((e as Error).message)));
  useEffect(() => {
    refresh();
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  return (
    <section>
      <div className="row">
        <p className="muted">
          Each change made from this interface is a commit in a git repository the server keeps,
          by the administrator who made it.
        </p>
        <span className="spacer" />
        <button className="link" onClick={refresh} title="Ask the server again">
          Refresh
        </button>
      </div>
      {data.commits.length === 0 ? (
        <p className="muted">Nothing has been changed from here yet.</p>
      ) : (
        <ul className="admin-history">
          {data.commits.map((c) => (
            <Commit key={c.sha} commit={c} onError={onError} />
          ))}
        </ul>
      )}

      {data.files.length > 0 && <h3>As it stands</h3>}
      {data.files.map((f) => (
        <details key={f.name} className="admin-file">
          <summary>
            <span className="mono">{f.name}</span>{" "}
            <span className="muted">{FILE_ABOUT[f.name] ?? ""}</span>
          </summary>
          <pre className="diff-body">{f.text}</pre>
        </details>
      ))}
    </section>
  );
}
