import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Layout } from "@/shared/Layout";
import LoginPage from "./LoginPage";

// A stand-in server: signed out until the right password is posted.
const server = vi.hoisted(() => ({ signedIn: false }));

// The real clients, but with an absolute base URL (Node's Request needs one)
// and the stand-in server behind them.
vi.mock("@/api/client", async () => {
  const { default: createFetchClient } = await import("openapi-fetch");
  const { default: createClient } = await import("openapi-react-query");
  const fetchClient = createFetchClient({
    baseUrl: "http://localhost",
    fetch: async (request: Request) => {
      if (new URL(request.url).pathname === "/api/session") {
        return Response.json({ authenticated: server.signedIn, demo: false });
      }
      const { password } = (await request.json()) as { password: string };
      if (password !== "right") return Response.json({ detail: "wrong password" }, { status: 401 });
      server.signedIn = true;
      return Response.json({ ok: true });
    },
  });
  return { fetchClient, $api: createClient(fetchClient) };
});

beforeEach(() => {
  server.signedIn = false;
});
afterEach(cleanup);

/** Open a page while signed out, which lands on the login form. */
async function openSignedOut(path: string) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route element={<Layout />}>
            <Route path="/" element={<p>home page</p>} />
            <Route path="/nfl" element={<p>nfl page</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return screen.findByLabelText("Password");
}

test.each([
  ["/", "home page"],
  ["/nfl", "nfl page"],
])("the right password opens %s, the page you came for", async (path, page) => {
  const user = userEvent.setup();
  await user.type(await openSignedOut(path), "right");
  await user.click(screen.getByRole("button", { name: "Sign in" }));

  expect(await screen.findByText(page)).toBeInTheDocument();
  expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
});

test("a wrong password says so and stays on the login form", async () => {
  const user = userEvent.setup();
  const input = await openSignedOut("/");
  await user.type(input, "wrong");
  await user.click(screen.getByRole("button", { name: "Sign in" }));

  expect(await screen.findByText("wrong password")).toBeInTheDocument();
  expect(input).toHaveValue("wrong");
  expect(screen.queryByText("home page")).not.toBeInTheDocument();
});
