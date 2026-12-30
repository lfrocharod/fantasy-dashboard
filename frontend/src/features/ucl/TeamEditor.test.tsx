import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { type Man, type MyTeam, type Save, TeamEditor } from "./TeamEditor";

afterEach(cleanup);

const man = (id: number, position: Man["position"]): Man => ({ id, name: `P${id}`, team: "Club", position, price: 5 });
const LINE: [Man["position"], number[]][] = [
  ["GK", [1, 2]], ["DEF", [11, 12, 13, 14, 15]], ["MID", [21, 22, 23, 24, 25]], ["FWD", [31, 32, 33]],
];
const BENCH = [2, 15, 25, 33];
const team: MyTeam = {
  matchday: 7, bank: 2.5, undo: null, freeTransfers: 1, chips: {}, confirmed: true, playing: null, playingSquad: [],
  squad: LINE.flatMap(([pos, ids]) => ids.map((id) => ({
    ...man(id, pos), isStarter: !BENCH.includes(id), isCaptain: id === 31, benchOrder: BENCH.indexOf(id) + 12,
  }))),
};

function show(props: Partial<Parameters<typeof TeamEditor>[0]> = {}, answer: string | null = null) {
  const save = vi.fn(async () => answer);
  render(<TeamEditor team={team} advised={[]} players={[man(121, "MID"), man(131, "FWD")]}
    save={save as unknown as Save} {...props} />);
  return save;
}
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const disabled = (name: string) => (screen.getByRole("button", { name }) as HTMLButtonElement).disabled;

test("one tap confirms an advised transfer, and a refusal is shown", async () => {
  const advised = [{ out: team.squad[7]!, in: man(121, "MID") }, { out: man(99, "MID"), in: man(122, "MID") }];
  const save = show({ advised }, "That costs €1.0m more than you have.");
  press("I made this transfer"); // the second one's player isn't in the squad: it's done, or old
  expect(save).toHaveBeenCalledWith("transfer", { out: [21], in: [121] });
  expect(await screen.findByText("That costs €1.0m more than you have.")).toBeTruthy();
});

test("a whole new squad is confirmed at once, not one transfer at a time", () => {
  const advised = team.squad.slice(0, 6).map((p) => ({ out: p, in: man(100 + p.id, p.position) }));
  const after = { players: team.squad.map((p, i) => p.id + (i < 6 ? 100 : 0)), captain: 31 };
  const save = show({ advised, after });
  expect(screen.queryByRole("button", { name: "I made this transfer" })).toBeNull();
  press("I picked this squad");
  expect(save).toHaveBeenCalledWith("squad", after);
});

test("a few transfers: all at once with their line-up, or one by one", () => {
  const advised = [21, 31].map((id) => ({ out: team.squad.find((p) => p.id === id)!, in: man(100 + id, id > 30 ? "FWD" : "MID") }));
  const after = { players: team.squad.map((p) => (p.id === 21 || p.id === 31 ? p.id + 100 : p.id)), captain: 131 };
  const save = show({ advised, after });
  expect(screen.getByRole("button", { name: "I made this transfer" })).toBeTruthy(); // for the one who isn't captain
  press("I made both transfers");
  expect(save).toHaveBeenCalledWith("squad", after);
});

test("another transfer: only the same position, and a new captain if he leaves", async () => {
  const save = show();
  press("Other transfer");
  fireEvent.change(screen.getByLabelText("Who left"), { target: { value: "31" } });
  fireEvent.change(screen.getByLabelText("Who came in"), { target: { value: "p1" } });
  expect(screen.queryByRole("button", { name: /P121/ })).toBeNull();
  press(/P131/);
  expect(disabled("I made this transfer")).toBe(true);
  fireEvent.change(screen.getByLabelText(/Who is captain now/), { target: { value: "131" } });
  press("I made this transfer");
  expect(save).toHaveBeenCalledWith("transfer", { out: [31], in: [131], captain: 131 });
  expect(await screen.findByText(/^Saved/)).toBeTruthy();
});

test("the line-up, its bench order and the captain", () => {
  const save = show({ team: { ...team, matchday: 8, playing: 7, playingSquad: team.squad } });
  press("Captain and line-up");
  fireEvent.click(screen.getByLabelText(/P32/, { selector: "[type=checkbox]" }));
  expect(disabled("Save the line-up")).toBe(true);
  fireEvent.click(screen.getByLabelText(/P33/, { selector: "[type=checkbox]" }));
  press("Move P32 up");
  fireEvent.click(screen.getByLabelText("P21 is captain"));
  press("Save the line-up");
  expect(save).toHaveBeenCalledWith("lineup", {
    starters: [1, 11, 12, 13, 14, 21, 22, 23, 24, 31, 33], bench: [2, 15, 32, 25], captain: 21, inPlay: true,
  });
});

test("corrections send only what changed, and undo says what it takes back", async () => {
  const save = show({ team: { ...team, undo: "P121 for P21" } });
  press("Bank, transfers and chips");
  expect(disabled("Save")).toBe(true);
  fireEvent.change(screen.getByLabelText("Free transfers left"), { target: { value: "2" } });
  press("Save");
  expect(save).toHaveBeenCalledWith("correct", { freeTransfers: 2 });
  await screen.findByText(/^Saved/);
  press("Undo: P121 for P21");
  expect(save).toHaveBeenLastCalledWith("undo", undefined);
});

test("a transfer made in time and confirmed later counts for the matchday under way", () => {
  const save = show({ team: { ...team, matchday: 8, playing: 7, playingSquad: team.squad } });
  press("Other transfer");
  fireEvent.change(screen.getByLabelText("Who left"), { target: { value: "21" } });
  fireEvent.change(screen.getByLabelText("Who came in"), { target: { value: "p1" } });
  press(/P121/);
  fireEvent.click(screen.getByLabelText(/before matchday 7's deadline/));
  press("I made this transfer");
  expect(save).toHaveBeenCalledWith("transfer", { out: [21], in: [121], late: true });
});

test("the squad is confirmed once, with its numbers", () => {
  const save = show({ team: { ...team, confirmed: false, chips: { limitless: 3 } } });
  expect(screen.getByText(/P31 \(C\), P32, P33 \(bench\)/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Bank, in €m"), { target: { value: "1,5" } });
  fireEvent.change(screen.getByLabelText("Wildcard"), { target: { value: "5" } });
  press("Yes, all of this is right");
  expect(save).toHaveBeenCalledWith("correct", {
    bank: 1.5, freeTransfers: 1, chips: { wildcard: 5, limitless: 3 }, confirm: true,
  });
});

test("a season starts with fifteen players of your own choice", () => {
  const all = LINE.flatMap(([pos, ids]) => ids.map((id) => man(id, pos)));
  const save = show({ team: { ...team, squad: [], confirmed: false }, players: [...all, man(16, "DEF")] });
  for (const p of all) {
    fireEvent.change(screen.getByLabelText("Add a player"), { target: { value: p.name } });
    fireEvent.click(screen.getAllByRole("button", { name: new RegExp(`${p.name} \\(Club\\)`) }).at(-1)!);
  }
  expect(disabled("This is my squad")).toBe(true);
  fireEvent.change(screen.getByLabelText("Captain"), { target: { value: "31" } });
  press("This is my squad");
  expect(save).toHaveBeenCalledWith("squad", { players: all.map((p) => p.id), captain: 31 });
});
