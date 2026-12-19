import { useEffect, useState } from "react";

export type ThemeId = "solder-dark" | "drafting-light" | "graphite-dark" | "warm-light" | "classic";

export type ThemeMeta = {
  id: ThemeId;
  name: string;
  scheme: "dark" | "light";
  description: string;
  /** Verified core token hex values used for swatch preview and automated WCAG 2.2 contrast checks. */
  tokens: {
    bg: string;
    surface: string;
    surface2: string;
    rail: string;
    ink: string;
    muted: string;
    line: string;
    accent: string;
    accentInk: string;
    accentSoft: string;
    good: string;
    goodSoft: string;
    warn: string;
    warnSoft: string;
    danger: string;
    dangerSoft: string;
    focus: string;
  };
};

export const THEME_STORAGE_KEY = "blpl.theme";
export const DEFAULT_THEME: ThemeId = "solder-dark";

export const THEMES: ThemeMeta[] = [
  {
    id: "solder-dark",
    name: "Solder Mask Dark",
    scheme: "dark",
    description: "Deep spruce-charcoal surfaces with emerald-copper accents",
    tokens: {
      bg: "#0E1412",
      surface: "#151E1B",
      surface2: "#1D2824",
      rail: "#101916",
      ink: "#ECF4F0",
      muted: "#B5C8BE",
      line: "#64766D",
      accent: "#6EE7B7",
      accentInk: "#10231B",
      accentSoft: "#203A30",
      good: "#8BE0B0",
      goodSoft: "#203A30",
      warn: "#F5B971",
      warnSoft: "#42331F",
      danger: "#FF9B8F",
      dangerSoft: "#421D1B",
      focus: "#8DEBC3",
    },
  },
  {
    id: "drafting-light",
    name: "Drafting Daylight",
    scheme: "light",
    description: "Crisp technical drafting paper with deep pine accents",
    tokens: {
      bg: "#F5F7FA",
      surface: "#FFFFFF",
      surface2: "#EFF3F8",
      rail: "#E9EEF5",
      ink: "#111827",
      muted: "#4A596B",
      line: "#64748B",
      accent: "#0B6B4B",
      accentInk: "#FFFFFF",
      accentSoft: "#E5F3ED",
      good: "#1E5635",
      goodSoft: "#E2F0E6",
      warn: "#804408",
      warnSoft: "#FFF2D9",
      danger: "#9B2424",
      dangerSoft: "#FBEAEA",
      focus: "#075E42",
    },
  },
  {
    id: "graphite-dark",
    name: "Graphite Dark",
    scheme: "dark",
    description: "Cool slate-graphite workbench with cobalt accents",
    tokens: {
      bg: "#0D1117",
      surface: "#151B23",
      surface2: "#1C232E",
      rail: "#10151C",
      ink: "#EDF2F7",
      muted: "#B2C0CF",
      line: "#64748B",
      accent: "#79B8FF",
      accentInk: "#0A192F",
      accentSoft: "#1B2E46",
      good: "#7EE2A8",
      goodSoft: "#153222",
      warn: "#F3C16E",
      warnSoft: "#3B2D14",
      danger: "#FF9B9B",
      dangerSoft: "#3D1B1E",
      focus: "#93C5FD",
    },
  },
  {
    id: "warm-light",
    name: "Warm Lab Light",
    scheme: "light",
    description: "Glare-free warm alabaster surfaces with burnished copper accents",
    tokens: {
      bg: "#F6F3EC",
      surface: "#FFFDF9",
      surface2: "#ECE7DC",
      rail: "#EFEAE0",
      ink: "#1F1B16",
      muted: "#574E42",
      line: "#73695B",
      accent: "#7D4106",
      accentInk: "#FFFFFF",
      accentSoft: "#F7E9D7",
      good: "#1F5836",
      goodSoft: "#E3F1E7",
      warn: "#7C4309",
      warnSoft: "#FBEED7",
      danger: "#9A2323",
      dangerSoft: "#FBE8E8",
      focus: "#7D4106",
    },
  },
  {
    // The look the app had before themes. Its values are the ones the older
    // stylesheet used; see the Classic block in styles.css.
    id: "classic",
    name: "Classic",
    scheme: "dark",
    description: "The original charcoal workspace with blue accents",
    tokens: {
      bg: "#0F1115",
      surface: "#15181D",
      surface2: "#191C22",
      rail: "#14161A",
      ink: "#E6E6E6",
      muted: "#9AA4B0",
      line: "#6B6F75",
      accent: "#3D6FB4",
      accentInk: "#FFFFFF",
      accentSoft: "#1B2A3D",
      good: "#6EE7A0",
      goodSoft: "#16351F",
      warn: "#F0C674",
      warnSoft: "#3A2F14",
      danger: "#FF8E8E",
      dangerSoft: "#3A1A1D",
      focus: "#80A8FF",
    },
  },
];

const VALID_IDS = new Set<string>(THEMES.map((t) => t.id));
const listeners = new Set<(id: ThemeId) => void>();

export function isThemeId(value: string | null | undefined): value is ThemeId {
  return typeof value === "string" && VALID_IDS.has(value);
}

export function getThemeMeta(id: ThemeId): ThemeMeta {
  return THEMES.find((t) => t.id === id) ?? THEMES[0];
}

export function getStoredTheme(): ThemeId {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (isThemeId(saved)) return saved;
  } catch {
    // Private browsing or blocked storage falls back to default.
  }
  return DEFAULT_THEME;
}

export function applyTheme(id: ThemeId): void {
  const meta = getThemeMeta(id);
  if (typeof document !== "undefined") {
    document.documentElement.setAttribute("data-theme", meta.id);
    document.documentElement.setAttribute("data-color-scheme", meta.scheme);
    document.documentElement.style.colorScheme = meta.scheme;
  }
  try {
    localStorage.setItem(THEME_STORAGE_KEY, meta.id);
  } catch {
    // Ignore storage errors.
  }
  listeners.forEach((fn) => fn(meta.id));
}

export function initTheme(): ThemeId {
  const id = getStoredTheme();
  const meta = getThemeMeta(id);
  if (typeof document !== "undefined") {
    document.documentElement.setAttribute("data-theme", meta.id);
    document.documentElement.setAttribute("data-color-scheme", meta.scheme);
    document.documentElement.style.colorScheme = meta.scheme;
  }
  return id;
}

export function useTheme(): [ThemeId, (next: ThemeId) => void] {
  const [theme, setThemeState] = useState<ThemeId>(() => getStoredTheme());

  useEffect(() => {
    const onUpdate = (next: ThemeId) => setThemeState(next);
    listeners.add(onUpdate);
    return () => {
      listeners.delete(onUpdate);
    };
  }, []);

  const setTheme = (next: ThemeId) => {
    applyTheme(next);
  };

  return [theme, setTheme];
}
