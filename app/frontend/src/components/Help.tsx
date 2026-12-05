import { useId, useState, type ReactNode } from "react";

// One place for "what is this, and where do I read more". Guidance used to be
// native title= text only, which a touch screen never shows, and nothing in the
// app linked to BLPL's own documentation. A heading made with HelpHeading gets
// a "?" that opens a short paragraph under it, ending in a link to the section
// of the docs that covers it.

const REPO = "https://github.com/CK-Consulting/BLPL/blob/main/docs";

/** The documentation sections the app links to: file under docs/, and the
 *  heading as it is written there. Help.test.tsx checks every heading still
 *  exists, so renaming a section in the docs fails a test instead of leaving a
 *  dead link. */
export const DOCS = {
  tour: { file: "user-guide.md", heading: "A tour of the web app" },
  vocabulary: { file: "user-guide.md", heading: "Vocabulary" },
  results: { file: "user-guide.md", heading: "Reading the results" },
  preflight: { file: "user-guide.md", heading: "Preflight (doctor)" },
  stage7: { file: "user-guide.md", heading: "Stage 7: is it a legal KiCad project?" },
  stage8: {
    file: "user-guide.md",
    heading: "Stage 8: is it a good board, and did BLPL emit what you asked for?",
  },
  simulation: { file: "user-guide.md", heading: "Simulation: four outcomes, only one is verification" },
  reviewPanel: { file: "user-guide.md", heading: "The review panel" },
  release: { file: "user-guide.md", heading: "Release package" },
  running: { file: "user-guide.md", heading: "Running the pipeline" },
  routing: { file: "routing-settings.md", heading: "How a board is routed" },
  board3d: { file: "pipeline-stages.md", heading: "The board in 3D, inside Stage 8" },
  compile: { file: "pipeline-stages.md", heading: "Stage 6 — KiCad compilation" },
  runs: { file: "pipeline-stages.md", heading: "Which run wrote which file" },
  sealing: { file: "security.md", heading: "Storage at rest" },
  quarantine: { file: "security.md", heading: "Files retrieved from the internet" },
  library: { file: "component-library.md", heading: "What is shared, and what is not" },
  modules: { file: "user-guide.md", heading: "Modules: start from a board that already works" },
  libraryPolicy: { file: "component-library.md", heading: "Where responsibility sits" },
  localModels: { file: "local-models.md", heading: null },
  skills: { file: "skills.md", heading: null },
} as const satisfies Record<string, { file: string; heading: string | null }>;

export type DocKey = keyof typeof DOCS;

/** A heading's anchor as GitHub makes it: lower case, punctuation dropped,
 *  each space a hyphen (so " — " leaves two). */
export function anchor(heading: string): string {
  return heading
    .toLowerCase()
    .replace(/[^\p{L}\p{N} _-]/gu, "")
    .replace(/ /g, "-");
}

export function docUrl(key: DocKey): string {
  const d = DOCS[key];
  return `${REPO}/${d.file}${d.heading ? `#${anchor(d.heading)}` : ""}`;
}

export function DocLink({ doc, children }: { doc: DocKey; children?: ReactNode }) {
  const d = DOCS[doc];
  return (
    <a
      className="link"
      href={docUrl(doc)}
      target="_blank"
      rel="noopener noreferrer"
      title={`Opens ${d.file}${d.heading ? `, "${d.heading}"` : ""} in BLPL's documentation, in a new tab`}
    >
      {children ?? "Read more in the guide"}
    </a>
  );
}

/** A section heading with a "?" beside it. The help opens under the heading,
 *  not in a tooltip, so it can be read on a phone and selected. */
export function HelpHeading({
  level = 3,
  className,
  title,
  doc,
  children,
}: {
  level?: 2 | 3 | 4;
  className?: string;
  title: ReactNode;
  doc?: DocKey;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const H = `h${level}` as "h2" | "h3" | "h4";
  return (
    <>
      <H className={className}>
        {title}{" "}
        <button
          type="button"
          className="help-toggle"
          aria-expanded={open}
          aria-controls={id}
          aria-label={open ? "Hide help" : "What is this?"}
          title={open ? "Hide the explanation" : "What this section is and where to read more"}
          onClick={() => setOpen((o) => !o)}
        >
          ?
        </button>
      </H>
      {open && (
        <p id={id} className="help-text">
          {children} {doc && <DocLink doc={doc} />}
        </p>
      )}
    </>
  );
}
