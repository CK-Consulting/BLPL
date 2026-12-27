import { useEffect, useState, type ReactNode } from "react";
import { getJSON } from "../api";
import { HelpHeading } from "./Help";
import { RulesLine, type RulesSource, type RunRef } from "./ReportRuns";

// The design rules review: a design checked against BLPL's design and review
// rules, one row per rule. The pipeline does not write it. A reviewer does, a
// person or the assistant following the rules-review skill, into
// design-notes/rules-review.json, and this shows that file. The rules were
// prose in four skills and a review of them only ever a chat reply, so the
// four that block an order (a fuse, the battery, reset state, mains) had no
// place a person would see them.

export type Status = "pass" | "gap" | "not_recorded" | "not_applicable" | "cannot_check";

export type Rule = { id: string; title: string; skill: string; blocking: boolean };

type Row = {
  id: string;
  board?: string | null;
  status: Status;
  finding: string;
  proof?: string[];
  action?: string;
  components?: string[];
};

type Review = {
  project: string;
  commit?: string;
  reviewed_at?: string;
  boards: string[];
  rules: Row[];
  questions?: string[];
  other_observations?: string[];
};

export type RulesReviewData =
  | { state: "missing"; path: string; rules: Rule[] }
  | { state: "invalid"; path: string; rules: Rule[]; error: string }
  | {
      state: "ok";
      path: string;
      rules: Rule[];
      review: Review;
      summary: {
        counts: Record<Status, number>;
        rows: number;
        blocking_open: { id: string; board: string | null; status: Status }[];
      };
      problems: string[];
    };

export const WORD: Record<Status, string> = {
  pass: "pass",
  gap: "gap",
  not_recorded: "not recorded",
  not_applicable: "not applicable",
  cannot_check: "could not check",
};

// What each status means, for the hover: the words alone do not say that
// "not recorded" is a finding about the documents, not about the board.
// What each status means, in the words of the rules-review skill's "Status"
// section, which is what a reviewer and the review panel are both given. A
// gap is hardware; a decision nobody wrote down is "not recorded". The hint
// for a gap used to cover both, and the page could not tell them apart.
export const MEANS: Record<Status, string> = {
  pass: "What the rule's own check asks for is there, and the review cites where.",
  gap: "The hardware is wrong or missing: something on the board has to change.",
  not_recorded: "The rule asks for something written down, and nobody has written it. Nothing is known to be wrong.",
  not_applicable: "The rule has nothing to apply to in this design.",
  cannot_check: "The review could not inspect something it was expected to inspect.",
};

export const CARD: Record<Status, string> = {
  pass: "ok",
  gap: "fail",
  not_recorded: "warn",
  cannot_check: "warn",
  not_applicable: "skip",
};

export const SKILL: Record<string, string> = {
  "protection-circuits": "Protection and firmware safety",
  "hardware-design": "Design choices",
  "routed-board-review": "The routed board",
  "enclosure-design": "Enclosure",
};

export const ORDER: Status[] = ["gap", "not_recorded", "cannot_check", "pass", "not_applicable"];

/** The project file a proof names, when it names one: "board.md:91" and
 *  "board.md:86-141 (no ESD row)" both open board.md. A BOM row or a yaml key
 *  named in words opens nothing. */
export function proofFile(proof: string): string | null {
  const m = /^([\w][\w./-]*\.(?:md|ya?ml|mmd|mermaid))(?::\d|\s|$)/.exec(proof.trim());
  if (!m) return null;
  return m[1].split("/").some((seg) => seg.startsWith(".")) ? null : m[1];
}

export function RulesReview({
  projectId,
  board,
  reloadToken,
  onOpenFile,
  source,
  built,
  panel,
}: {
  projectId: string;
  board: string | null;
  reloadToken: number;
  onOpenFile?: (path: string) => void;
  /** Which run's board the review read, and whether the board has been rebuilt since. */
  source?: RulesSource;
  /** The newest run that built the board. */
  built?: RunRef | null;
  /** What a review panel's reviewers answered to the same rules (RulesPanel),
   *  shown first: a run writes those, and nobody has to remember to. */
  panel?: ReactNode;
}) {
  const [data, setData] = useState<RulesReviewData | null | "failed">(null);

  useEffect(() => {
    setData(null);
    getJSON<RulesReviewData>(`/api/projects/${projectId}/rules-review`)
      .then(setData)
      .catch(() => setData("failed"));
  }, [projectId, reloadToken]);

  return (
    <section className="rules-review">
      <HelpHeading title="Design rules" doc="skills">
        A fixed list of rules, answered two ways. A review panel run asks each of its reviewers every rule and shows their answers side by side. The written review is one reviewer, a person or the assistant, checking the design and writing the answers into the project; no run writes it, and it describes the design as it was at the commit shown.
      </HelpHeading>
      {panel}
      {panel && <h4 className="rules-part-title">The written review</h4>}
      {/* Above the verdicts: a review of an earlier board must be read as one. */}
      {data !== null && data !== "failed" && data.state === "ok" && (
        <RulesLine rules={source} built={built} />
      )}
      <Body data={data} board={board} onOpenFile={onOpenFile} />
    </section>
  );
}

function Body({
  data,
  board,
  onOpenFile,
}: {
  data: RulesReviewData | null | "failed";
  board: string | null;
  onOpenFile?: (path: string) => void;
}) {
  if (data === null) return <div className="muted pad">Loading the rules review…</div>;
  if (data === "failed")
    return <div className="muted pad">The rules review could not be loaded. Reload the tab to try again.</div>;
  if (data.state === "missing")
    return (
      <div className="muted pad">
        No design rules review yet. Ask the assistant to "review this design against the design
        rules": it checks {data.rules.length} rules (protection, design choices, the routed board,
        the enclosure) and writes <code>{data.path}</code>, which shows here.
      </div>
    );
  if (data.state === "invalid")
    return (
      <div className="rules-invalid">
        <strong>
          <code>{data.path}</code> is there but cannot be read as a rules review.
        </strong>
        <div className="muted small">{data.error}</div>
        <div className="muted small">
          Fix the file, or ask the assistant to redo the review. It is not shown as "no review" so a
          review someone wrote is not lost from view.
        </div>
      </div>
    );

  const { review, summary, rules, problems } = data;
  const several = review.boards.length > 1;
  // On a project with several boards, the active board's rows and the rows
  // judged for the whole project. With no active board, everything.
  const byId = new Map(rules.map((r) => [r.id, r]));
  const inScope = review.rules.filter(
    (r) => !several || !board || r.board == null || r.board === board,
  );
  // A row for a rule this version does not know has no title to show it under.
  // It is named below, apart, and kept out of the counts so they match the rows.
  const rows = inScope.filter((r) => byId.has(r.id));
  const unknown = inScope.filter((r) => !byId.has(r.id));
  const open = summary.blocking_open.filter(
    (b) => !several || !board || b.board == null || b.board === board,
  );
  const counts = ORDER.map((s) => [s, rows.filter((r) => r.status === s).length] as const).filter(
    ([, n]) => n > 0,
  );
  // A blocking rule with no row in view was not judged. "No blocking rule is
  // open" would then be true of a review that checked nothing.
  const unjudged = rules.filter((r) => r.blocking && !rows.some((row) => row.id === r.id));
  const skills = [...new Set(rules.map((r) => r.skill))];
  const md = data.path.replace(/\.json$/, ".md");

  return (
    <>
      {open.length > 0 ? (
        <div className="rules-banner fail" role="alert">
          <strong>
            {open.length} blocking {open.length === 1 ? "rule is" : "rules are"} open.
          </strong>{" "}
          By these rules the board is not ready to order until{" "}
          {open.length === 1 ? "it is" : "they are"} settled:
          <ul>
            {open.map((b, i) => (
              <li key={i}>
                <code>{b.id}</code> {byId.get(b.id)?.title}
                {b.board ? ` (${b.board})` : ""}: {WORD[b.status]}
              </li>
            ))}
          </ul>
        </div>
      ) : unjudged.length > 0 ? null : (
        <div className="rules-banner ok">
          No blocking rule is open{several && board ? ` for ${board}` : ""}.
        </div>
      )}
      {unjudged.length > 0 && (
        <div className="rules-banner fail" role="alert">
          <strong>The review is incomplete.</strong> It has no answer
          {several && board ? ` for ${board}` : ""} on {unjudged.length === 1 ? "a" : unjudged.length}{" "}
          blocking {unjudged.length === 1 ? "rule" : "rules"}, so it cannot say the board is ready
          to order:
          <ul>
            {unjudged.map((r) => (
              <li key={r.id}>
                <code>{r.id}</code> {r.title}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="rules-meta muted small">
        {review.commit ? (
          <>
            The review read the project at commit <code>{review.commit}</code>.
          </>
        ) : (
          "The review does not say which commit of the project it read."
        )}{" "}
        It describes the design as it was then; redo it after the design changes.
        {several && board && (
          <>
            {" "}
            Showing <strong>{board}</strong> and the rules judged for the whole project.
          </>
        )}
        {onOpenFile && (
          <>
            {" "}
            <button
              type="button"
              className="link"
              onClick={() => onOpenFile(md)}
              title={`Open ${md}, the review as a document, in the View / Edit tab`}
            >
              read it as a document
            </button>
          </>
        )}
      </div>

      <div className="rules-counts">
        {counts.map(([s, n]) => (
          <span key={s} className={`badge ${CARD[s] === "skip" ? "info" : CARD[s]}`} title={MEANS[s]}>
            {n} {WORD[s]}
          </span>
        ))}
      </div>

      {skills.map((skill) => {
        const mine = rows.filter((r) => byId.get(r.id)?.skill === skill);
        if (mine.length === 0) return null;
        return (
          <div key={skill} className="rules-group">
            <h4 title={`From the ${skill} skill`}>{SKILL[skill] ?? skill}</h4>
            <div className="check-list">
              {mine.map((r, i) => (
                <RuleRow
                  key={`${r.id}-${r.board ?? ""}-${i}`}
                  row={r}
                  rule={byId.get(r.id)}
                  showBoard={several}
                  onOpenFile={onOpenFile}
                />
              ))}
            </div>
          </div>
        );
      })}

      {unknown.length > 0 && (
        <div className="muted small">
          {unknown.length} row(s) name a rule this version of the app does not know and are not
          shown: {unknown.map((r) => r.id).join(", ")}.
        </div>
      )}

      {review.questions && review.questions.length > 0 && (
        <details className="rules-more">
          <summary>Questions for the designer ({review.questions.length})</summary>
          <ul>
            {review.questions.map((q, i) => (
              <li key={i}>{q}</li>
            ))}
          </ul>
        </details>
      )}
      {review.other_observations && review.other_observations.length > 0 && (
        <details className="rules-more">
          <summary>Other observations ({review.other_observations.length})</summary>
          <ul>
            {review.other_observations.map((q, i) => (
              <li key={i}>{q}</li>
            ))}
          </ul>
        </details>
      )}
      {problems.length > 0 && (
        <details className="rules-more">
          <summary>
            The review file has {problems.length} {problems.length === 1 ? "problem" : "problems"} as
            a record
          </summary>
          <p className="muted small">
            These are about the file, not the design: a rule with no row, a pass with no proof.
            <code> blpl rules check</code> reports the same.
          </p>
          <ul>
            {problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

function RuleRow({
  row,
  rule,
  showBoard,
  onOpenFile,
}: {
  row: Row;
  rule: Rule | undefined;
  showBoard: boolean;
  onOpenFile?: (path: string) => void;
}) {
  const [open, setOpen] = useState(false);
  if (!rule) return null;
  const where = showBoard ? (row.board ?? "whole project") : null;
  return (
    <div className={`check-card ${CARD[row.status]}`}>
      <button
        type="button"
        className="check-head rule-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={open ? `Hide ${rule.id}` : `Show what the review found for ${rule.id}, where, and what to change`}
      >
        <code className="rule-id">{rule.id}</code>
        <span className="rule-title">
          {rule.title}
          {where && <span className="muted"> · {where}</span>}
        </span>
        {rule.blocking && (
          <span className="badge fail" title="An open blocking rule means the board is not ready to order.">
            blocking
          </span>
        )}
        <span className="check-state" title={MEANS[row.status]}>
          {WORD[row.status]}
        </span>
        <span className="chevron">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="check-body">
          <p>{row.finding}</p>
          {row.action && row.action.trim() && (
            <p>
              <strong>What to change:</strong> {row.action}
            </p>
          )}
          {row.components && row.components.length > 0 && (
            <p className="muted small">Parts: {row.components.join(", ")}</p>
          )}
          <Proofs proof={row.proof} onOpenFile={onOpenFile} />
        </div>
      )}
    </div>
  );
}

/** Where an answer was read, each place with a way to open the file it names. */
export function Proofs({
  proof,
  onOpenFile,
}: {
  proof: string[] | undefined;
  onOpenFile?: (path: string) => void;
}) {
  if (!proof || proof.length === 0) return null;
  return (
    <div className="muted small">
      Read from:
      <ul className="rule-proof">
        {proof.map((p, i) => {
          const file = proofFile(p);
          return (
            <li key={i}>
              <code>{p}</code>
              {file && onOpenFile && (
                <>
                  {" "}
                  <button
                    type="button"
                    className="link"
                    onClick={() => onOpenFile(file)}
                    title={`Open ${file} in the View / Edit tab`}
                  >
                    open {file}
                  </button>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
