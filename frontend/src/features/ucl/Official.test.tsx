import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { Official } from "./Official";

afterEach(cleanup);

test.each([
  ["start", "✓", "in the official lineup"],
  ["bench", "⑂", "on the bench in the official lineup"],
  ["out", "✕", "not in the squad for this match"],
] as const)("an official lineup says %s", (says, mark, words) => {
  render(<Official says={says} />);
  expect(screen.getByTitle(words)).toHaveTextContent(mark);
});

test("nothing before it's out", () => {
  const { container } = render(<Official says={null} />);
  expect(container).toBeEmptyDOMElement();
});
