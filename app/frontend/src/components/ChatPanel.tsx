import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ApiError, ChatMessage, ConversationMeta, Proposal, del, getJSON, postJSON, readSSE } from "../api";
import { CHAT_PROMPTS, isDemo } from "../demo";
import { onCommitted } from "../commitEvents";
import { AskRequest, onAskChat, setChatReady, takePending } from "../askChat";
import { Markdown } from "./Markdown";
import { ProposalCard } from "./ProposalCard";
import { SlashCommand, SlashPopover, useSlashCommands } from "./SlashCommands";
import { useVerticalResizable } from "../useResizable";
import { Menu, tail } from "./Menu";
import {
  ACCEPTED,
  Attachment,
  dragHasFiles,
  filesFromTransfer,
  humanSize,
  upload,
} from "../attachments";
import { ChatQueue, QueuedMessage, TurnEnd, queueKey } from "../chatQueue";

/**
 * The design conversation, next to the project it is about.
 *
 * This panel exists to delete a workflow: ideate in another app, copy markdown
 * into a project folder by hand, run the pipeline, carry the errors back to the
 * other app, repeat. Here the assistant reads the project's own files and
 * artifacts, and changes arrive as diffs to accept.
 *
 * Streaming follows the same shape as the stage runner — POST starts a turn,
 * SSE carries it — so a mid-answer refresh reattaches instead of losing the
 * reply.
 */

type Props = {
  projectId: string;
  /** Bumped after an accepted edit so the editor, diff, and board views refetch. */
  onApplied: () => void;
  /** The assistant pointing at something in the board while it talks about it. */
  onHighlight?: (designators: string[], nets: string[]) => void;
};

type LiveTool = { id: string; name: string; input: Record<string, unknown>; done?: boolean; error?: boolean };

/** A tool call parked waiting for a human. The turn is idle, not stuck — it
 *  resumes the moment this is answered, and expires as a denial. */
type Approval = { call_id: string; tool: string; kind: string; summary: string };

// Short, and bounded. A turn nobody is watching still finishes and still lands
// in the transcript, so the job here is to ride out a blip, not to guarantee
// delivery — after this the panel says where the answer went and stops.
const RECONNECT_ATTEMPTS = 4;
const RECONNECT_BACKOFF_MS = [400, 1000, 2000, 4000];

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** How a turn stopped being watchable. Everything but `ended` is a turn that
 *  did not answer: it failed, was stopped, or the server no longer has it. */
type TurnOutcome = "ended" | "not_live" | "error" | "cancelled";

/** Why a question ended up with no answer — the two cases read differently. */
type LostReason = "not_live" | "transient";

/**
 * Which end of the transcript is the newest.
 *
 * Every messaging app puts the new message at the bottom; every inbox puts it
 * at the top. Both conventions are entrenched and neither is wrong, so this is
 * a setting rather than an argument — and it is remembered, because it is a
 * habit rather than a per-conversation decision.
 *
 * What reverses is the *turn*, not the line. A turn — a question and everything
 * that answered it — still reads top to bottom, the way a mail thread does
 * inside an inbox that lists threads newest-first. Reversing the flat list
 * instead would put each answer above its own question and run the tool calls
 * backwards, which is not what "newest on top" means anywhere.
 */
type Order = "oldest" | "newest";

const ORDER_KEY = "blpl.chatOrder";

const readOrder = (): Order => (localStorage.getItem(ORDER_KEY) === "newest" ? "newest" : "oldest");

/** Split a flat transcript into turns. A turn opens at each user message. */
export function toTurns(messages: ChatMessage[]): { key: number; items: { i: number; m: ChatMessage }[] }[] {
  const out: { key: number; items: { i: number; m: ChatMessage }[] }[] = [];
  messages.forEach((m, i) => {
    if (m.role === "user" || out.length === 0) out.push({ key: i, items: [] });
    out[out.length - 1].items.push({ i, m });
  });
  return out;
}

/** The last thing said, if the transcript ends on the user — i.e. nothing answered. */
export function unansweredTail(messages: ChatMessage[]): ChatMessage | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    // tool_results are bookkeeping between an assistant turn and its
    // continuation; they say nothing about whether the user got an answer.
    if (m.role === "tool_results") continue;
    if (m.role === "error") {
      // A stop was the user's own decision — offering to undo it would be
      // arguing with them. A failure is not an answer, so keep looking back
      // for the question it failed to answer.
      if ((m.metadata as any)?.cancelled) return null;
      continue;
    }
    return m.role === "user" ? m : null;
  }
  return null;
}

/** The turn id a 409 is pointing at, or null if this is some other failure. */
function turnInFlightId(e: unknown): string | null {
  if (!(e instanceof ApiError) || e.status !== 409) return null;
  const detail = e.detail as { error?: string; turn_id?: string } | undefined;
  return detail?.error === "turn_in_flight" && detail.turn_id ? detail.turn_id : null;
}

/**
 * The panel's commit warning after a proposal is decided.
 *
 * A failed commit sets it. A later accept that commits clears it: the commit
 * stages the whole checkout, so it also commits whatever the failed one left,
 * and a warning still claiming that edit is uncommitted would be wrong.
 * A rejection says nothing about git, so it leaves the warning alone.
 */
export function nextCommitWarning(
  prev: string | null,
  status: string,
  warning?: string,
): string | null {
  if (warning) return warning;
  if (status === "accepted") return null;
  return prev;
}

export function ChatPanel({ projectId, onApplied, onHighlight }: Props) {
  const [conversations, setConversations] = useState<ConversationMeta[]>([]);
  const [filename, setFilename] = useState<string | null>(null);
  // Which conversation is on screen, readable from inside a running async loop.
  //
  // A turn belongs to a conversation and outlives being looked at: it runs on
  // the server, and the user is free to go and read something else while it
  // works. What must not happen is a turn writing into a conversation that is
  // no longer open — its `finally` reloads the transcript, and with a stale
  // closure that reload replaces whatever you switched to with what you left.
  // Every state write from a turn is gated on this still naming its owner.
  const openRef = useRef<string | null>(null);
  // The project, for the same reason: the panel is reused across projects, and
  // a turn that ends after a switch must not act on the one switched to.
  const projectRef = useRef(projectId);
  projectRef.current = projectId;
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [decided, setDecided] = useState<Record<string, string>>({});
  // An accepted edit whose commit failed. Kept here, not on the card, because
  // the card is gone the moment the proposal is decided.
  const [commitWarning, setCommitWarning] = useState<string | null>(null);
  // A warning about project A must not survive into project B (the panel is
  // reused across projects), and any successful commit here — a save, an
  // upload — also commits what the failed one left, so it clears it too.
  useEffect(() => {
    setCommitWarning(null);
    return onCommitted(projectId, () => setCommitWarning(null));
  }, [projectId]);

  const [input, setInput] = useState("");
  // Uploaded and waiting to ride along with the next message. Upload happens on
  // pick/paste/drop rather than on send, so a slow datasheet does not sit in
  // front of the send button.
  const [attached, setAttached] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [liveText, setLiveText] = useState("");
  // Segments already closed this turn. A loop that reads a file, thinks, then
  // proposes is several provider turns; without the seam they render as one
  // run-on paragraph until the persisted version reloads.
  const [liveSegments, setLiveSegments] = useState<string[]>([]);
  const [liveTools, setLiveTools] = useState<LiveTool[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [turnId, setTurnId] = useState<string | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  // Which endpoint answers, chosen per turn rather than stored. "Ask the big
  // model about this one" is a decision about a question, not a change of
  // configuration — persisting it is how a frontier model ends up billed for a
  // week of small talk.
  const [endpoints, setEndpoints] = useState<
    { id: string; name: string; model: string; capabilities: string[]; default: boolean }[]
  >([]);
  // The chosen endpoint's id, or "" for the routed one. The id is what a turn
  // is sent with; the name is only what the picker shows.
  const [chosenEndpoint, setChosenEndpoint] = useState("");
  const endpointRef = useRef(chosenEndpoint);
  endpointRef.current = chosenEndpoint;
  const [showArchived, setShowArchived] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A question the server was answering when it stopped existing. Held so the
  // panel can say so and offer to ask it again, rather than leaving it looking
  // like the assistant simply had nothing to say.
  const [lost, setLost] = useState<{ message: ChatMessage; reason: LostReason } | null>(
    null,
  );

  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Set below. The open effect must not depend on `watch` directly: `watch`
  // changes identity whenever the conversation does, and depending on it would
  // re-run the effect mid-turn and reload the conversation underneath itself.
  const watchRef = useRef<((id: string) => Promise<void>) | null>(null);
  // Messages waiting on an answer, and the send they go out through. The queue
  // lives outside state so the end of a turn reads it as it is, not as it was.
  const [, setQueueTick] = useState(0);
  const [queue] = useState(() => new ChatQueue(() => setQueueTick((n) => n + 1)));
  const postRef = useRef<
    | ((text: string, sent: Attachment[], conversation: string, queued?: { key: string; item: QueuedMessage }) => Promise<void>)
    | null
  >(null);
  // Read inside the reconnect loop, which is a plain async loop and would
  // otherwise close over a stale copy of any state value.
  const cancelledRef = useRef(false);
  // Set when the failure the stream reported is already written to the
  // transcript, and whether asking again could plausibly work.
  const persistedErrorRef = useRef(false);
  const retryableRef = useRef(false);

  // Which end new material arrives at. Chat apps put it at the bottom; an inbox
  // puts it at the top, and there is no reason the reader should not choose.
  const [order, setOrder] = useState<Order>(readOrder);
  const newestFirst = order === "newest";

  // Whether the reader is parked at the end new material arrives at.
  //
  // Load-bearing that this is tracked from the scroll event rather than
  // measured inside the effect. The old code measured *after* React had
  // committed, so the new content was already in the box: anything taller than
  // the 120px slack — an approval card, a tool block, a long answer — made the
  // box look scrolled-away at the exact moment it had not been, and the view
  // stayed put. Small streaming deltas stayed under the threshold, which is why
  // following a plain answer worked and being asked a question did not.
  const stick = useRef(true);
  // Something arrived while they were reading elsewhere. Worth saying out loud
  // rather than silently leaving it off-screen — a turn parked on an approval
  // is stopped until it is answered, and nothing about the panel showed that.
  const [missed, setMissed] = useState(false);

  const anchored = useCallback(
    (el: HTMLElement) =>
      newestFirst ? el.scrollTop < 120 : el.scrollHeight - el.scrollTop - el.clientHeight < 120,
    [newestFirst],
  );

  const toAnchor = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = newestFirst ? 0 : el.scrollHeight;
    stick.current = true;
    setMissed(false);
  }, [newestFirst]);

  // Layout, not passive: scrolling in a plain effect lets the browser paint the
  // pre-scroll frame first, which shows as a jump on every arrival.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (stick.current) {
      el.scrollTop = newestFirst ? 0 : el.scrollHeight;
      setMissed(false);
    } else {
      setMissed(true);
    }
    // `newestFirst` is deliberately absent: flipping the order is handled below,
    // where it always re-anchors. Reacting to it here as well would fight that.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, liveText, liveSegments, liveTools, proposals, approvals]);

  // Reversing the transcript, or opening a different one, invalidates where the
  // view was pointing. Both go back to the end things arrive at.
  useLayoutEffect(() => {
    toAnchor();
  }, [order, filename, toAnchor]);

  const fetchConversation = useCallback(
    (name: string) =>
      getJSON<{ events: ChatMessage[]; active_turn?: string | null }>(
        `/api/projects/${projectId}/conversations/${name}`,
      ),
    [projectId],
  );

  const loadConversation = useCallback(
    async (name: string) => {
      const convo = await fetchConversation(name);
      // Moved on while it loaded (a new conversation started by "Ask chat
      // agent about this" while the pane's first load was in flight): a late
      // answer must not replace the open conversation's transcript with the
      // one left behind (Codex, PR #50).
      if (openRef.current !== name) return null;
      setMessages(convo.events);
      const active = convo.active_turn ?? null;
      // No turn running, and the last thing in the transcript is still the
      // question. Nothing is going to answer it.
      //
      // This used to be decided only inside `watch`, which means it was only
      // ever noticed by a panel that was *watching when the turn died*. Reload
      // the page, or restart the server, and the same conversation came back
      // with an unanswered question, no explanation and nothing to press —
      // which is the exact situation where being offered the question back is
      // most useful, since the turn is definitively gone rather than maybe
      // still running somewhere.
      if (!active) {
        const orphan = unansweredTail(convo.events);
        setLost(orphan ? { message: orphan, reason: "not_live" } : null);
      }
      return active;
    },
    [fetchConversation],
  );

  /** The transcript as the server has it, for a caller that needs to inspect it. */
  const loadMessages = useCallback(
    async (name: string) => (await fetchConversation(name)).events,
    [fetchConversation],
  );

  const refreshProposals = useCallback(
    () =>
      getJSON<Proposal[]>(`/api/projects/${projectId}/proposals`)
        .then(setProposals)
        .catch(() => setProposals([])),
    [projectId],
  );

  // Pick up the newest conversation on project switch, creating one on a fresh
  // project so the first message never needs a setup step.
  useEffect(() => {
    let cancelled = false;
    // Nothing is open until this project's list answers. The old project's
    // conversation stayed "open" meanwhile, so an Ask arriving in that window
    // was answered at once, and the list landing afterwards replaced the
    // conversation the Ask had just created (Codex, PR #50). With nothing
    // open, an Ask waits and is taken when this load opens one.
    openRef.current = null;
    setFilename(null);
    setMessages([]);
    setLiveText("");
    setLiveTools([]);
    setError(null);
    (async () => {
      const list = await getJSON<ConversationMeta[]>(`/api/projects/${projectId}/conversations`);
      if (cancelled) return;
      // The server returns most-recently-active first, so the newest thread is
      // at the head. This took the tail, which is the *oldest* — so every
      // reload dropped you into the first conversation the project ever had.
      let chosen = list[0];
      if (!chosen) {
        chosen = await postJSON<ConversationMeta>(`/api/projects/${projectId}/conversations`, {
          title: "design",
        });
      }
      setConversations(list.length ? list : [chosen]);
      openRef.current = chosen.filename;
      setFilename(chosen.filename);
      const live = await loadConversation(chosen.filename);
      await refreshProposals();
      // An answer already in progress — this tab reloaded, or another one
      // started it. Attaching replays it from the top, so it reads as though
      // the panel had been open the whole time.
      if (live && !cancelled) void watchRef.current?.(live);
    })().catch((e) => !cancelled && setError((e as Error).message));
    return () => {
      cancelled = true;
    };
  }, [projectId, loadConversation, refreshProposals]);

  /** Open a different conversation in this project. */
  const openConversation = useCallback(
    async (name: string) => {
      if (name === filename) return;
      // No longer refused while a turn is running. The turn is on the server
      // and keeps going; refusing only stopped you *looking* at anything else
      // for as long as it took, which on a long extraction is minutes. What
      // made it unsafe was the reload in `watch`'s finally reaching for a
      // stale `filename` — that is now gated on ownership instead.
      openRef.current = name;
      setFilename(name);
      setMessages([]);
      setLiveText("");
      setLiveSegments([]);
      setLiveTools([]);
      setApprovals([]);
      setProgress(null);
      setTurnId(null);
      setStreaming(false);
      setLost(null);
      setAttached([]);
      setError(null);
      const live = await loadConversation(name).catch((e) => {
        setError((e as Error).message);
        return null;
      });
      // They may have moved on again while that was in flight.
      if (openRef.current !== name) return;
      // Each conversation has its own turn. Switching into one with an answer
      // in progress should show that answer, not a frozen transcript.
      if (live) void watchRef.current?.(live);
    },
    [filename, loadConversation],
  );

  const newConversation = async () => {
    const created = await postJSON<ConversationMeta>(`/api/projects/${projectId}/conversations`, {
      title: "design",
    });
    setConversations((c) => [...c, created]);
    openRef.current = created.filename;
    setFilename(created.filename);
    setMessages([]);
    setLiveText("");
    setLiveSegments([]);
    setLiveTools([]);
    setApprovals([]);
    setProgress(null);
    setTurnId(null);
    setStreaming(false);
    setLost(null);
    setAttached([]);
  };

  /**
   * Watch a turn until it ends, reattaching if the connection drops.
   *
   * The turn runs on the server, not in this tab. Losing the stream is
   * therefore a viewing problem, not a turn problem — the answer is still being
   * written, and the server replays it from the top to whoever attaches. What
   * used to happen instead: the fetch body broke, the panel printed the
   * browser's "network error", and the only offered move — send it again — was
   * refused, because the turn it collided with was the one whose output had
   * just gone missing.
   *
   * Each attach replays the whole turn, so state is rebuilt from scratch on
   * every attempt rather than resumed. That is what makes a reconnect
   * idempotent, and it is why the buffers are cleared here and not by the
   * caller.
   */
  const follow = useCallback(
    async (id: string, owner: string | null): Promise<TurnOutcome> => {
      // The turn belongs to `owner`. If the reader has gone elsewhere, keep
      // reading the stream — the terminal event still has to be seen so the
      // loop ends and the transcript reconciles — but write nothing to a screen
      // that is now showing a different conversation.
      const mine = () => openRef.current === owner;
      if (mine()) setTurnId(id);
      cancelledRef.current = false;
      persistedErrorRef.current = false;
      retryableRef.current = false;
      let outcome: TurnOutcome = "ended";
      let attempt = 0;
      for (;;) {
        // Replay is from the top every time; start from an empty slate so a
        // reconnect cannot double the text it already showed. Only when this
        // turn owns the screen — a background reconnect clearing these would
        // wipe the conversation the reader moved to.
        if (mine()) {
          setLiveText("");
          setLiveSegments([]);
          setLiveTools([]);
          setApprovals([]);
        }
        let sawEnd = false;
        outcome = "ended";
        try {
          await readSSE(
            `/api/projects/${projectId}/chat/${id}/events`,
            { method: "GET" },
            (event, payload) => {
              if (event === "done") {
                sawEnd = true;
                // "not_live" means the server has no such turn: it was lost in
                // a restart, or it finished long enough ago to have aged out of
                // the retained buffer. Those need opposite things said about
                // them, and only the transcript can tell them apart — so the
                // reason is carried out to the caller, which reloads it.
                if (payload.stop_reason === "not_live") outcome = "not_live";
                return;
              }
              if (event === "cancelled") {
                sawEnd = true;
                cancelledRef.current = true;
                outcome = "cancelled";
                return;
              }
              if (event === "error") {
                // Terminal, so the loop has to see it whether or not this turn
                // is on screen — otherwise a turn the reader walked away from
                // reconnects four times against a stream that is already over.
                sawEnd = true;
                outcome = "error";
                if (mine()) {
                  setError(payload.detail);
                  // The server persists this same text into the conversation,
                  // so once the transcript reloads it is on screen from there
                  // too. Without this the user reads the identical provider
                  // error twice, which looks like it happened twice.
                  persistedErrorRef.current = true;
                  retryableRef.current = Boolean(payload.retryable);
                }
                return;
              }
              if (!mine()) return;
              if (event === "text_delta") setLiveText((t) => t + payload.text);
              else if (event === "segment")
                setLiveText((t) => {
                  if (t.trim()) setLiveSegments((s) => [...s, t]);
                  return "";
                });
              else if (event === "tool_call")
                setLiveTools((t) => [
                  ...t,
                  { id: payload.id, name: payload.name, input: payload.input },
                ]);
              else if (event === "tool_result")
                setLiveTools((t) =>
                  t.map((x) =>
                    x.id === payload.id ? { ...x, done: true, error: payload.is_error } : x,
                  ),
                );
              // Replay means the same proposal can arrive twice; key on its id
              // rather than appending, or a reconnect shows every card double.
              else if (event === "proposal")
                setProposals((p) =>
                  p.some((x) => x.id === payload.proposal.id) ? p : [...p, payload.proposal],
                );
              else if (event === "progress") setProgress(payload.message);
              else if (event === "ui" && payload.type === "highlight")
                onHighlight?.(payload.designators ?? [], payload.nets ?? []);
              else if (event === "approval_required")
                setApprovals((a) =>
                  a.some((x) => x.call_id === payload.call_id) ? a : [...a, payload as Approval],
                );
              else if (event === "approval_resolved")
                setApprovals((a) => a.filter((x) => x.call_id !== payload.call_id));
              if (event === "start" && payload.model) setModel(payload.model);
            },
          );
          // A stream that ends without a terminal event ended early — the turn
          // is still running and this reader simply lost it.
          if (sawEnd) return outcome;
        } catch (e) {
          // A 4xx is an answer, not a broken pipe: the turn is gone, or this
          // client may not watch it. Retrying cannot change either.
          if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
            if (mine()) setError(e.message);
            return "error";
          }
        }
        // Stop was pressed. Whether the cancelled event arrived or the stream
        // died first, reattaching to a turn the user just ended is the one
        // thing they definitely did not ask for.
        if (cancelledRef.current) return "cancelled";
        attempt += 1;
        if (attempt > RECONNECT_ATTEMPTS) {
          if (mine())
            setError(
              "Lost the connection to this answer. It is still running on the server — " +
                "reopen the project or reload to pick it back up.",
            );
          return "error";
        }
        if (mine())
          setProgress(`Connection dropped — reattaching (${attempt}/${RECONNECT_ATTEMPTS})…`);
        await sleep(RECONNECT_BACKOFF_MS[attempt - 1] ?? 4000);
      }
    },
    [projectId, onHighlight],
  );

  /** Run a turn to completion, then reconcile against what was persisted. */
  const watch = useCallback(
    async (id: string, bound?: { project: string; owner: string }) => {
      // Whose turn this is. A caller that started the turn says so; the refs
      // are what is open *now*, and a queued message posted at the end of an
      // earlier turn can still be awaiting its POST when the reader switches
      // conversations. Read from the refs then, the old conversation's turn
      // was rendered, reconciled and queue-settled as the new one's (Codex,
      // PR #23).
      const owner = bound ? bound.owner : openRef.current;
      const project = bound ? bound.project : projectRef.current;
      const mine = () => openRef.current === owner && projectRef.current === project;
      if (mine()) setStreaming(true);
      let outcome: TurnOutcome = "ended";
      try {
        outcome = await follow(id, owner);
      } finally {
        // Read now, before the awaits below: a turn that starts meanwhile
        // resets both refs for itself.
        const failed = outcome !== "ended" || persistedErrorRef.current;
        // The reader may have moved to another conversation while this ran. The
        // turn still finished, and its result is on disk — but none of the
        // reconciliation below belongs on a screen showing something else. The
        // reload in particular: it used to fetch whatever `filename` was closed
        // over, which is the conversation you *left*, and paste it over the one
        // you had opened.
        if (mine()) {
          setStreaming(false);
          setLiveText("");
          setLiveSegments([]);
          setLiveTools([]);
          setApprovals([]);
          setProgress(null);
          setTurnId(null);
        }
        // The persisted turn is authoritative — reload rather than trusting the
        // deltas we happened to see.
        const reloaded = mine() && owner ? await loadMessages(owner).catch(() => null) : null;
        if (reloaded && mine()) setMessages(reloaded);
        // Not gated: proposals are the project's, not this conversation's, and
        // one produced by a turn you walked away from is still an edit waiting
        // on you. Hiding it until you happened to reload would be the same
        // silent wait the approval card had.
        await refreshProposals();

        // A turn the server no longer has is either an answer that was lost —
        // the process restarted while it was running — or one that finished so
        // long ago it aged out of the retained buffer. The transcript is what
        // tells them apart: if the last thing in it is still the question,
        // nothing ever answered it.
        //
        // This is the case that made a lost answer look like a working app.
        // The stream ended with a well-formed `done`, so the panel treated it
        // as success, reloaded, and showed the question sitting there with no
        // reply and no explanation.
        if (outcome === "not_live" && reloaded) {
          const orphan = unansweredTail(reloaded);
          if (orphan) setLost({ message: orphan, reason: "not_live" });
        }

        // The transcript is now showing the failure; the live copy would be a
        // second one. A transient failure (the provider briefly out of
        // capacity) additionally gets the same one-click retry a lost turn
        // gets — the question is still sitting there unanswered, and asking it
        // again is the whole remedy.
        if (persistedErrorRef.current) {
          setError(null);
          if (retryableRef.current && reloaded) {
            const orphan = unansweredTail(reloaded);
            if (orphan) setLost({ message: orphan, reason: "transient" });
          }
        }

        // Whatever was typed while this turn ran goes now, one message per
        // answer — but only after a clean end, and only into the conversation
        // it was typed in while the reader is still looking at it. Everything
        // else holds the queue and says why; see ChatQueue.settle.
        if (owner) {
          const how: TurnEnd = !mine()
            ? "away"
            : outcome === "not_live"
              ? "not_live"
              : outcome === "cancelled"
                ? "cancelled"
                : failed
                  ? "error"
                  : "ended";
          const key = queueKey(project, owner);
          const next = queue.settle(key, id, how);
          if (next) void postRef.current?.(next.text, next.attached, owner, { key, item: next });
        }
      }
    },
    [follow, loadMessages, refreshProposals, queue],
  );
  watchRef.current = watch;

  /**
   * Ask an orphaned question again.
   *
   * The question is already in the transcript — it was persisted before the
   * turn started, which is the whole reason nothing the user typed is ever
   * lost. So this does not re-post the message; it starts a fresh turn with the
   * same words and the same files, and lets the server append the answer.
   */
  const retryLost = async () => {
    if (!lost || !filename || streaming) return;
    const ids = (lost.message.metadata?.blocks ?? [])
      .filter((b) => b.type === "image" || b.type === "document")
      .map((b) => b.attachment)
      .filter((x): x is string => Boolean(x));
    setLost(null);
    setError(null);
    try {
      const started = await postJSON<{ turn_id: string; model: string }>(
        `/api/projects/${projectId}/conversations/${filename}/chat`,
        { content: lost.message.content, attachments: ids },
      );
      setModel(started.model);
      await watch(started.turn_id);
    } catch (e) {
      const inFlight = turnInFlightId(e);
      if (inFlight) {
        await watch(inFlight);
        return;
      }
      setError((e as Error).message);
      setLost(lost);
    }
  };

  // Composed while a turn was running, waiting for it to end. Typing during a
  // turn is the normal way a conversation goes — a correction, an extra
  // constraint, the thing you forgot — and the input simply refused clicks,
  // silently, with no explanation. Blocking it is defensible only because the
  // server allows one turn per conversation; making the person hold the thought
  // is not. Several may wait; they go in order, one per answer.
  const openKey = filename ? queueKey(projectId, filename) : null;
  const waiting = openKey ? queue.view(openKey) : { items: [], held: null };

  /**
   * Start a turn with this text in this conversation.
   *
   * Everything it needs is passed in or read from a ref, never from this
   * render's state: it is also called from the end of a turn, where state is
   * whatever it was when that turn began. Reading `input` from a stale render
   * is exactly why a queued message used to land back in the box unsent.
   */
  const post = async (
    text: string,
    sent: Attachment[],
    conversation: string,
    queued?: { key: string; item: QueuedMessage },
  ) => {
    const project = projectRef.current;
    const bound = { project, owner: conversation };
    // Whether the reader is still looking at this conversation. A queued
    // message is sent at the end of the turn before it, by which time they
    // may have moved; nothing about it belongs on another conversation's view.
    const here = () => openRef.current === conversation && projectRef.current === project;
    if (here()) {
      setError(null);
      setLost(null);
    }
    // Show the question immediately; the server has already persisted it.
    if (here()) setMessages((m) => [
      ...m,
      {
        role: "user",
        content: text,
        timestamp: "",
        metadata: {
          blocks: sent.map((a) => ({
            type: a.kind,
            attachment: a.id,
            media_type: a.media_type,
            name: a.name,
          })),
        },
      } as ChatMessage,
    ]);

    let id: string;
    try {
      const started = await postJSON<{ turn_id: string; model: string }>(
        `/api/projects/${project}/conversations/${conversation}/chat`,
        {
          content: text,
          attachments: sent.map((a) => a.id),
          endpoint: endpointRef.current,
        },
      );
      if (here()) setModel(started.model);
      id = started.turn_id;
    } catch (e) {
      if (here()) setMessages((m) => m.filter((x, i) => !(i === m.length - 1 && x.content === text)));
      // 409 means a turn is already running here — nearly always this tab's own,
      // whose stream died. The server names it, so the right move is to go and
      // watch it rather than report a collision the user cannot act on. The
      // message was not persisted (the server checks before it writes).
      const inFlight = turnInFlightId(e);
      if (queued) {
        // A queued message keeps its place at the head of the line: behind the
        // turn that beat it, or held with the reason it could not start.
        queue.unshift(
          queued.key,
          queued.item,
          inFlight ? null : `Could not send: ${(e as Error).message}`,
        );
        if (inFlight) await watch(inFlight, bound);
        return;
      }
      // Put it back in the box instead of losing what they typed.
      setInput(text);
      setAttached(sent);
      if (inFlight) {
        setError(null);
        await watch(inFlight, bound);
        return;
      }
      setError((e as Error).message);
      return;
    }
    await watch(id, bound);
  };
  postRef.current = post;

  const send = async () => {
    const text = input.trim();
    // An attachment alone is a message: dropping in a datasheet and asking
    // nothing is a normal opening move, and the server agrees.
    if ((!text && attached.length === 0) || !filename) return;
    if (streaming) {
      // Hold it and clear the box, so it reads as sent rather than ignored.
      queue.push(queueKey(projectId, filename), text, attached);
      setInput("");
      setAttached([]);
      return;
    }
    const sent = attached;
    setInput("");
    setAttached([]);
    await post(text, sent, filename);
  };

  /** The person chose to send the held head of the queue. */
  const sendQueuedNow = () => {
    if (!openKey || !filename || streaming) return;
    const item = queue.takeNow(openKey);
    if (item) void post(item.text, item.attached, filename, { key: openKey, item });
  };

  const attach = useCallback(
    async (files: File[]) => {
      // The demo takes no uploads: a picture dropped here has nobody to look at it.
      if (!files.length || !filename || isDemo()) return;
      setUploading((n) => n + files.length);
      setError(null);
      try {
        const saved = await upload(projectId, filename, files);
        // Content-addressed, so attaching the same file twice is the same id.
        // Dedupe rather than showing one file as two chips that cannot be told
        // apart and remove together.
        setAttached((cur) => {
          const have = new Set(cur.map((a) => a.id));
          return [...cur, ...saved.filter((a) => !have.has(a.id))];
        });
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setUploading((n) => Math.max(0, n - files.length));
      }
    },
    [projectId, filename],
  );

  const fileInput = useRef<HTMLInputElement | null>(null);
  const textarea = useRef<HTMLTextAreaElement | null>(null);

  // "Ask chat agent about this" (askChat.ts): a file, tab or run sent here from
  // anywhere in the app. Taken only once a conversation is open, so a request
  // made while the pane was closed waits for the pane's own first load instead
  // of being overtaken by it. Never sent: the user writes the question.
  const answerAsk = useRef<(r: AskRequest) => Promise<void>>(async () => {});
  answerAsk.current = async (r: AskRequest) => {
    // A failed create must not lose the reference: it was already taken off
    // the pending slot, and nothing awaits this (Codex, PR #50). The text goes
    // into the open conversation's box and the failure is shown.
    if (r.mode === "new") {
      try {
        await newConversation();
      } catch (e) {
        setError(`Could not start a new conversation: ${(e as Error).message}`);
      }
    }
    setInput((cur) => (cur.trim() ? `${cur}\n${r.text}` : r.text));
    requestAnimationFrame(() => {
      const el = textarea.current;
      if (!el) return;
      el.focus();
      const end = el.value.length;
      el.setSelectionRange(end, end);
    });
  };
  useEffect(() => {
    setChatReady(!!filename);
    if (filename) {
      const waiting = takePending();
      if (waiting) void answerAsk.current(waiting);
    }
    return () => setChatReady(false);
  }, [filename]);
  useEffect(
    () =>
      onAskChat(() => {
        if (!openRef.current) return; // the load above takes it
        const waiting = takePending();
        if (waiting) void answerAsk.current(waiting);
      }),
    [],
  );
  // Eight lines to start. A design message is a paragraph and a part number,
  // not a chat line, and the height is remembered so this is a decision made
  // once rather than a drag repeated every session.
  const box = useVerticalResizable("blpl.composerHeight", 188, 96);
  const slash = useSlashCommands(input);

  /** Replace the typed `/cmd` with its text and put the caret where it belongs. */
  const applyCommand = (cmd: SlashCommand) => {
    setInput(cmd.expand);
    const caret = cmd.expand.length - (cmd.caretFromEnd ?? 0);
    // After React has painted the new value, or the selection is set on the
    // old one and immediately overwritten.
    requestAnimationFrame(() => {
      const el = textarea.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  };

  useEffect(() => {
    getJSON<{ endpoints: typeof endpoints }>(`/api/projects/${projectId}/chat/endpoints`)
      .then((r) => setEndpoints(r.endpoints))
      .catch(() => setEndpoints([]));
  }, [projectId]);

  const archive = async (target: string, archived: boolean) => {
    const filename2 = filename;
    try {
      await postJSON(`/api/projects/${projectId}/conversations/${target}/archive`, { archived });
      const list = await getJSON<ConversationMeta[]>(
        `/api/projects/${projectId}/conversations${showArchived ? "?include_archived=true" : ""}`,
      );
      setConversations(list);
      // Archiving the open one moves you to whatever is now most recent, since
      // staying in a conversation you just took off the list is a dead end.
      if (archived && target === filename2) {
        const next = list.find((c) => !c.archived);
        if (next) await openConversation(next.filename);
        else await newConversation();
      }
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const stop = async () => {
    if (!turnId) return;
    cancelledRef.current = true;
    setProgress("Stopping…");
    // The server confirms by ending the stream, which unwinds `watch` and
    // reloads the transcript; nothing to do here but ask.
    await postJSON(`/api/projects/${projectId}/chat/${turnId}/cancel`).catch(() => {});
  };

  const onDecided = (id: string, status: string, warning?: string) => {
    setDecided((d) => ({ ...d, [id]: status }));
    setCommitWarning((prev) => nextCommitWarning(prev, status, warning));
    refreshProposals();
    if (status === "accepted") onApplied();
  };

  const pending = proposals.filter((p) => !decided[p.id]);

  // Which questions are re-asks of an earlier one, by transcript position.
  //
  // This exists because of a specific way the app misled people. A message is
  // persisted the moment it arrives — before the answer is attempted — so a
  // failed turn leaves the question saved. The failure said nothing about
  // that, so the natural reading was "it did not send", and the natural
  // response was to send it again. Nothing on screen contradicted either
  // belief: a long paste renders as a wall of text, and four walls look much
  // like one. Saying it plainly is the only reliable fix.
  const repeats = useMemo(() => {
    const firstSeen = new Map<string, number>();
    const out = new Map<number, number>();
    messages.forEach((m, i) => {
      if (m.role !== "user" || !m.content.trim()) return;
      const prior = firstSeen.get(m.content);
      if (prior === undefined) firstSeen.set(m.content, i);
      else out.set(i, prior);
    });
    return out;
  }, [messages]);

  const here = conversations.find((c) => c.filename === filename);

  // Questions that produced nothing at all. Mirrors the server's rule — the
  // backend re-checks before removing anything, so this is only about which
  // messages offer the control.
  const unanswered = useMemo(() => {
    const out = new Set<number>();
    messages.forEach((m, i) => {
      if (m.role !== "user") return;
      let produced = false;
      let failed = false;
      for (let j = i + 1; j < messages.length; j++) {
        const r = messages[j].role;
        if (r === "user") break;
        if (r === "assistant" || r === "tool_results") {
          produced = true;
          break;
        }
        if (r === "error") failed = true;
      }
      if (failed && !produced) out.add(i);
    });
    return out;
  }, [messages]);

  const removeMessage = async (index: number) => {
    if (!filename) return;
    try {
      await del(`/api/projects/${projectId}/conversations/${filename}/messages/${index}`);
      const reloaded = await loadMessages(filename);
      setMessages(reloaded);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const turns = useMemo(() => toTurns(messages), [messages]);

  // Flattened back out with no wrapper element: `.chat-scroll` is the flex
  // container that gives user messages their right-hand alignment and every
  // entry its gap, and a per-turn <div> would take both away.
  const transcript = (newestFirst ? [...turns].reverse() : turns).flatMap((t) =>
    t.items.map(({ i, m }) => (
      <Message
        key={i}
        message={m}
        projectId={projectId}
        repeatOf={repeats.get(i)}
        onRemove={unanswered.has(i) ? () => void removeMessage(i) : undefined}
      />
    )),
  );

  // The turn in progress, and everything still awaiting an answer. Newest by
  // definition, so it sits at whichever end that is.
  const liveTail = (
    <>
      {liveSegments.map((seg, i) => (
        <div className="msg assistant" key={`seg${i}`}>
          <Markdown text={seg} />
        </div>
      ))}
      {liveTools.map((t) => (
        <ToolLine key={t.id} tool={t} />
      ))}
      {approvals.map((a) => (
        <ApprovalCard
          key={a.call_id}
          approval={a}
          onDecide={async (approved) => {
            if (!turnId) return;
            await postJSON(
              `/api/projects/${projectId}/chat/${turnId}/approvals/${a.call_id}`,
              { approved },
            ).catch((e) => setError((e as Error).message));
            setApprovals((list) => list.filter((x) => x.call_id !== a.call_id));
          }}
        />
      ))}
      {progress && streaming && <div className="muted small pad">{progress}</div>}
      {liveText && (
        <div className="msg assistant">
          <Markdown text={liveText} />
        </div>
      )}
      {streaming && !liveText && liveTools.length === 0 && (
        <div className="muted pad">Thinking…</div>
      )}

      {pending.map((p) => (
        <ProposalCard key={p.id} projectId={projectId} proposal={p} onDecided={onDecided} />
      ))}
      {commitWarning && (
        <div className="gate-error" role="alert">
          {commitWarning}{" "}
          <button className="link" onClick={() => setCommitWarning(null)} title="Hide this warning">
            Dismiss
          </button>
        </div>
      )}

      {lost && (
        <div className="turn-lost">
          <div>
            <strong>
              {lost.reason === "transient"
                ? "The model provider was busy."
                : "That answer was lost."}
            </strong>
            <div className="muted small">
              {lost.reason === "transient"
                ? "This is a capacity problem at the provider, not a problem with your " +
                  "question — nothing about the message needs changing. Asking again " +
                  "usually works."
                : "The server stopped holding this turn — usually because it restarted " +
                  "mid-answer. Your question is safe and still here; nothing replied to it. " +
                  "Asking again resumes rather than starting over: anything the turn " +
                  "finished — a datasheet scouted, an extraction task completed, a file " +
                  "written — is on disk and gets reused."}
            </div>
          </div>
          <span className="spacer" />
          <button onClick={() => void retryLost()} disabled={streaming} title="Send the same question again">
            Ask again
          </button>
          <button className="link" onClick={() => setLost(null)} title="Hide this notice">
            Dismiss
          </button>
        </div>
      )}

      {error && <div className="gate-error">{error}</div>}
    </>
  );

  return (
    <div className="chat">
      <div className="chat-head">
        {/* Two controls stay in the bar, because they are the two you change
            mid-session: who answers, and what answered. Everything else — which
            conversation, which way it reads, archiving, starting a new one — is
            set once and then lives in the menu at the end. */}
        <select
          className="chat-picker model-picker"
          value={chosenEndpoint}
          disabled={endpoints.length === 0}
          title={
            chosenEndpoint
              ? `Answering with ${
                  endpoints.find((e) => e.id === chosenEndpoint)?.name ?? "the chosen endpoint"
                }`
              : "Which model answers — for this turn, not saved"
          }
          onChange={(e) => setChosenEndpoint(e.target.value)}
        >
          <option value="">
            {endpoints.find((e) => e.default)
              ? `routed (${endpoints.find((e) => e.default)!.name})`
              : "routed"}
          </option>
          {endpoints.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name}
              {e.capabilities.includes("vision") ? " · sees" : ""}
              {e.capabilities.includes("thinking") ? " · reasons" : ""}
            </option>
          ))}
        </select>
        {/* The model that actually answered, which is not always the one asked:
            the chain falls through. Fixed width and tail-truncated — the end of
            a model id is the part that identifies it. */}
        {model && (
          <span className="muted small model-now mono" title={model}>
            {tail(model, 22)}
          </span>
        )}
        <span className="spacer" />
        <Menu
          align="right"
          title="Conversations, order, archiving"
          label={
            <>
              <span className="menu-kicker">Session</span>
              <span className="menu-value">{tail(here?.slug ?? "none", 16)}</span>
            </>
          }
        >
          <label className="menu-field">
            <span>Conversation</span>
            <select
              value={filename ?? ""}
              disabled={conversations.length === 0}
              title="Switch to another conversation in this project"
              onChange={(e) => void openConversation(e.target.value)}
            >
              {conversations.map((c) => (
                <option key={c.filename} value={c.filename}>
                  {c.archived ? "📦 " : ""}
                  {c.slug} · {c.message_count} msg
                </option>
              ))}
            </select>
          </label>
          <label className="menu-check" title="List archived conversations too">
            <input
              type="checkbox"
              checked={showArchived}
              onChange={async (e) => {
                setShowArchived(e.target.checked);
                const list = await getJSON<ConversationMeta[]>(
                  `/api/projects/${projectId}/conversations${e.target.checked ? "?include_archived=true" : ""}`,
                ).catch(() => []);
                setConversations(list);
              }}
            />{" "}
            {/* "archived" on its own read as a state this session was in,
                rather than a filter on the list above it. */}
            <span>Show archived sessions</span>
          </label>
          <label className="menu-field">
            <span>Message order</span>
            <select
              value={order}
              title="Where the newest message sits; whole turns move, not single lines"
              onChange={(e) => {
                const next = e.target.value as Order;
                setOrder(next);
                localStorage.setItem(ORDER_KEY, next);
              }}
            >
              <option value="oldest">Newest last ↓</option>
              <option value="newest">Newest first ↑</option>
            </select>
          </label>
          <div className="menu-sep" />
          {filename && (
            <button
              className="menu-item"
              disabled={streaming}
              title={
                streaming
                  ? "Not while this session is being answered — archiving moves the file the answer is being written into"
                  : "Take this conversation off the list — it is kept, not deleted"
              }
              onClick={() => void archive(filename, !(here?.archived ?? false))}
            >
              {here?.archived ? "Unarchive this session" : "Archive this session"}
            </button>
          )}
          <button className="menu-item" onClick={newConversation} title="Start an empty conversation. The current one is kept.">
            New session
          </button>
          {/* The one thing still held back, and why. A disabled control with no
              stated reason is the same silent failure as an error nobody can
              see — you are left guessing whether it is broken or forbidden. */}
          {streaming && (
            <p className="menu-note">
              This session is being answered. You can switch away and come back —
              the answer keeps running and picks up where it left off. Archiving
              waits until it finishes.
            </p>
          )}
        </Menu>
      </div>

      <div
        className="chat-scroll"
        ref={scrollRef}
        onScroll={(e) => {
          const at = anchored(e.currentTarget);
          stick.current = at;
          if (at) setMissed(false);
        }}
      >
        {messages.length === 0 && !streaming && isDemo() && (
          <div className="pad demo-prompts">
            <p className="muted">
              This assistant is scripted: there is no AI model behind it here. It knows these
              requests, and what it does for them is real. It reads your files, proposes edits you
              review, and runs the checks.
            </p>
            {CHAT_PROMPTS.map((p) => (
              <button key={p} disabled={!filename} onClick={() => filename && void post(p, [], filename)}>
                {p}
              </button>
            ))}
          </div>
        )}
        {messages.length === 0 && !streaming && !isDemo() && (
          <div className="muted pad">
            Describe the board you want, or ask about this project. The assistant can read your
            design documents and pipeline artifacts, and propose edits you review before anything
            is written.
          </div>
        )}

        {newestFirst ? (
          <>
            {liveTail}
            {transcript}
          </>
        ) : (
          <>
            {transcript}
            {liveTail}
          </>
        )}
      </div>

      {/* Only while they are reading elsewhere. An approval is named, because a
          turn parked on one is stopped until it is answered — leaving that
          off-screen and unannounced is how a session ends up looking hung. */}
      {missed && (
        <button
          className={[
            "chat-jump",
            newestFirst ? "top" : "",
            approvals.length ? "waiting" : "",
          ]
            .filter(Boolean)
            .join(" ")}
          onClick={toAnchor}
          title={approvals.length ? "Scroll to the approval waiting for you" : "Scroll to the newest message"}
        >
          {approvals.length
            ? `Waiting for your approval ${newestFirst ? "↑" : "↓"}`
            : `New ${newestFirst ? "above ↑" : "below ↓"}`}
        </button>
      )}

      <div
        className={dragging ? "chat-composer dropping" : "chat-composer"}
        // Drop is handled on the whole composer, not just the textarea: aiming
        // at a one-line input to drop a datasheet is a needless test of motor
        // control, and the obvious target is the box as a whole.
        onDragOver={(e) => {
          if (!dragHasFiles(e.dataTransfer)) return;
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(e) => {
          // Fires for every child crossed on the way in; only the one that
          // actually leaves the composer counts.
          if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
          setDragging(false);
        }}
        onDrop={(e) => {
          const files = filesFromTransfer(e.dataTransfer);
          setDragging(false);
          if (!files.length) return;
          e.preventDefault();
          void attach(files);
        }}
      >
        {/* A seam across the top of the composer, not the browser's corner grip.
            The UA grip is drawn in a grey that is very nearly invisible on a
            dark box and cannot be reached by keyboard at all, so the box read
            as fixed at three lines. This one is a separator: drag it, or focus
            it and use the arrows. */}
        <div
          className="composer-grip"
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize the message box"
          aria-valuenow={box.height}
          aria-valuemin={box.min}
          aria-valuemax={box.max}
          tabIndex={0}
          title="Drag or use ↑ ↓ to resize · double-click to reset"
          onMouseDown={box.onMouseDown}
          onKeyDown={box.onKeyDown}
          onDoubleClick={box.reset}
        />
        {(attached.length > 0 || uploading > 0) && (
          <div className="chat-attachments">
            {attached.map((a) => (
              <span className="attach-chip" key={a.id} title={`${a.name} · ${humanSize(a.bytes)}`}>
                {a.kind === "image" ? (
                  // The thumbnail is the label: one screenshot looks much like
                  // another by filename, and this is the only way to see which
                  // one is about to be sent.
                  <img
                    src={`/api/projects/${projectId}/attachments/${a.id}`}
                    alt={a.name}
                  />
                ) : (
                  <span className="attach-doc">PDF</span>
                )}
                <span className="attach-name">{a.name}</span>
                <button
                  className="link"
                  title="Remove"
                  onClick={() => setAttached((cur) => cur.filter((x) => x.id !== a.id))}
                >
                  ×
                </button>
              </span>
            ))}
            {uploading > 0 && <span className="muted small">uploading {uploading}…</span>}
          </div>
        )}
        {slash.open && (
          <SlashPopover query={slash.query ?? ""} active={slash.active} onPick={applyCommand} />
        )}
        {openKey && waiting.items.length > 0 && (
          <div className={`queued-note${waiting.held ? " held" : ""}`} role="status">
            <div className="queued-head">
              {waiting.held ? (
                <strong>{waiting.held}</strong>
              ) : (
                <span>
                  Queued — sends when this answer finishes
                  {waiting.items.length > 1 ? ` (${waiting.items.length}, one per answer)` : ""}
                </span>
              )}
              {waiting.held && (
                <>
                  <span className="spacer" />
                  <button onClick={sendQueuedNow} disabled={streaming} title="Send the held messages now, one per answer">
                    Send now
                  </button>
                  <button className="link" onClick={() => queue.clear(openKey)} title="Drop every held message">
                    Discard
                  </button>
                </>
              )}
            </div>
            <ol className="queued-list">
              {waiting.items.map((item) => (
                <li key={item.id}>
                  <span className="queued-text">
                    {item.text.slice(0, 90)}
                    {item.text.length > 90 ? "…" : ""}
                  </span>
                  {item.attached.length > 0 && (
                    <span className="muted small">
                      {" "}
                      (with {item.attached.length} attachment{item.attached.length > 1 ? "s" : ""})
                    </span>
                  )}
                  <button
                    className="link"
                    aria-label="Edit queued message"
                    onClick={() => {
                      // Back into the box, not deleted. It is still what they wrote.
                      const back = queue.remove(openKey, item.id);
                      if (!back) return;
                      setInput((cur) => (cur.trim() ? `${cur}\n${back.text}` : back.text));
                      setAttached((cur) => [...cur, ...back.attached.filter((a) => !cur.some((c) => c.id === a.id))]);
                    }}
                  >
                    edit
                  </button>
                  <button
                    className="link"
                    aria-label="Drop queued message"
                    onClick={() => queue.remove(openKey, item.id)}
                  >
                    drop
                  </button>
                </li>
              ))}
            </ol>
          </div>
        )}
        <textarea
          ref={textarea}
          aria-label="Message"
          title="Enter sends; Shift+Enter for a new line; / at the start for commands"
          style={{ height: box.height }}
          value={input}
          placeholder={
            streaming
              ? "Type now — this will send when the current answer finishes…"
              : attached.length
                ? "Ask about what you attached…"
                : "Describe the board, or ask about this design…"
          }
          disabled={!filename}
          onChange={(e) => setInput(e.target.value)}
          // Screenshot straight into the conversation. This is the common case
          // for a board — a scope trace, a datasheet page, a photo of the
          // bench — and saving it to disk first just to pick it again is the
          // step worth deleting.
          onPaste={(e) => {
            const files = filesFromTransfer(e.clipboardData);
            if (!files.length) return;
            e.preventDefault();
            void attach(files);
          }}
          onKeyDown={(e) => {
            // While the command list is up it owns Enter, Tab and the arrows —
            // otherwise Enter would send "/rea" as a message and Tab would
            // leave the composer entirely.
            if (slash.open) {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                slash.setActive((a) => (a + 1) % slash.list.length);
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                slash.setActive((a) => (a - 1 + slash.list.length) % slash.list.length);
                return;
              }
              if (e.key === "Enter" || e.key === "Tab") {
                e.preventDefault();
                applyCommand(slash.list[slash.active % slash.list.length]);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                // Nothing to close — dismissing means the text is no longer a
                // bare command, so clearing it is the honest way out.
                setInput("");
                return;
              }
            }
            // Enter sends; Shift+Enter is a newline — the convention every chat
            // UI uses, and design questions are usually one line.
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <input
          ref={fileInput}
          type="file"
          multiple
          accept={ACCEPTED}
          style={{ display: "none" }}
          onChange={(e) => {
            void attach(Array.from(e.target.files ?? []));
            // Reset, or picking the same file twice in a row fires nothing.
            e.target.value = "";
          }}
        />
        {!isDemo() && <button
          className="link attach-btn"
          title="Attach an image or PDF — you can also paste or drop one"
          disabled={!filename}
          onClick={() => fileInput.current?.click()}
        >
          +
        </button>}
        {streaming ? (
          // Two things are worth doing mid-turn, so both are offered. Queue is
          // the ordinary one — you thought of something while it was working —
          // and only appears when there is something to queue.
          <>
            {(input.trim() || attached.length > 0) && (
              <button onClick={() => void send()} title="Send when this answer finishes">
                Queue
              </button>
            )}
            <button
              className="stop"
              onClick={() => void stop()}
              disabled={!turnId}
              title="Stop this answer. Queued messages are held, not sent."
            >
              Stop
            </button>
          </>
        ) : (
          <button
            onClick={() => void send()}
            disabled={(!input.trim() && attached.length === 0) || !filename}
            title="Send this message (Enter)"
          >
            Send
          </button>
        )}
      </div>
    </div>
  );
}

/** How much of a long message to show before folding it. */
const COLLAPSE_CHARS = 900;

function Message({
  message,
  projectId,
  repeatOf,
  onRemove,
}: {
  message: ChatMessage;
  projectId: string;
  /** Index of the earlier message this one repeats, when it does. */
  repeatOf?: number;
  /** Set when this question produced no answer at all and can be taken out. */
  onRemove?: () => void;
}) {
  if (message.role === "tool_results") {
    // The call itself is already shown; the raw result body is noise in the
    // transcript, and the assistant's next message says what it found.
    return null;
  }
  if (message.role === "summary") {
    // Shown, not hidden. Compaction changes what the assistant is working from,
    // and a conversation that quietly rewrote itself under someone is worse
    // than one that admits it. Collapsed by default because it is long and is
    // usually not what you came back to read.
    const covers = (message.metadata as any)?.covers ?? 0;
    return (
      <details className="msg summary">
        <summary>
          Earlier messages summarised to fit the model's context
          {covers ? ` — ${covers} entries replaced` : ""}. The files and git history are
          untouched.
        </summary>
        <Markdown text={message.content} />
      </details>
    );
  }
  if (message.role === "error") {
    // A stop is recorded on the same line as a failure — both are "this turn
    // produced no answer" — but only one of them is something going wrong.
    if ((message.metadata as any)?.cancelled) {
      return <div className="muted small pad">■ stopped</div>;
    }
    return <div className="gate-error">{message.content}</div>;
  }
  if (message.role === "user") {
    const files = (message.metadata?.blocks ?? []).filter(
      (b: any) => b.type === "image" || b.type === "document",
    ) as any[];
    return (
      <div
        className={[
          "msg user",
          repeatOf === undefined ? "" : "repeat",
          onRemove ? "unanswered" : "",
        ]
          .filter(Boolean)
          .join(" ")}
      >
        {/* A question nothing answered. It is not sent with later turns — no
            model ever read it — but it stays on screen until someone says
            otherwise, because deleting a person's words on their behalf is not
            ours to do. */}
        {onRemove && (
          <div className="unanswered-tag">
            <span>Never answered — not sent with later messages</span>
            <span className="spacer" />
            <button className="link" onClick={onRemove} title="Remove this message and its error">
              Remove
            </button>
          </div>
        )}
        {repeatOf !== undefined && (
          <div className="repeat-tag" title="Identical to an earlier message in this conversation">
            ↑ same question asked earlier — the assistant sees it more than once
          </div>
        )}
        {files.length > 0 && (
          <div className="msg-attachments">
            {files.map((f, i) => {
              const href = `/api/projects/${projectId}/attachments/${f.attachment}`;
              return f.type === "image" ? (
                // Opens full size in a tab. A thumbnail is enough to remember
                // which image this was; reading a datasheet page needs the
                // real thing.
                <a key={i} href={href} target="_blank" rel="noreferrer">
                  <img src={href} alt={f.name || "attachment"} />
                </a>
              ) : (
                <a key={i} className="attach-doc-link" href={href} target="_blank" rel="noreferrer">
                  {f.name || "document.pdf"}
                </a>
              );
            })}
          </div>
        )}
        <Foldable text={message.content} />
      </div>
    );
  }
  const calls = (message.metadata?.blocks ?? []).filter((b) => b.type === "tool_use");
  return (
    <>
      {calls.map((c, i) => (
        <ToolLine key={i} tool={{ id: `${i}`, name: c.name ?? "", input: (c.input as any) ?? {}, done: true }} />
      ))}
      {message.content.trim() && (
        <div className="msg assistant">
          <Markdown text={message.content} />
        </div>
      )}
    </>
  );
}

/**
 * A long pasted message, folded.
 *
 * A 16,000-character paste rendered whole is a wall you scroll past rather than
 * read, which is how four copies of one can sit in a transcript unnoticed.
 * Folding turns each message back into something with a visible beginning and
 * end, so the shape of the conversation is legible again.
 */
function Foldable({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (text.length <= COLLAPSE_CHARS) return <>{text}</>;
  return (
    <>
      {open ? text : text.slice(0, COLLAPSE_CHARS).trimEnd() + "…"}
      <button className="link fold" onClick={() => setOpen((v) => !v)} title={open ? "Fold this message" : "Show the whole message"}>
        {open ? "Show less" : `Show all ${text.length.toLocaleString()} characters`}
      </button>
    </>
  );
}

function ApprovalCard({
  approval,
  onDecide,
}: {
  approval: Approval;
  onDecide: (approved: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const decide = (ok: boolean) => {
    setBusy(true);
    onDecide(ok);
  };
  return (
    <div className="approval">
      <div className="approval-head">
        <span className="status-tag renamed">{approval.kind}</span>
        <span className="mono">{approval.tool}</span>
        <span className="spacer" />
        <button
          className="link"
          disabled={busy}
          onClick={() => decide(true)}
          title="Let the assistant run this tool call. Some tools then stay allowed for the rest of this conversation; others ask every time."
        >
          Allow
        </button>
        <button
          className="link"
          disabled={busy}
          onClick={() => decide(false)}
          title="Refuse this tool call. The assistant is told, and carries on without it."
        >
          Deny
        </button>
      </div>
      <div className="muted small mono">{approval.summary}</div>
    </div>
  );
}

function ToolLine({ tool }: { tool: LiveTool }) {
  const arg =
    (tool.input?.path as string) ??
    (tool.input?.name as string) ??
    "";
  return (
    <div className={`tool-line ${tool.error ? "err" : ""}`}>
      <span className="tool-dot">{tool.done ? (tool.error ? "✕" : "✓") : "◌"}</span>
      <span className="mono">{tool.name}</span>
      {arg && <span className="muted mono">{arg}</span>}
    </div>
  );
}
