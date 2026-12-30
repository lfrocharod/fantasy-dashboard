import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { TestQuestion } from "./TestQuestion";

const server = vi.hoisted(() => ({ result: null as string | null, asked: 0 }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const now = new Date().toISOString();
  const answers: Record<string, unknown> = {
    "/api/session": { demo: false },
    "/api/ucl/team/answered": { title: "Saved: P121 in, P21 out", text: "Matchday 7.", at: now },
  };
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: (request: Request) => {
      const { pathname } = new URL(request.url);
      if (pathname !== "/api/settings/test-question") return Promise.resolve(Response.json(answers[pathname]));
      server.asked++;
      return Promise.resolve(Response.json({ sent: now, result: server.result }));
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const show = (at: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[at]}><TestQuestion /></MemoryRouter>
    </QueryClientProvider>,
  );

test("opened with Choose, it still shows the answer that arrived", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  server.result = "Test worked: you answered No";
  show("/settings?question=choose");
  expect(await screen.findByText("Test worked: you answered No.")).toBeTruthy();
  expect(screen.getByText("“Choose” works: it opened this page.")).toBeTruthy();
  expect(await screen.findByText("Saved: P121 in, P21 out")).toBeTruthy();
});

test("an answer shows by itself while the page stays open, and then it stops asking", async () => {
  vi.useFakeTimers({ now: Date.now() });
  Object.assign(server, { result: null, asked: 0 });
  show("/settings");
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  await pass(100);
  expect(screen.getByText(/No answer yet/)).toBeTruthy();
  server.result = "Test worked: you answered Yes";
  await pass(5_000);
  expect(screen.getByText("Test worked: you answered Yes.")).toBeTruthy();
  const { asked } = server;
  await pass(300_000);
  expect(server.asked).toBe(asked);
});
