import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import OptimizerPage from "./OptimizerPage";
import OverviewPage from "./OverviewPage";

const WAITING = "The matches of matchday 11 (round of 16) aren't known yet.";
const server = vi.hoisted(() => ({ pages: {} as Record<string, unknown> }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => Response.json(server.pages[new URL(request.url).pathname] ?? null),
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

beforeEach(() => {
  const team = { matchday: 11, bank: 1, undo: null, freeTransfers: 15, chips: {}, confirmed: true, playing: null,
    playingSquad: [], squad: [{ playerId: 1, name: "P1", teamName: "Club", position: "GK", price: 5, isStarter: true,
      isCaptain: true, benchOrder: 0 }] };
  server.pages = {
    "/api/ucl/team": team,
    "/api/ucl/team/market": [],
    "/api/ucl/overview": { matchday: 11, deadlineIso: null, hasSquad: true, waiting: WAITING, cards: null, live: null,
      liveHistory: [], captaincy: null, checklist: [], squad: [], fixtures: [] },
    "/api/ucl/optimizer": { available: false, waiting: WAITING, output: null, calibration: null },
  };
});
afterEach(cleanup);

const show = (page: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  );

test.each([["Overview", <OverviewPage key="o" />], ["Optimizer", <OptimizerPage key="p" />]])(
  "between a round and the next draw the %s says what it waits for", async (_name, page) => {
    show(page);
    expect(await screen.findByText("The next round isn't drawn yet")).toBeTruthy();
    expect(screen.getByText(WAITING)).toBeTruthy();
    expect(screen.queryByText("No optimizer run yet")).toBeNull();
  });
