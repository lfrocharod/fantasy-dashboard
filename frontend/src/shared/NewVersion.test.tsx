import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { NewVersion } from "./NewVersion";

let live = "/assets/index-old.js";
const reload = vi.fn();

beforeEach(() => {
  live = "/assets/index-old.js";
  sessionStorage.clear();
  reload.mockReset();
  const script = document.createElement("script");
  script.type = "module";
  script.setAttribute("src", "/assets/index-old.js");
  document.head.append(script);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(`<script type="module" src="${live}"></script>`)));
});
afterEach(() => {
  cleanup();
  document.head.replaceChildren();
  vi.unstubAllGlobals();
});

const open = () =>
  render(
    <MemoryRouter>
      <NewVersion reload={reload} />
      <button type="button">Sync now</button>
    </MemoryRouter>,
  );
const comeBack = () => act(async () => void document.dispatchEvent(new Event("visibilitychange")));

test("the same version changes nothing", async () => {
  open();
  await comeBack();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(reload).not.toHaveBeenCalled();
  expect(screen.queryByText(/New version/)).toBeNull();
});

test("a page brought back from memory reloads once, and says so if that didn't help", async () => {
  live = "/assets/index-new.js";
  open();
  await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  await comeBack();
  expect(reload).toHaveBeenCalledTimes(1);
  expect(await screen.findByText(/New version/)).toBeInTheDocument();
});

test("a page in use asks first", async () => {
  open();
  await comeBack();
  fireEvent.click(screen.getByText("Sync now"));
  live = "/assets/index-new.js";
  await comeBack();
  expect(reload).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText(/New version/));
  expect(reload).toHaveBeenCalledTimes(1);
});
