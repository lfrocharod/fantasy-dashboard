import { Outlet, useLocation } from "react-router";
import { LeagueTabs } from "@/shared/Layout";
import { draftSeason } from "./draftBoard";

const TABS: [string, string][] = [
  ["", "Overview"],
  ["players", "Players & FA"],
  ["teams", "Team watch"],
  ["fixtures", "Fixture ticker"],
  ["optimizer", "Optimizer"],
  ["rivals", "Rivals"],
  ["standings", "League"],
  ["trade", "Trade"],
];
const DRAFT: [string, string] = ["draft", "Draft board"];

export default function NflLayout() {
  const { pathname } = useLocation();
  const drafting = draftSeason(new Date()) || pathname.endsWith("/draft");
  return (
    <div className="space-y-4">
      <LeagueTabs base="/nfl" tabs={drafting ? [...TABS, DRAFT] : TABS} />
      <Outlet />
    </div>
  );
}
