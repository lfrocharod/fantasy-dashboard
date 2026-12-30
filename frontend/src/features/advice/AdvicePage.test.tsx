import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Api } from "@/api/client";
import AdvicePage from "./AdvicePage";

const server = vi.hoisted(() => ({ leagues: [] as unknown[], starts: { bands: [], weeks: [] } as unknown }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (r: Request) =>
      Response.json(r.url.endsWith("/starts/record") ? server.starts : { leagues: server.leagues }),
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

afterEach(cleanup);

const side = (points: number | null, players: [string, number | null][] = [], more: Partial<Api["AdviceSide"]> = {}) => ({
  points,
  players: players.map(([name, p]) => ({ name, points: p })),
  out: [],
  captain: null,
  ...more,
});
const round = (r: Partial<Api["AdviceRound"]>): Api["AdviceRound"] => ({
  round: 9, day: null, expected: 40, app: side(50), you: side(44), gain: 6, rebuilt: false, ...r,
});

function page(...leagues: Api["AdviceLeague"][]) {
  server.leagues = leagues;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AdvicePage />
    </QueryClientProvider>,
  );
}

test("adds up the lineups and says who differed", async () => {
  page({
    league: "UCL",
    moves: [],
    lineups: [
      round({ round: 7, app: side(null, [], { captain: { name: "Ann", points: null } }), you: null, gain: null, expected: 55.6 }),
      round({ round: 6, app: side(50, [["Bo", 9]]), you: side(44, [["Cy", 3]], { captain: { name: "Dee", points: 2 } }), rebuilt: true }),
      round({ round: 5, app: side(30), you: side(41), gain: -11 }),
    ],
  });
  expect(await screen.findByText("5 points fewer")).toBeInTheDocument();
  expect(screen.getByText(/in 2 matchdays: better in 1, worse in 1, level in 0/)).toBeInTheDocument();
  const [, seven, six] = screen.getAllByRole("row");
  expect(within(seven!).getByText("55.6")).toBeInTheDocument();
  expect(seven).toHaveTextContent("App: captain Ann");
  expect(six).toHaveTextContent("MD6 *App: Bo 9You: Cy 3, captain Dee 25044+6");
  expect(screen.getByText(/Rounds with a \* are from before 28 December/)).toBeInTheDocument();
});

test("shows who came in for whom", async () => {
  const moves = [
    round({ app: side(4, [["Ann", 6]], { out: [{ name: "Bo", points: 2 }] }), you: side(0), gain: 4 }),
    round({ round: 8, app: side(null, [["Cy", null]], { out: [{ name: "Dee", points: null }] }), you: null, gain: null, expected: 1.5 }),
  ];
  page({ league: "FPL", lineups: [round({ gain: null, app: side(null), you: null })], moves });
  expect(await screen.findByText("4 points more")).toBeInTheDocument();
  expect(screen.getByText("The first gameweek still waits for its points.")).toBeInTheDocument();
  expect(screen.getByText("App: Ann 6 for Bo 2")).toBeInTheDocument();
  expect(screen.getByText("You: no change")).toBeInTheDocument();
  expect(screen.getByText("App: Cy for Dee").closest("tr")).toHaveTextContent("+1.5expected––");
});

test("lists only the NBA nights that differ, by date", async () => {
  const same = round({ round: 71, day: "2026-12-29", app: side(210), you: side(210), gain: 0 });
  const differs = (day: number) =>
    round({ round: day, day: `2026-12-${day - 42}`, app: side(180, [["Ann", 31]]), you: side(161, [["Bo", 12]]), gain: 19 });
  page({ league: "NBA", moves: [], lineups: [same, ...Array.from({ length: 12 }, (_, i) => differs(70 - i))] });
  expect(await screen.findByText(/in 13 nights: better in 12, worse in 0, level in 1/)).toBeInTheDocument();
  expect(screen.queryByText("Tue, Dec 29")).not.toBeInTheDocument();
  expect(screen.getByText("Mon, Dec 28").closest("tr")).toHaveTextContent("App: Ann 31You: Bo 12180161+19");
  expect(screen.getAllByRole("row")).toHaveLength(11);
  fireEvent.click(screen.getByRole("button", { name: "Show all 12" }));
  expect(screen.getAllByRole("row")).toHaveLength(13);
});

test("NBA nights with nothing to choose need no table", async () => {
  page({ league: "NBA", moves: [], lineups: [round({ round: 71, day: "2026-12-29", app: side(210), you: side(210), gain: 0 })] });
  expect(await screen.findByText("as many points as yours")).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("an empty log says so", async () => {
  page();
  expect(await screen.findByText("Nothing to compare yet")).toBeInTheDocument();
});

test("says how FPL's start chances turned out, below the leagues", async () => {
  server.starts = {
    bands: [{ lo: 0.85, players: 120, said: 0.93, started: 0.9 }],
    weeks: [{ gw: 18, places: 220, right: 187, same: 176, misses: [] }],
  };
  page();
  const section = (await screen.findByRole("heading", { name: "FPL start chances" })).closest("section");
  expect(await within(section!).findByText(/the likeliest elevens had/)).toHaveTextContent("In gameweek 18, the likeliest elevens had 85%");
});
