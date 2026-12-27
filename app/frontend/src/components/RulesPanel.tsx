import { Component, useState, type ReactNode } from "react";
import { RulesPanelLine, type PanelSource } from "./ReportRuns";
import { CARD, MEANS, ORDER, Proofs, SKILL, WORD, type Status } from "./RulesReview";

// The design rules as a review panel answered them.
//
// The written rules review is one reviewer's, and nobody is made to redo it:
// it went on describing a board that had been rebuilt three times. A panel run
// now asks each of its reviewers every rule and writes what each one said to
// .pipeline/rules_panel.json, so the rules are answered again whenever the
// panel is run. This shows that file: each rule under the least settled answer
// it got, marked where the reviewers differ, with every reviewer's own answer
// one click below. One reviewer's pass does not settle what another found
// open, and which of them is right is not something the app can know.

export type RulesPanelAnswer = {
  endpoint: string;
  model_id: string;
  status: Status;
  finding: string;
  proof: string[];
  action: string;
  components: string[];
};

export type RulesPanelRule = {
  id: string;
  title: string;
  skill: string;
  blocking: boolean;
  /** The least settled of the answers; null when nobody answered the rule. */
  status: Status | null;
  differ: boolean;
  answers: RulesPanelAnswer[];
};

export type RulesPanelReport = {
  report: "rules_panel";
  generated_at: string;
  board: string | null;
  /** No reviewer was asked the rules; `reason` says why. */
  skipped: boolean;
  reason?: string;
  panel: {
    endpoint: string;
    model_id: string;
    asked: boolean;
    not_asked: string;
    answered: number;
    unread: number;
    error: string;
  }[];
  rules: RulesPanelRule[];
  summary: {
    panelists: number;
    asked: number;
    answered: number;
    counts: Record<Status, number>;
    unanswered: number;
    differ: number;
    blocking_open: { id: string; status: Status }[];
  };
  problems: string[];
  shown: {
    rules: string[];
    documents: string[];
    artifacts: string[];
    missing: string[];
    left_out: { path: string; why: string }[];
  };
  needs_tokens: number;
  trust_summary?: string;
};

const TITLE = "Answered by the review panel";

export function RulesPanel({
  report,
  source,
  onOpenFile,
}: {
  /** The parsed file; "missing" when there is none, null while it is fetched. */
  report: RulesPanelReport | null | "missing";
  /** The run that asked, and whether the board has moved on since. */
  source?: PanelSource;
  onOpenFile?: (path: string) => void;
}) {
  if (report === null) return null;
  if (report === "missing")
    return (
      <div className="rules-part">
        <h4 className="rules-part-title">{TITLE}</h4>
        <div className="muted small">
          No review panel has answered the rules yet. Run <strong>Review panel</strong>: each
          reviewer that answers the review is then asked every rule, and their answers show here.
        </div>
      </div>
    );
  // A file that is not JSON arrives as its text, and one from some other
  // writer as some other object.
  if (
    typeof report !== "object" ||
    !Array.isArray(report.rules) ||
    !Array.isArray(report.panel) ||
    !Array.isArray(report.problems) ||
    !report.summary?.counts ||
    !Array.isArray(report.summary.blocking_open) ||
    !Array.isArray(report.shown?.documents) ||
    !Array.isArray(report.shown.artifacts) ||
    !Array.isArray(report.shown.missing) ||
    !Array.isArray(report.shown.left_out)
  )
    return <Unreadable />;
  // That check is of the file's outline. A part that is there and misshapen
  // further in (a rule that is not a rule, a size that is not a number) is
  // found only by showing it, so what shows it is kept from taking the rest
  // of the tab down with it (Codex, PR #206).
  return (
    <Contained report={report}>
      <Answers report={report} source={source} onOpenFile={onOpenFile} />
    </Contained>
  );
}

/** In place of answers that cannot be shown. Not "no answers": a file is
 *  there, and saying otherwise would hide that a run wrote one. */
function Unreadable() {
  return (
    <div className="rules-part">
      <h4 className="rules-part-title">{TITLE}</h4>
      <div className="rules-invalid">
        <strong>
          <code>.pipeline/rules_panel.json</code> is there but cannot be read as a panel's answers.
        </strong>
        <div className="muted small">Run the review panel again to have it written afresh.</div>
      </div>
    </div>
  );
}

/** Shows `Unreadable` in place of children that fail to render, until it is
 *  given another report to try. */
class Contained extends Component<{ report: unknown; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidUpdate(before: { report: unknown }) {
    // The tab fetches the file again after a run: the new one may be whole.
    if (this.state.failed && before.report !== this.props.report) this.setState({ failed: false });
  }

  render() {
    return this.state.failed ? <Unreadable /> : this.props.children;
  }
}

function Answers({
  report,
  source,
  onOpenFile,
}: {
  report: RulesPanelReport;
  source?: PanelSource;
  onOpenFile?: (path: string) => void;
}) {
  if (report.skipped)
    return (
      <div className="rules-part">
        <h4 className="rules-part-title">{TITLE}</h4>
        <div className="muted small">The reviewers were not asked the rules: {report.reason}</div>
        <Members report={report} />
        <RulesPanelLine source={source} />
      </div>
    );

  const s = report.summary;
  const total = report.rules.length;
  const byId = new Map(report.rules.map((r) => [r.id, r]));
  const counts = ORDER.map((st) => [st, s.counts[st] ?? 0] as const).filter(([, n]) => n > 0);
  // A blocking rule nobody answered was not judged. "No blocking rule is
  // open" would then be true of a panel that said nothing about it.
  const unjudged = report.rules.filter((r) => r.blocking && r.status === null);
  const skills = [...new Set(report.rules.map((r) => r.skill))];

  return (
    <div className="rules-part">
      <h4 className="rules-part-title">
        {TITLE}: {s.answered} of {s.panelists} reviewers
      </h4>
      <Members report={report} total={total} />
      {/* Above the verdicts: answers about an earlier board must be read as that. */}
      <RulesPanelLine source={source} />
      {report.trust_summary && <p className="muted small">{report.trust_summary}</p>}

      {s.blocking_open.length > 0 ? (
        <div className="rules-banner fail" role="alert">
          <strong>
            {s.blocking_open.length} blocking {s.blocking_open.length === 1 ? "rule is" : "rules are"}{" "}
            open by the panel's answers.
          </strong>{" "}
          At least one reviewer left {s.blocking_open.length === 1 ? "it" : "each"} open:
          <ul>
            {s.blocking_open.map((b) => (
              <li key={b.id}>
                <code>{b.id}</code> {byId.get(b.id)?.title}: {WORD[b.status]}
              </li>
            ))}
          </ul>
        </div>
      ) : unjudged.length > 0 ? null : (
        <div className="rules-banner ok">No blocking rule is open by the panel's answers.</div>
      )}
      {unjudged.length > 0 && (
        <div className="rules-banner fail" role="alert">
          <strong>
            No reviewer answered {unjudged.length} blocking {unjudged.length === 1 ? "rule" : "rules"}.
          </strong>{" "}
          The panel cannot say the board is ready to order:
          <ul>
            {unjudged.map((r) => (
              <li key={r.id}>
                <code>{r.id}</code> {r.title}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="rules-counts">
        {counts.map(([st, n]) => (
          <span key={st} className={`badge ${CARD[st] === "skip" ? "info" : CARD[st]}`} title={MEANS[st]}>
            {n} {WORD[st]}
          </span>
        ))}
        {s.unanswered > 0 && (
          <span className="badge info" title="No reviewer gave an answer that could be read.">
            {s.unanswered} not answered
          </span>
        )}
        {s.differ > 0 && (
          <span
            className="badge warn"
            title="The reviewers gave these rules different statuses. Each is headed by the least settled answer; open the rule to read every reviewer's."
          >
            {s.differ} where reviewers differ
          </span>
        )}
      </div>

      {skills.map((skill) => (
        <div key={skill} className="rules-group">
          <h4 title={`From the ${skill} skill`}>{SKILL[skill] ?? skill}</h4>
          <div className="check-list">
            {report.rules
              .filter((r) => r.skill === skill)
              .map((r) => (
                <PanelRuleRow key={r.id} rule={r} onOpenFile={onOpenFile} />
              ))}
          </div>
        </div>
      ))}

      {report.problems.length > 0 && (
        <details className="rules-more">
          <summary>
            {report.problems.length}{" "}
            {report.problems.length === 1
              ? "answer does not stand as an answer"
              : "answers do not stand as answers"}
          </summary>
          <p className="muted small">
            Each is kept as its reviewer gave it. These are the ones to open first: a pass that
            cites no place, a gap with nothing to change, a line cited that the reviewer was not
            shown.
          </p>
          <ul>
            {report.problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </details>
      )}
      <Shown report={report} />
    </div>
  );
}

function Members({ report, total }: { report: RulesPanelReport; total?: number }) {
  if (report.panel.length === 0) return null;
  return (
    <div className="panel-members">
      {report.panel.map((m) => {
        const state = !m.asked ? "not asked" : m.error ? "no answer" : `${m.answered} of ${total ?? m.answered}`;
        return (
          <span
            key={m.model_id}
            className={`badge ${!m.asked ? "info" : m.error ? "fail" : "ok"}`}
            title={!m.asked ? m.not_asked : m.error || undefined}
          >
            {m.model_id} · {state}
          </span>
        );
      })}
    </div>
  );
}

function Shown({ report }: { report: RulesPanelReport }) {
  const { documents, artifacts, missing, left_out } = report.shown;
  return (
    <details className="rules-more">
      <summary>What the reviewers were shown</summary>
      <p className="muted small">
        Every reviewer asked the rules is shown the same, whole: {report.needs_tokens.toLocaleString("en-US")}{" "}
        tokens of context window with room for the answer. A reviewer whose window is smaller is
        not asked.
      </p>
      <ul>
        <li>The text of the rules.</li>
        <li>Design documents: {documents.length > 0 ? documents.join(", ") : "none"}.</li>
        <li>Pipeline reports: {artifacts.length > 0 ? artifacts.join(", ") : "none"}.</li>
        {missing.length > 0 && <li>Not there to show: {missing.join(", ")}.</li>}
        {left_out.length > 0 && (
          <li>Left out: {left_out.map((x) => `${x.path} (${x.why})`).join(", ")}.</li>
        )}
      </ul>
    </details>
  );
}

function PanelRuleRow({
  rule,
  onOpenFile,
}: {
  rule: RulesPanelRule;
  onOpenFile?: (path: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const card = rule.status === null ? "skip" : CARD[rule.status];
  return (
    <div className={`check-card ${card}`}>
      <button
        type="button"
        className="check-head rule-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        title={open ? `Hide ${rule.id}` : `Show what each reviewer answered for ${rule.id}, where it read it, and what to change`}
      >
        <code className="rule-id">{rule.id}</code>
        <span className="rule-title">{rule.title}</span>
        {rule.blocking && (
          <span className="badge fail" title="An open blocking rule means the board is not ready to order.">
            blocking
          </span>
        )}
        {rule.differ && (
          <span
            className="badge warn"
            title="The reviewers gave this rule different statuses. It is headed by the least settled of them."
          >
            reviewers differ
          </span>
        )}
        <span
          className="check-state"
          title={rule.status === null ? "No reviewer gave an answer that could be read." : MEANS[rule.status]}
        >
          {rule.status === null ? "not answered" : WORD[rule.status]}
        </span>
        <span className="chevron">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="check-body">
          {rule.answers.length === 0 && (
            <p className="muted">No reviewer gave an answer to this rule that could be read.</p>
          )}
          {rule.answers.map((a) => (
            <div key={a.model_id} className="rule-answer">
              <div className="rule-answer-head">
                <strong>{a.model_id}</strong>{" "}
                <span className={`badge ${CARD[a.status] === "skip" ? "info" : CARD[a.status]}`} title={MEANS[a.status]}>
                  {WORD[a.status]}
                </span>
              </div>
              <p>{a.finding}</p>
              {a.action.trim() && (
                <p>
                  <strong>What to change:</strong> {a.action}
                </p>
              )}
              {a.components.length > 0 && (
                <p className="muted small">Parts: {a.components.join(", ")}</p>
              )}
              <Proofs proof={a.proof} onOpenFile={onOpenFile} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
