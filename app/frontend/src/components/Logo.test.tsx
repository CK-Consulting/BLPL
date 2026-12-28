import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Logo } from "./Logo";
import favicon from "../../public/favicon.svg?raw";
import { MARK, SMALL_MARK, WORD } from "./logoPaths";

const drawn = (el: Element) => [...el.querySelectorAll("path")].map((p) => p.getAttribute("d"));

describe("Logo", () => {
  it("is one image named BLPL, with or without the word", () => {
    const { rerender } = render(<Logo />);
    expect(drawn(screen.getByRole("img", { name: "BLPL" }))).not.toContain(WORD);
    rerender(<Logo withText />);
    expect(drawn(screen.getByRole("img", { name: "BLPL" }))).toContain(WORD);
  });

  it("uses the simpler drawing at small sizes and the full one above", () => {
    const { rerender } = render(<Logo size={30} />);
    expect(drawn(screen.getByRole("img"))).toEqual([SMALL_MARK.doc, SMALL_MARK.top, SMALL_MARK.trace]);
    rerender(<Logo size={48} />);
    expect(drawn(screen.getByRole("img"))).toEqual([MARK.doc, MARK.top, MARK.low, MARK.trace]);
  });

  it("matches the favicon, which is a second copy of the small drawing", () => {
    const svg = new DOMParser().parseFromString(favicon, "image/svg+xml");
    expect(drawn(svg.documentElement)).toEqual([SMALL_MARK.doc, SMALL_MARK.top, SMALL_MARK.trace]);
  });
});
