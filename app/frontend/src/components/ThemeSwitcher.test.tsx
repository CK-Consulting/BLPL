import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ThemeSwitcher } from "./ThemeSwitcher";
import { initTheme } from "../theme";

describe("ThemeSwitcher", () => {
  beforeEach(() => {
    localStorage.clear();
    initTheme();
  });

  it("switches from Solder Mask Dark to Drafting Daylight and updates the root theme", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitcher />);

    await user.click(screen.getByRole("button", { name: /Color scheme: Solder Mask Dark/i }));
    const lightOption = screen.getByRole("menuitemradio", { name: /Drafting Daylight/i });
    expect(lightOption).toHaveAttribute("aria-checked", "false");

    await user.click(lightOption);
    expect(document.documentElement.getAttribute("data-theme")).toBe("drafting-light");
    expect(document.documentElement.getAttribute("data-color-scheme")).toBe("light");
    expect(screen.getByRole("button", { name: /Color scheme: Drafting Daylight/i })).toBeInTheDocument();
  });

  it("closes the menu when Escape is pressed", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitcher />);

    await user.click(screen.getByRole("button", { name: /Color scheme:/i }));
    expect(screen.getByRole("menu", { name: "Color scheme" })).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("offers the look the app had before themes as Classic", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitcher />);
    await user.click(screen.getByRole("button", { name: /Color scheme:/i }));
    expect(screen.getAllByRole("menuitemradio")).toHaveLength(5);
    await user.click(screen.getByRole("menuitemradio", { name: /Classic/i }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("classic");
    expect(document.documentElement.getAttribute("data-color-scheme")).toBe("dark");
    expect(localStorage.getItem("blpl.theme")).toBe("classic");
  });
});
