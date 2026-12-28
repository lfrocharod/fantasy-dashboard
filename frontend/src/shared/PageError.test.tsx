import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { routes } from "@/routes";

vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => {
      const { pathname } = new URL(request.url);
      if (pathname === "/api/session") return Response.json({ authenticated: true, demo: false });
      return Response.json(pathname === "/api/fpl/squads" ? { at: null, answered: false, changed: false } : []);
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});
vi.mock("@/features/fpl/OverviewPage", () => ({
  default: () => {
    throw new Error("xpts is undefined");
  },
}));
vi.mock("@/features/fpl/PlayersPage", () => ({ default: () => <p>players page</p> }));

beforeEach(() => void vi.spyOn(console, "error").mockImplementation(() => {}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test("a page that crashes leaves the menus, and the next page works", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/fpl"] })} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("This page couldn't be shown")).toBeTruthy();
  expect(screen.getByText("xpts is undefined")).toBeTruthy();
  expect(screen.getByRole("link", { name: /Settings/ })).toBeTruthy(); // the app's menu
  await userEvent.setup().click(screen.getByRole("link", { name: "Players & FA" })); // the league's tabs
  expect(await screen.findByText("players page")).toBeTruthy();
  expect(screen.queryByText("This page couldn't be shown")).toBeNull();
});
