import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { $api } from "@/api/client";
import { useSquads } from "./useSquads";

const server = vi.hoisted(() => ({ demo: false, changed: true, asked: [] as string[] }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => {
      const { pathname } = new URL(request.url);
      server.asked.push(`${request.method} ${pathname}`);
      if (pathname === "/api/session") return Response.json({ authenticated: true, demo: server.demo });
      if (pathname === "/api/fpl/squads") {
        return Response.json({ at: "2027-01-10T12:00:00Z", answered: true, changed: server.changed });
      }
      const first = server.asked.filter((a) => a === "GET /api/fpl/overview").length === 1;
      return Response.json({ lineup: { gone: first ? [] : ["Old"] } });
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

afterEach(() => {
  cleanup();
  Object.assign(server, { demo: false, changed: true, asked: [] });
});

function Page() {
  useSquads();
  const q = $api.useQuery("get", "/api/fpl/overview");
  return <p>{q.data ? `gone: ${q.data.lineup?.gone.join() || "nobody"}` : "loading"}</p>;
}

const open = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
    </QueryClientProvider>,
  );
const times = (call: string) => server.asked.filter((a) => a === call).length;

test("the page loads again when someone has moved", async () => {
  open();
  expect(await screen.findByText("gone: Old")).toBeTruthy();
  expect(times("POST /api/fpl/squads")).toBe(1);
});

test("nothing loads twice when nobody has", async () => {
  server.changed = false;
  open();
  await waitFor(() => expect(times("POST /api/fpl/squads")).toBe(1));
  await new Promise((r) => setTimeout(r, 50));
  expect(times("GET /api/fpl/overview")).toBe(1);
});

test("the demo doesn't ask FPL", async () => {
  server.demo = true;
  open();
  expect(await screen.findByText("gone: nobody")).toBeTruthy();
  await new Promise((r) => setTimeout(r, 50));
  expect(times("POST /api/fpl/squads")).toBe(0);
});
