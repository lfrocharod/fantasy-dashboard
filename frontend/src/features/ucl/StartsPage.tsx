import { $api, type Api } from "@/api/client";
import { BandKey, StartChance } from "@/features/fpl/ClubLineup";
import { fmt } from "@/shared/format";
import { EmptyState, PosBadge, QueryView, Section } from "@/shared/ui";

type Row = Api["PlayerRow"];

export default function UclStartsPage() {
  const q = $api.useQuery("get", "/api/ucl/starts");
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold">Start chances</h1>
      <QueryView query={q}>{(d) => <Starts d={d} />}</QueryView>
    </div>
  );
}

function List({ players }: { players: Row[] }) {
  return (
    <ul className="card divide-y divide-[var(--border)] px-3 py-1">
      {players.map((p) => (
        <li key={p.playerId} className="flex items-start gap-2 py-1.5">
          <StartChance p={p.startPct ?? 0} />
          <div className="min-w-0 flex-1 text-sm">
            <div className="flex flex-wrap items-center gap-x-2">
              <span className="font-medium">{p.name}</span>
              <PosBadge position={p.position} small />
              <span className="text-xs text-[var(--muted)]">{p.teamName}</span>
            </div>
            <div className="text-xs text-[var(--muted)]">{p.startWhy}</div>
          </div>
          <span className="text-xs tabular-nums text-[var(--muted)]">{fmt(p.xpts)} pts</span>
        </li>
      ))}
    </ul>
  );
}

function Starts({ d }: { d: Api["UclStartsResponse"] }) {
  if (d.squad.length + d.doubts.length === 0)
    return <EmptyState title="No players yet" hint="Waiting for the first Champions League sync." />;
  const xi = d.squad.filter((p) => p.isStarter);
  const bench = d.squad.filter((p) => !p.isStarter);
  return (
    <>
      <p className="text-sm text-[var(--muted)]">
        How likely each player is to start on matchday {d.matchday}, and why, with his projected points. The clubs'
        whole lineups are under Team watch.
      </p>
      <BandKey />
      {xi.length > 0 && (
        <Section title="Your lineup">
          <List players={xi} />
        </Section>
      )}
      {bench.length > 0 && (
        <Section title="Your bench">
          <List players={bench} />
        </Section>
      )}
      {d.squad.length === 0 && <p className="text-sm text-[var(--muted)]">No squad yet.</p>}
      <Section title="Popular players who may not start">
        {d.doubts.length > 0 ? (
          <List players={d.doubts} />
        ) : (
          <p className="text-sm text-[var(--muted)]">None of the 60 most picked is under 65%.</p>
        )}
      </Section>
    </>
  );
}
