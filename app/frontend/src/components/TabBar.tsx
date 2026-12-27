import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

// The viewer's tabs, with the ones that do not fit folded into a menu.
//
// A plain flex row squeezed them until the last few were simply gone — no
// scroll, no wrap, no sign anything was missing. Width is measured on the row
// itself rather than the window: the sidebar is resizable, so this pane gets
// narrow while the viewport does not move at all.
//
// Tabs may belong to groups: the stages of the work the header names. The
// order never changes with the stage, so a group is shown by what is drawn
// around it instead: a seam where the group changes, and the tabs of the
// stage that is on at full strength over one mark, the rest muted. A tab of
// two groups (the outputs, which are the run's and the review's both) stands
// between them with a seam on each side.

export type TabItem<T extends string> = {
  id: T;
  label: string;
  hint?: string;
  /** The stages this tab belongs to. None: the bar draws no groups at all. */
  groups?: readonly string[];
};

const sameGroups = (a?: readonly string[], b?: readonly string[]) =>
  (a ?? []).length === (b ?? []).length && (a ?? []).every((g) => (b ?? []).includes(g));

export function TabBar<T extends string>({
  items,
  active,
  onSelect,
  stage,
}: {
  items: TabItem<T>[];
  active: T;
  onSelect: (id: T) => void;
  /** The stage that is on, or null when the view showing is no stage's. Left
   *  out, no tab is marked either way. */
  stage?: string | null;
}) {
  const rowRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(items.length);
  const [open, setOpen] = useState(false);
  // Read through a ref by measure(), which must keep its identity from one
  // render to the next: the resize observer below is rebuilt whenever it
  // changes, and the caller hands over a new array each time.
  const itemsRef = useRef(items);
  itemsRef.current = items;

  // Every tab is rendered once in a hidden row so its natural width is known
  // even while it is folded away. Measuring only what is on screen cannot say
  // whether a hidden tab would now fit, so the bar could never expand again.
  const measure = useCallback(() => {
    const row = rowRef.current;
    const probe = measureRef.current;
    const items = itemsRef.current;
    if (!row || !probe) return;
    const kids = Array.from(probe.children) as HTMLElement[];
    if (kids.length !== items.length + 2) return;
    const gap = parseFloat(getComputedStyle(probe).columnGap || "0") || 0;
    const moreWidth = kids[items.length].offsetWidth;
    // A seam is an element of the row like a tab, so it costs its own width
    // and one more gap. Left out, a grouped bar that just fits by its tabs
    // overflowed by its seams, and the last tab was pushed out of the pane.
    const seam = kids[items.length + 1].offsetWidth + gap;
    const widths = kids
      .slice(0, items.length)
      .map((k, i) => k.offsetWidth + (i > 0 && !sameGroups(items[i - 1].groups, items[i].groups) ? seam : 0));
    const avail = row.clientWidth;

    const total = widths.reduce((a, b) => a + b, 0) + gap * (items.length - 1);
    if (total <= avail) {
      setVisible(items.length);
      return;
    }
    const budget = avail - moreWidth - gap;
    let used = 0;
    let count = 0;
    for (const w of widths) {
      const step = w + (count > 0 ? gap : 0);
      if (used + step > budget) break;
      used += step;
      count += 1;
    }
    setVisible(Math.max(1, count));
  }, []);

  useLayoutEffect(measure, [measure, items]);

  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(row);
    return () => ro.disconnect();
  }, [measure]);

  // Closing on an outside click and on Escape, because a menu that can only be
  // dismissed by the button that opened it is a menu people get stuck in.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rowRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const shown = items.slice(0, visible);
  const hidden = items.slice(visible);
  // Where you are has to stay legible. If the current tab has been folded
  // away, the menu button wears its name instead of the word "More".
  const activeHidden = hidden.find((i) => i.id === active);
  // "in-stage" and "off-stage" only where there are groups and a stage was
  // given: a bar without them is drawn as it always was.
  const mark = (i: TabItem<T>) =>
    stage === undefined || !i.groups ? "" : stage !== null && i.groups.includes(stage) ? " in-stage" : " off-stage";

  return (
    <div className="tabs">
      <div className="tabs-row" ref={rowRef}>
        {shown.flatMap((i, n) => {
          const tab = (
            <button
              key={i.id}
              className={`${active === i.id ? "on" : ""}${mark(i)}`.trim()}
              onClick={() => onSelect(i.id)}
              title={i.hint}
            >
              {i.label}
            </button>
          );
          if (n === 0 || sameGroups(shown[n - 1].groups, i.groups)) return [tab];
          // Between two tabs of the stage the seam is the stage's too, so the
          // mark under the group runs through it.
          const within = mark(shown[n - 1]) === " in-stage" && mark(i) === " in-stage";
          return [
            <span
              key={`seam-${i.id}`}
              className={`tab-sep${within ? " in-stage" : ""}`}
              role="separator"
              aria-orientation="vertical"
            />,
            tab,
          ];
        })}
        {hidden.length > 0 && (
          <div className="tabs-more">
            <button
              className={activeHidden ? "on" : ""}
              aria-haspopup="menu"
              aria-expanded={open}
              onClick={() => setOpen((v) => !v)}
              title={hidden.map((i) => i.label).join(", ")}
            >
              {activeHidden ? activeHidden.label : "More"} ▾
            </button>
            {open && (
              <div className="tabs-menu" role="menu">
                {hidden.map((i) => (
                  <button
                    key={i.id}
                    role="menuitem"
                    className={`${active === i.id ? "on" : ""}${mark(i)}`.trim()}
                    title={i.hint}
                    onClick={() => {
                      onSelect(i.id);
                      setOpen(false);
                    }}
                  >
                    {i.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="tabs-measure" ref={measureRef} aria-hidden="true">
        {items.map((i) => (
          <button key={i.id} tabIndex={-1}>
            {i.label}
          </button>
        ))}
        <button tabIndex={-1}>More ▾</button>
        <span className="tab-sep" />
      </div>
    </div>
  );
}
