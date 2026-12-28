import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Api } from "@/api/client";
import { SaveOne } from "./SaveOne";

const player = (name: string) => ({ playerId: name.length, name }) as Api["OptPlayer"];
const plan = (names: string[], left: number, now: number, later: number): Api["SavingPlan"] => ({
  in: names.map((n) => player(`New ${n}`)),
  out: names.map((n) => player(`Old ${n}`)),
  left,
  now,
  later,
});
const page = (...plans: Api["SavingPlan"][]) =>
  render(<SaveOne md={7} s={{ matchday: 8, kickoff: "2027-01-27T20:00:00Z", free: 2, plans }} />);

test("says which way is better, and shows both", () => {
  page(plan(["Ann", "Bob"], 2, 60, 66), plan(["Ann"], 3, 58, 70.5), plan(["Bob"], 3, 57, 70));
  expect(screen.getByText("Save one.").parentElement).toHaveTextContent("adds 2.5 points over the two matchdays");
  expect(screen.getAllByRole("row")).toHaveLength(4);
  expect(screen.getAllByRole("row")[1]).toHaveTextContent("New Ann for Old AnnNew Bob for Old Bobthen 2 free");
  expect(screen.getByText(/All of matchday 8 starts together/)).toHaveTextContent("27 Jan, 14:00");
});

test("a small difference is about level", () => {
  page(plan(["Ann", "Bob"], 2, 60, 66), plan([], 3, 57, 68.6));
  expect(screen.getByText("About level.").parentElement).toHaveTextContent("Using them all now is 0.4 points ahead");
  expect(screen.getByText("No transfer")).toBeInTheDocument();
});

test("nothing to compare, nothing to show", () => {
  const { container } = page(plan(["Ann"], 3, 57, 68));
  expect(container).toBeEmptyDOMElement();
});
