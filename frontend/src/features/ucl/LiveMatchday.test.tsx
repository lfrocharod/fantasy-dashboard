import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { Api } from "@/api/client";
import { LiveMatchday } from "./LiveMatchday";

afterEach(cleanup);

const evening = {
  matchday: 7, generatedAt: "", state: "live", starters: 11, played: 7, toPlay: 4, securedPoints: 40,
  projectedFinish: 58, preMatchProjection: 60, benchSlots: 4, inPlayOpen: true, maxManualSubs: 4, inPlaySubs: 0,
  autoSubsOff: false, changesBy: "2027-01-20T17:45:00Z", changesGain: 0, autoSubsWorth: 1.2, fixtures: [], squad: [],
  autoSubs: [], manualSubs: [], captain: null,
} as Api["LiveState"];

it("names the swaps between match days, with what they cost", () => {
  render(
    <LiveMatchday history={[]} live={{
      ...evening, changesGain: 2.8,
      manualSubs: [{
        outName: "Early", outPos: "MID", outActual: 1, outXpts: 1, inName: "Later", inPos: "MID", inXpts: 5, gain: 4,
        reason: null,
      }],
    }} />,
  );
  expect(screen.getByText(/Worth changing before/)).toHaveTextContent("+2.8 in all");
  expect(screen.getByText("Early").parentElement).toHaveTextContent("Early (MID, 1 pts) off, Later (MID, 5.0 expected) on +4.0");
  expect(screen.getByText(/nothing can be undone/)).toHaveTextContent("worth about 1.2 to you");
});

it("says to leave the team alone when nothing adds enough", () => {
  render(<LiveMatchday history={[]} live={evening} />);
  expect(screen.getByText(/Leave your team as it is/)).toBeInTheDocument();
  expect(screen.queryByText(/nothing can be undone/)).toBeNull();
});

it("says nothing about it while a match day is on", () => {
  render(<LiveMatchday history={[]} live={{ ...evening, changesBy: null }} />);
  expect(screen.queryByText(/Leave your team as it is|Worth changing/)).toBeNull();
});
