import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { SyncButton } from "./HomePage";

const server = vi.hoisted(() => ({ answer: () => new Response(), asked: [] as string[] }));

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (r: Request) => {
      server.asked.push(`${r.method} ${new URL(r.url).pathname}`);
      return server.answer();
    },
  });
  return { fetchClient, $api: {} };
});

afterEach(cleanup);

const press = () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SyncButton league="NFL" />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Sync NFL now" }));
};

test.each([
  ["synced", "Updated"],
  ["fresh", "Already up to date"],
  ["failed", "Didn't work, try later"],
])("a sync that ends as %s says so", async (result, says) => {
  server.asked = [];
  server.answer = () => Response.json({ result });
  press();
  expect((screen.getByRole("button") as HTMLButtonElement).disabled).toBe(true);
  expect(await screen.findByText(says)).toBeTruthy();
  expect((screen.getByRole("button") as HTMLButtonElement).disabled).toBe(false);
  expect(server.asked).toEqual(["POST /api/sync/nfl"]);
});

test("no answer counts as failed", async () => {
  server.answer = () => {
    throw new TypeError("offline");
  };
  press();
  expect(await screen.findByText(/Didn't work/)).toBeTruthy();
});
