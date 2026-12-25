import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";
import diagramTheme from "./generated/diagramTheme.json";
import { THEMES } from "./theme";

// The stylesheet is the source of truth for colour, so the checks read it.
// Before this file, the contrast tests measured a copy of seventeen values kept
// in theme.ts, and about half the rules in the stylesheet used colours written
// in place that no theme reached: a light theme showed dark panels wherever
// one of those rules applied.

const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");

type Rule = { selectors: string[]; decls: [string, string][] };
const rules: Rule[] = [...plain.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({
  selectors: m[1].split(",").map((s) => s.replace(/\s+/g, " ").trim()),
  decls: m[2]
    .split(";")
    .map((d) => d.trim())
    .filter(Boolean)
    .map((d) => {
      const i = d.indexOf(":");
      return [d.slice(0, i).trim(), d.slice(i + 1).trim()] as [string, string];
    }),
}));

/** A block that only defines tokens: where colour values are allowed. */
const isTokenBlock = (r: Rule) =>
  r.decls.every(([k]) => k.startsWith("--")) &&
  r.selectors.every((s) => s === ":root" || /^\[data-theme="[a-z-]+"\]$/.test(s));

/** Every token as one theme sees it, aliases followed to a value. */
function tokensFor(theme: string): Record<string, string> {
  const raw: Record<string, string> = {};
  for (const r of rules.filter(isTokenBlock)) {
    const applies = r.selectors.some((s) => s === ":root" || s === `[data-theme="${theme}"]`);
    if (applies) for (const [k, v] of r.decls) raw[k] = v;
  }
  const resolve = (v: string, depth = 0): string => {
    const m = /^var\((--[a-z0-9-]+)\)$/.exec(v);
    if (!m) return v;
    if (depth > 8 || !(m[1] in raw)) throw new Error(`${theme}: ${m[1]} is not defined`);
    return resolve(raw[m[1]], depth + 1);
  };
  return Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, resolve(v)]));
}

function luminance(hex: string): number {
  const c = hex.replace("#", "");
  const ch = (i: number) => {
    const v = parseInt(c.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * ch(0) + 0.7152 * ch(2) + 0.0722 * ch(4);
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const IDS = THEMES.map((t) => t.id);

describe("colour in the stylesheet", () => {
  it("is written only as theme tokens outside the token blocks", () => {
    const stray: string[] = [];
    for (const r of rules) {
      if (isTokenBlock(r)) continue;
      for (const [k, v] of r.decls) {
        // A black shadow or shade darkens whatever is under it in any theme.
        const rest = v.replace(/rgba\(0,\s*0,\s*0,\s*[\d.]+\)/g, "");
        if (/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/.test(rest)) stray.push(`${r.selectors.join(", ")} { ${k}: ${v} }`);
      }
    }
    expect(stray).toEqual([]);
  });

  it("uses no token that some theme leaves undefined", () => {
    const used = new Set([...plain.matchAll(/var\((--[a-z0-9-]+)[,)]/g)].map((m) => m[1]));
    for (const id of IDS) {
      const have = tokensFor(id);
      expect([...used].filter((name) => !(name in have)), id).toEqual([]);
    }
  });

  it("gives every theme in the switcher its own palette", () => {
    for (const id of IDS) {
      const named = id === "solder-dark" || rules.some((r) => isTokenBlock(r) && r.selectors.includes(`[data-theme="${id}"]`) && r.decls.some(([k]) => k === "--bg"));
      expect(named, id).toBe(true);
    }
  });

  it("matches the values theme.ts shows in the switcher and tests", () => {
    const names: Record<string, string> = {
      bg: "--bg", surface: "--surface", surface2: "--surface-2", rail: "--rail", ink: "--ink",
      muted: "--muted", line: "--line", accent: "--accent", accentInk: "--accent-ink",
      accentSoft: "--accent-soft", good: "--good", goodSoft: "--good-soft", warn: "--warn",
      warnSoft: "--warn-soft", danger: "--danger", dangerSoft: "--danger-soft", focus: "--focus",
    };
    for (const theme of THEMES) {
      const have = tokensFor(theme.id);
      for (const [key, name] of Object.entries(names)) {
        expect(have[name]?.toUpperCase(), `${theme.id} ${name}`).toBe(
          theme.tokens[key as keyof typeof theme.tokens].toUpperCase(),
        );
      }
    }
  });
});

describe("hovering a button", () => {
  // A selector's weight as (ids, classes and the like, elements), with
  // :where() counting for nothing, which is all the rules here need.
  const weight = (selector: string): number => {
    const s = selector.replace(/:where\((?:[^()]|\([^()]*\))*\)/g, "");
    const classes = (s.match(/\.[\w-]+|\[[^\]]+\]|:(?!:)[\w-]+(\([^)]*\))?/g) ?? []).length;
    const elements = (s.replace(/\.[\w-]+|\[[^\]]+\]|:[\w-]+(\([^)]*\))?/g, " ").match(/[a-z][\w-]*/gi) ?? []).length;
    return classes * 100 + elements;
  };
  it("never puts the hover colour under a label drawn for an accent fill", () => {
    // Every rule that fills with a token and sets a label made for that fill.
    const fills = rules.filter((r) =>
      r.decls.some(([k, v]) => k === "color" && /--(accent-ink|blpl-attention-ink)\)/.test(v)) &&
      r.decls.some(([k]) => k === "background"));
    expect(fills.length).toBeGreaterThan(3);
    const general = rules.filter((r) =>
      r.decls.some(([k, v]) => k === "background" && v === "var(--hover)") &&
      r.selectors.some((s) => /(^|\s)button(:where\(|:hover)/.test(s) && !/\./.test(s.replace(/:where\(:root[^)]*\)\)/, ""))));
    expect(general.length).toBe(1);
    const hover = Math.max(...general[0].selectors.filter((s) => /button/.test(s)).map(weight));
    for (const fill of fills) {
      for (const sel of fill.selectors) expect(weight(sel), sel).toBeGreaterThanOrEqual(hover);
    }
  });
});

describe("a diagram's frame", () => {
  it("stays dark enough for the diagram's light text in every theme", () => {
    // The drawing has light text and no background of its own. On a theme's
    // surface it would be light text on a light page.
    for (const id of IDS) {
      const canvas = tokensFor(id)["--diagram-canvas"];
      expect(contrast(diagramTheme.ink.light, canvas), id).toBeGreaterThanOrEqual(7);
    }
    expect(plain).toMatch(/\.diagram-frame \{[^}]*background: var\(--diagram-canvas\)/);
  });
});

describe("contrast of what the older rules draw, in every theme", () => {
  // [text token, background token, least ratio]. The backgrounds are the ones
  // each text colour is actually set against in the rules.
  const PAIRS: [string, string, number][] = [
    ["--ink-soft", "--bg", 4.5], ["--ink-soft", "--surface-2", 4.5], ["--ink-soft", "--hover", 4.5],
    ["--ink-strong", "--hover", 4.5],
    ["--ink", "--hover", 4.5], ["--ink", "--surface-3", 4.5], ["--ink", "--canvas", 4.5], ["--ink", "--chat", 4.5],
    ["--ink", "--code-bg", 4.5], ["--ink", "--accent-soft", 4.5],
    ["--muted", "--surface-2", 4.5], ["--muted", "--rail", 4.5], ["--muted", "--canvas", 4.5],
    ["--faint", "--bg", 4.5], ["--faint", "--surface", 4.5],
    ["--link", "--bg", 4.5], ["--link", "--surface", 4.5], ["--link", "--surface-2", 4.5],
    ["--good", "--bg", 4.5], ["--good", "--surface", 4.5], ["--good", "--good-soft", 4.5],
    ["--warn", "--bg", 4.5], ["--warn", "--surface", 4.5], ["--warn", "--warn-soft", 4.5],
    ["--warn-pale", "--warn-soft", 4.5], ["--warn-pale", "--blpl-attention-bg", 4.5],
    ["--danger", "--bg", 4.5], ["--danger", "--surface", 4.5], ["--danger", "--danger-soft", 4.5],
    ["--danger-pale", "--danger-soft", 4.5],
    ["--good-pale", "--good-soft", 4.5],
    ["--warn-quiet", "--bg", 4.5], ["--warn-quiet", "--surface", 4.5], ["--warn-quiet", "--rail", 4.5],
    ["--info", "--info-soft", 4.5],
    ["--violet", "--violet-soft", 4.5],
    ["--accent-ink", "--accent", 4.5], ["--accent-ink", "--accent-dim", 4.5],
    ["--on-mark", "--mark", 4.5],
    ["--blpl-attention-ink", "--blpl-attention", 4.5],
    ...["brightwhite", "brightblack", "red", "green", "brightgreen", "yellow", "brightyellow", "blue",
      "brightblue", "magenta", "brightmagenta", "cyan", "brightcyan"].flatMap(
      (n) => [[`--ansi-${n}`, "--bg", 4.5], [`--ansi-${n}`, "--canvas", 4.5]] as [string, string, number][],
    ),
    // Not text: an edge or a focus ring has to be findable, 3:1.
    ["--line", "--bg", 3], ["--line", "--surface-2", 3],
    ["--focus", "--surface-2", 3], ["--focus", "--canvas", 3],
    ["--accent", "--bg", 3], ["--accent", "--surface", 3],
    ["--accent-bright", "--bg", 3], ["--line", "--rail", 3],
  ];
  for (const id of IDS) {
    it(`${id}`, () => {
      const have = tokensFor(id);
      const failures = PAIRS.filter(([fg, bg, least]) => contrast(have[fg], have[bg]) < least).map(
        ([fg, bg, least]) => `${fg} ${have[fg]} on ${bg} ${have[bg]}: ${contrast(have[fg], have[bg]).toFixed(2)} < ${least}`,
      );
      expect(failures).toEqual([]);
    });
  }
});

describe("the settings dialog", () => {
  // Six tabs, a title and Close do not fit the 640px of an ordinary modal, and
  // a modal clips its overflow: on a wide window the last tabs were unreachable.
  it("is wide enough for its tab row, and gives the tabs their own row before it stops being", () => {
    const width = /\.modal\.settings\s*\{[^}]*width:\s*(\d+)px/.exec(plain);
    expect(width).not.toBeNull();
    expect(Number(width![1])).toBeGreaterThanOrEqual(960);
    const own = /@media \(max-width:\s*(\d+)px\)\s*\{[^@]*\.settings-tabs\s*\{[^}]*flex:\s*1 0 100%/.exec(plain);
    expect(own).not.toBeNull();
    // 92vw of the breakpoint must still hold the one-row header (about 900px).
    expect(Number(own![1]) * 0.92).toBeGreaterThanOrEqual(900);
  });
});
