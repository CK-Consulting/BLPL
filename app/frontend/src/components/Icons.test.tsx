import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import * as Icons from "./Icons";

/* The project settings button was an empty box on any machine without a Nerd
   Font: its icon was a character only such a font can draw, and the app ships
   no font. An icon has to be a drawing the page carries itself. */
describe("icons", () => {
  const all = Object.entries(Icons) as [string, (p?: { size?: number }) => React.ReactElement][];

  it.each(all)("%s is drawn as SVG, with no character left to a font", (_name, icon) => {
    const { container } = render(icon({ size: 18 }));
    expect(container.querySelector("svg > *")).not.toBeNull();
    expect(container.textContent).toBe("");
  });
});
