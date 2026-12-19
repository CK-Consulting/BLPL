import { useEffect, useRef, useState } from "react";
import { THEMES, getThemeMeta, type ThemeId, useTheme } from "../theme";
import { Moon, Sun } from "./Icons";

/**
 * Accessible WCAG 2.2 theme switcher menu for choosing between dark and light
 * color schemes without leaving the current screen.
 */
export function ThemeSwitcher({ compact = false }: { compact?: boolean }) {
  const [theme, setTheme] = useTheme();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement | null>(null);
  const current = getThemeMeta(theme);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrap.current && !wrap.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const choose = (id: ThemeId) => {
    setTheme(id);
    setOpen(false);
  };

  return (
    <div className="theme-switcher" ref={wrap}>
      <button
        type="button"
        className={`theme-trigger${compact ? " compact" : ""}`}
        aria-label={`Color scheme: ${current.name}`}
        aria-haspopup="menu"
        aria-expanded={open}
        title={`Color scheme: ${current.name} (${current.scheme} mode)`}
        onClick={() => setOpen((v) => !v)}
      >
        {current.scheme === "dark" ? <Moon size={15} /> : <Sun size={15} />}
        {!compact && <span className="theme-trigger-label">{current.name}</span>}
        <span className="theme-caret" aria-hidden="true">▾</span>
      </button>

      {open && (
        <div className="theme-menu" role="menu" aria-label="Color scheme">
          <div className="theme-menu-heading">WCAG 2.2 Color Schemes</div>
          {THEMES.map((item) => {
            const active = item.id === theme;
            return (
              <button
                key={item.id}
                type="button"
                role="menuitemradio"
                aria-checked={active}
                className={`theme-option${active ? " on" : ""}`}
                onClick={() => choose(item.id)}
              >
                <span
                  className="theme-swatch"
                  aria-hidden="true"
                  style={{
                    background: item.tokens.surface,
                    borderColor: item.tokens.line,
                  }}
                >
                  <span style={{ background: item.tokens.accent }} />
                </span>
                <span className="theme-option-text">
                  <span className="theme-option-name">{item.name}</span>
                  <span className="theme-option-meta">{item.scheme === "dark" ? "Dark" : "Light"}</span>
                </span>
                {active && (
                  <span className="theme-check" aria-hidden="true">
                    ✓
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
