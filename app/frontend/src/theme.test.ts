import { beforeEach, describe, expect, it } from "vitest";
import {
  DEFAULT_THEME,
  THEMES,
  THEME_STORAGE_KEY,
  applyTheme,
  getStoredTheme,
  initTheme,
} from "./theme";

function relativeLuminance(hex: string): number {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16) / 255;
  const g = parseInt(clean.slice(2, 4), 16) / 255;
  const b = parseInt(clean.slice(4, 6), 16) / 255;
  const linear = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
}

function contrastRatio(a: string, b: string): number {
  const l1 = relativeLuminance(a);
  const l2 = relativeLuminance(b);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

describe("theme persistence and DOM state", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.removeAttribute("data-color-scheme");
  });

  it("defaults to Solder Mask Dark when nothing is stored", () => {
    expect(getStoredTheme()).toBe(DEFAULT_THEME);
    expect(initTheme()).toBe("solder-dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("solder-dark");
    expect(document.documentElement.getAttribute("data-color-scheme")).toBe("dark");
  });

  it("persists a chosen light theme and updates root attributes", () => {
    applyTheme("drafting-light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("drafting-light");
    expect(getStoredTheme()).toBe("drafting-light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("drafting-light");
    expect(document.documentElement.getAttribute("data-color-scheme")).toBe("light");
  });

  it("ignores unrecognized values stored in localStorage", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "neon-unknown");
    expect(getStoredTheme()).toBe(DEFAULT_THEME);
  });
});

describe("WCAG 2.2 contrast compliance across all themes", () => {
  for (const theme of THEMES) {
    describe(`${theme.name} (${theme.id})`, () => {
      const t = theme.tokens;

      it("holds primary ink to WCAG AAA (>= 7:1) on bg, surface, surface2, and rail", () => {
        expect(contrastRatio(t.ink, t.bg)).toBeGreaterThanOrEqual(7);
        expect(contrastRatio(t.ink, t.surface)).toBeGreaterThanOrEqual(7);
        expect(contrastRatio(t.ink, t.surface2)).toBeGreaterThanOrEqual(7);
        expect(contrastRatio(t.ink, t.rail)).toBeGreaterThanOrEqual(7);
      });

      it("holds muted helper text to WCAG AA (>= 4.5:1) on bg and surface", () => {
        expect(contrastRatio(t.muted, t.bg)).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(t.muted, t.surface)).toBeGreaterThanOrEqual(4.5);
      });

      it("holds accent button text and status badges to WCAG AA (>= 4.5:1)", () => {
        expect(contrastRatio(t.accentInk, t.accent)).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(t.good, t.goodSoft)).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(t.warn, t.warnSoft)).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(t.danger, t.dangerSoft)).toBeGreaterThanOrEqual(4.5);
      });

      it("holds focus outlines and UI borders to WCAG 2.2 non-text contrast (>= 3:1)", () => {
        expect(contrastRatio(t.focus, t.bg)).toBeGreaterThanOrEqual(3);
        expect(contrastRatio(t.focus, t.surface)).toBeGreaterThanOrEqual(3);
        expect(contrastRatio(t.line, t.surface)).toBeGreaterThanOrEqual(3);
      });
    });
  }
});
