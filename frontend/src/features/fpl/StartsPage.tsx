import { $api, type Api } from "@/api/client";
import { EmptyState, QueryView, Section } from "@/shared/ui";
import type { Player } from "./common";
import { BandKey, Reason } from "./ClubLineup";
import { StartRecord } from "./StartRecord";

export default function FplStartsPage() {
  const q = $api.useQuery("get", "/api/fpl/starts");
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold">Start chances</h1>
      <QueryView query={q}>{(d) => <Starts d={d} />}</QueryView>
    </div>
  );
}

function List({ players, none, mine }: { players: Player[]; none: string; mine?: Set<string> }) {
  if (players.length === 0) return <p className="text-sm text-[var(--muted)]">{none}</p>;
  return (
    <ul className="card divide-y divide-[var(--border)] px-3 py-1">
      {players.map((p) => (
        <Reason key={p.extId} p={p} mine={mine?.has(p.extId)} team />
      ))}
    </ul>
  );
}

function Starts({ d }: { d: Api["FplStartsResponse"] }) {
  if (d.squad.length + d.free.length === 0)
    return <EmptyState title="No players yet" hint="Waiting for the first FPL sync." />;
  const mine = new Set(d.squad.map((p) => p.extId));
  const later = "This fills in once two gameweeks have been kept.";
  return (
    <>
      <p className="text-sm text-[var(--muted)]">
        How likely each player is to start{d.gw ? ` in gameweek ${d.gw}` : ""}, and why. The clubs' whole lineups are
        under Team watch.
      </p>
      <BandKey />
      <Section title="Your squad">
        <List players={d.squad} none="No squad yet." />
      </Section>
      <Section title="Free agents likely to start">
        <List players={d.free} mine={mine} none="None above 85%." />
      </Section>
      <Section title="Up since last gameweek">
        <List players={d.risers} mine={mine} none={d.compared ? "Nobody by 10 points or more." : later} />
      </Section>
      <Section title="Down since last gameweek">
        <List players={d.fallers} mine={mine} none={d.compared ? "Nobody by 10 points or more." : later} />
      </Section>
      <StartRecord />
    </>
  );
}
