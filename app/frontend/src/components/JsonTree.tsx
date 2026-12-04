import { useState } from "react";

/**
 * JSON as a tree that folds.
 *
 * Colour alone does not make a 265 KB report readable: what a person needs
 * from one is its shape first (five keys, one of them a list of 176) and a
 * branch at a time after that. Objects and lists show their size and open on
 * a click; the top level starts open. Colours are the editor's, so a string
 * is the same yellow here as in the text view of the same file.
 */

// A list of ten thousand rows would be ten thousand nodes on one click.
const PAGE = 200;

function summary(v: unknown): string {
  if (Array.isArray(v)) return `[ ${v.length} ]`;
  return `{ ${Object.keys(v as object).length} }`;
}

function Leaf({ v }: { v: unknown }) {
  if (v === null) return <span className="tok-brightmagenta">null</span>;
  if (typeof v === "string") return <span className="tok-yellow">{JSON.stringify(v)}</span>;
  if (typeof v === "number") return <span className="tok-magenta">{String(v)}</span>;
  return <span className="tok-brightmagenta">{String(v)}</span>;
}

function Node({ name, v, depth }: { name?: string; v: unknown; depth: number }) {
  const branch = v !== null && typeof v === "object";
  const [open, setOpen] = useState(depth === 0);
  const [shown, setShown] = useState(PAGE);
  const label = name !== undefined && <span className="tok-brightblue">{name}</span>;

  if (!branch)
    return (
      <div className="json-row">
        {label}
        {label && ": "}
        <Leaf v={v} />
      </div>
    );

  const entries: [string, unknown][] = Array.isArray(v)
    ? v.map((item, i) => [String(i), item])
    : Object.entries(v as object);
  return (
    <div className="json-node">
      <button
        type="button"
        className="json-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={open ? "Fold this" : "Unfold this"}
      >
        <span className="chevron">{open ? "▾" : "▸"}</span> {label}
        {label && " "}
        <span className="muted small">{summary(v)}</span>
      </button>
      {open && (
        <div className="json-children">
          {entries.slice(0, shown).map(([k, child]) => (
            <Node key={k} name={k} v={child} depth={depth + 1} />
          ))}
          {entries.length > shown && (
            <button type="button" className="link" onClick={() => setShown((n) => n + PAGE)}>
              Show {Math.min(PAGE, entries.length - shown)} more of {entries.length - shown}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function JsonTree({ data }: { data: unknown }) {
  return (
    <div className="json-tree">
      <Node v={data} depth={0} />
    </div>
  );
}
