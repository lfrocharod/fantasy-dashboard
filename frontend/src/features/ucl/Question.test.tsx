import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Choose, QuestionCard } from "./Question";

const question = {
  matchday: 7, captain: "P32",
  swaps: [{ out: 21, outName: "P21", in: 121, inName: "P121" }, { out: 31, outName: "P31", in: 131, inName: "P131" }],
};
const player = (id: number, position: string) => ({ playerId: id, name: `P${id}`, teamName: "Club", position, price: 5,
  isStarter: true, isCaptain: false, benchOrder: 0 });
const server = vi.hoisted(() => ({ question: null as unknown, sent: [] as unknown[], refuse: "" }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => {
      const { pathname } = new URL(request.url);
      if (request.method === "POST") {
        server.sent.push(await request.json());
        if (server.refuse) return Response.json({ detail: server.refuse }, { status: 409 });
        server.question = null;
        return Response.json({});
      }
      if (pathname === "/api/ucl/team/question") return Response.json(server.question);
      if (pathname === "/api/ucl/team/market") {
        return Response.json([{ id: 122, name: "P122", team: "Club", position: "MID", price: 5 }]);
      }
      return Response.json({ playing: null, squad: [player(21, "MID"), player(22, "MID"), player(31, "FWD")], playingSquad: [] });
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

beforeEach(() => void Object.assign(server, { question, sent: [], refuse: "" }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const show = (page: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  );

test("Yes saves all of it, and the question goes away", async () => {
  show(<QuestionCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Yes, all" }));
  await waitFor(() => expect(screen.queryByText(/did you make/)).toBeNull());
  expect(server.sent).toEqual([{ out: [21, 31], in: [121, 131], lineup: true }]);
});

test("more than five changes are a new squad", async () => {
  const swaps = [1, 2, 3, 4, 5, 6].map((i) => ({ out: i, outName: `P${i}`, in: 100 + i, inName: `P${100 + i}` }));
  server.question = { ...question, matchday: 9, swaps };
  show(<QuestionCard />);
  expect(await screen.findByText("Matchday 9: did you pick the new squad?")).toBeTruthy();
});

test("a squad that isn't possible: it says why, and still asks", async () => {
  server.refuse = "That costs €1.0m more than you have.";
  show(<QuestionCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Yes, all" }));
  expect(await screen.findByText(server.refuse)).toBeTruthy();
  expect(screen.getByRole("button", { name: "No" })).toBeTruthy();
});

test("Choose: one of the suggested transfers, and one of your own", async () => {
  show(<Choose />);
  fireEvent.click(await screen.findByLabelText(/P131/));
  await screen.findByRole("option", { name: /P22/ });
  expect(screen.queryByRole("option", { name: /P31/ })).toBeNull(); // he left already
  fireEvent.change(screen.getByLabelText("Who left"), { target: { value: "22" } });
  fireEvent.change(screen.getByLabelText("Who came in"), { target: { value: "p12" } });
  fireEvent.click(screen.getByRole("button", { name: /P122/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save this" }));
  await waitFor(() => expect(server.sent).toEqual([{ out: [31, 22], in: [131, 122], lineup: false }]));
});

/** Lets the page's timers run for that long. */
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

test("answered on the phone while the page stays open: the question goes away", async () => {
  vi.useFakeTimers();
  show(<QuestionCard />);
  await pass(100);
  expect(screen.getByText(/did you make/)).toBeTruthy();
  server.question = null;
  await pass(61_000);
  expect(screen.queryByText(/did you make/)).toBeNull();
});

test("answered on the phone while you're ticking: your ticks stay", async () => {
  vi.useFakeTimers();
  show(<Choose />);
  await pass(100);
  fireEvent.click(screen.getByLabelText(/P131/));
  server.question = null;
  await pass(130_000);
  expect((screen.getByLabelText(/P131/) as HTMLInputElement).checked).toBe(true);
});
