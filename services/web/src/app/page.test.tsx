// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, it } from "vitest";

import Home from "@/app/page";

afterEach(cleanup);

it("opens on the chat: where to, examples to tap and a place to write", () => {
  render(<Home />);
  screen.getByRole("heading", { level: 1, name: "לאן נוסעים?" });
  for (const example of [
    "להגיע לקניון עזריאלי עד 9",
    "מדיזנגוף סנטר, עכשיו",
    "הכי פחות הליכה לתחנה המרכזית",
  ]) {
    screen.getByRole("button", { name: example });
  }
  screen.getByRole("textbox", { name: "הודעה" });
  screen.getByRole("button", { name: "שליחה" });
  screen.getByText("אם תאשרו מיקום, נצא ממנו. אחרת נשאל מאיפה.");
  screen.getByText("Punto");
});
