import { Outlet } from "react-router";
import { $api } from "@/api/client";
import { LeagueTabs } from "@/shared/Layout";

const TABS: [string, string][] = [
  ["", "Overview"],
  ["players", "Players & FA"],
  ["teams", "Team watch"],
  ["fixtures", "Fixture ticker"],
  ["optimizer", "Optimizer"],
  ["rivals", "Rivals"],
  ["standings", "League"],
  ["trade", "Trade"],
  ["draft", "Draft board"],
];

export default function NflLayout() {
  const { data } = $api.useQuery("get", "/api/nfl/overview");
  return (
    <div className="space-y-4">
      <LeagueTabs base="/nfl" tabs={TABS} />
      {data?.hasRoster && data.seasonOver && (
        <div className="card p-3 text-sm">
          <b>Season over.</b> The final has been played, so there are no more weeks to plan for.
        </div>
      )}
      <Outlet />
    </div>
  );
}
