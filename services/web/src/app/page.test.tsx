// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import Home from "@/app/page";

afterEach(cleanup);

it("opens on the chat: where to and a place to write, with no suggested trips", () => {
  render(<Home />);
  screen.getByRole("heading", { level: 1, name: "לאן נוסעים?" });
  expect(screen.getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["שליחה"]);
  const field = screen.getByRole("textbox", { name: "הודעה" }) as HTMLInputElement;
  expect(field.placeholder).not.toMatch(/למשל|עזריאלי/);
  screen.getByRole("button", { name: "שליחה" });
  screen.getByText("אם תאשרו מיקום, נצא ממנו. אחרת נשאל מאיפה.");
  screen.getByText("Punto");
});

it("the drawn line is decoration, with no line number on it", () => {
  const { container } = render(<Home />);
  const drawings = [...container.querySelectorAll("[data-opening-line]")];
  expect(drawings).toHaveLength(2); // phone and sidebar; CSS shows one
  for (const drawing of drawings) expect(drawing.getAttribute("aria-hidden")).toBe("true");
  expect(container.querySelector("[data-plate]")).toBeNull();
});
