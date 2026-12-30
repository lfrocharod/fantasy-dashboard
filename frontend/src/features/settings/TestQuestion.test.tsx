import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { TestQuestion } from "./TestQuestion";

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const now = new Date().toISOString();
  const answers: Record<string, unknown> = {
    "/api/session": { demo: false },
    "/api/settings/test-question": { sent: now, result: "Test worked: you answered No" },
    "/api/ucl/team/answered": { title: "Saved: P121 in, P21 out", text: "Matchday 7.", at: now },
  };
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: (request: Request) => Promise.resolve(Response.json(answers[new URL(request.url).pathname])),
  });
  return { fetchClient, $api: createClient(fetchClient) };
});
afterEach(cleanup);

test("opened with Choose, it still shows the answer that arrived", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/settings?question=choose"]}><TestQuestion /></MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText("Test worked: you answered No.")).toBeTruthy();
  expect(screen.getByText("“Choose” works: it opened this page.")).toBeTruthy();
  expect(await screen.findByText("Saved: P121 in, P21 out")).toBeTruthy();
});
