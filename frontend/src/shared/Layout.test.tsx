import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { LeagueTabs } from "./Layout";

const hoursAgo = (h: number) => new Date(Date.now() - h * 36e5).toISOString();
const server = vi.hoisted(() => ({ demo: false, asked: [] as string[] }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => {
      const { pathname } = new URL(request.url);
      server.asked.push(pathname);
      if (pathname === "/api/session") return Response.json({ authenticated: true, demo: server.demo });
      return Response.json([
        { league: "FPL", updatedAt: hoursAgo(2), stale: false, season: "active", byHand: false },
        { league: "UCL", updatedAt: hoursAgo(2), stale: false, season: "active", byHand: false, note: "Recent form is from 1 November." },
        { league: "NFL", updatedAt: hoursAgo(30), stale: true, season: "active", byHand: false },
        { league: "NBA", updatedAt: hoursAgo(300), stale: false, season: "paused", byHand: false, result: "You won your last matchup 1500.0–1400.0." },
      ]);
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

afterEach(() => {
  cleanup();
  server.demo = false;
  server.asked = [];
});

const open = (base: string, note?: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <LeagueTabs base={base} tabs={[["", "Overview"]]} note={note} />
      </MemoryRouter>
    </QueryClientProvider>,
  );

test("a league's pages say when its data landed", async () => {
  open("/fpl");
  expect((await screen.findByText(/Data updated/)).textContent).toBe("Data updated 2h ago");
});

test("a page can add a note of its own", async () => {
  open("/ucl", "squads read just now");
  expect((await screen.findByText(/Data updated/)).textContent).toMatch(/2h ago · squads read just now · Recent form/);
});

test("old data comes with a warning", async () => {
  open("/nfl");
  expect((await screen.findByText(/Data updated/)).textContent).toMatch(/1d ago ⚠ The sync may be off/);
});

test("a source that went quiet is named next to it", async () => {
  open("/ucl");
  expect((await screen.findByText(/Data updated/)).textContent).toBe(
    "Data updated 2h ago · Recent form is from 1 November.",
  );
});

test("the demo's frozen data has no age", async () => {
  server.demo = true;
  open("/fpl");
  await waitFor(() => expect(server.asked).toEqual(expect.arrayContaining(["/api/session", "/api/freshness"])));
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.queryByText(/Data updated/)).toBeNull();
});

test("a finished season says how it ended", async () => {
  open("/nba");
  expect((await screen.findByText(/You won your last matchup/)).textContent).toMatch(/^Season over\. You won/);
  cleanup();
  open("/fpl");
  await screen.findByText(/Data updated/);
  expect(screen.queryByText("Season over.")).toBeNull();
});
