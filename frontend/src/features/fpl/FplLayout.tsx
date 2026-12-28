import { Outlet } from "react-router";
import { dateTime, relTime } from "@/shared/format";
import { LeagueTabs } from "@/shared/Layout";
import { useSquads } from "./useSquads";

const TABS: [string, string][] = [
  ["", "Overview"],
  ["players", "Players & FA"],
  ["starts", "Start chances"],
  ["teams", "Team watch"],
  ["fixtures", "Fixture ticker"],
  ["optimizer", "Optimizer"],
  ["rivals", "Rivals"],
  ["standings", "League"],
  ["trade", "Trade"],
];

export default function FplLayout() {
  const read = useSquads();
  const note = !read?.at
    ? undefined
    : read.answered
      ? `squads read from FPL ${relTime(read.at)}`
      : `FPL isn't answering, so the squads are from ${dateTime(read.at)}`;
  return (
    <div className="space-y-4">
      <LeagueTabs base="/fpl" tabs={TABS} note={note} />
      <Outlet />
    </div>
  );
}
