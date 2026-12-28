import { $api, type Api } from "@/api/client";
import { FDR_BG } from "@/shared/fdr";
import { fmt } from "@/shared/format";
import { EmptyState, Fold, Legend, PosBadge, QueryView } from "@/shared/ui";
import { duties, News, startPct } from "./common";

export default function FplTeamsPage() {
  const q = $api.useQuery("get", "/api/fpl/teams");
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold">Team watch</h1>
      <QueryView query={q}>{(d) => <Clubs clubs={d.clubs} />}</QueryView>
    </div>
  );
}

function GwChip({ c }: { c: Api["ClubDossier"]["fixtures"][number] }) {
  return (
    <span className="rounded px-2 py-1 text-xs" style={{ background: c.fdr ? FDR_BG[c.fdr] : undefined }}>
      GW{c.gw} {c.home == null ? "" : c.home ? "v" : "@"} {c.opp}
    </span>
  );
}

const names = (ps: Api["FplPlayer"][] | undefined) => (ps ?? []).map((p) => p.name).join(", ");

function Clubs({ clubs }: { clubs: Api["ClubDossier"][] }) {
  if (clubs.length === 0) return <EmptyState title="No clubs yet" hint="Waiting for the first FPL sync." />;
  return (
    <div className="space-y-2">
      <p className="text-sm text-[var(--muted)]">
        Tap a club to open its card. Easiest fixture run first: the probable XI (by modelled start-probability),
        set-piece takers, injury doubts, and the highest-value players. Read it to make your own calls.
      </p>
      {clubs.map((d) => (
        <Fold
          key={d.team}
          title={d.team}
          right={
            <>
              <span className="text-xs text-[var(--muted)]">avg FDR {fmt(d.avgFdr, 1)}</span>
              {d.fixtures[0] && <GwChip c={d.fixtures[0]} />}
            </>
          }
        >
          <>
            <div className="flex flex-wrap gap-1">
              {d.fixtures.map((c) => (
                <GwChip key={c.gw} c={c} />
              ))}
            </div>
            <div className="grid gap-3 text-sm sm:grid-cols-2">
              <div>
                <div className="text-xs font-semibold text-[var(--muted)]">SET PIECES</div>
                <div>PK: {names(d.setPieces.pk) || <span className="text-[var(--muted)]">unknown</span>}</div>
                {!!d.setPieces.fk?.length && <div>FK: {names(d.setPieces.fk)}</div>}
                {!!d.setPieces.ck?.length && <div>CK: {names(d.setPieces.ck)}</div>}
              </div>
              <div>
                <div className="text-xs font-semibold text-[var(--muted)]">DOUBTS / OUT</div>
                {d.doubts.length ? (
                  d.doubts.slice(0, 6).map((p) => (
                    <div key={p.extId}>
                      {p.name} <span className="text-[var(--muted)]">
                        <News p={p} />
                      </span>
                    </div>
                  ))
                ) : (
                  <div className="text-[var(--muted)]">none flagged</div>
                )}
              </div>
            </div>
            <div className="table-wrap">
              <table className="dtable">
                <thead>
                  <tr>
                    <th>Pos</th>
                    <th>Probable XI</th>
                    <th className="num">Start%</th>
                    <th className="num">ROS/GW</th>
                    <th className="num hide-sm">Form</th>
                  </tr>
                </thead>
                <tbody>
                  {d.probableXi.map((p) => (
                    <tr key={p.extId}>
                      <td>
                        <PosBadge position={p.pos} small />
                      </td>
                      <td className="font-medium">
                        {p.name}
                        {p.setPiece && <span className="ml-1 text-[10px] font-semibold text-[var(--accent)]">{duties(p.setPiece)}</span>}
                      </td>
                      <td className="num">{startPct(p.pStart)}</td>
                      <td className="num font-semibold">{fmt(p.rosPpg)}</td>
                      <td className="num hide-sm">{fmt(p.form)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {d.bench.length > 0 && (
              <div className="text-xs text-[var(--muted)]">
                <span className="font-semibold text-[var(--text)]">Also in the pool: </span>
                {d.bench.map((p) => `${p.name} (${p.pos}${p.pStart ? `, ${Math.round(p.pStart * 100)}%` : ""})`).join(", ")}
              </div>
            )}
          </>
        </Fold>
      ))}
      <Legend
        items={[
          ["Start%", "modelled chance of starting the next match"],
          ["ROS/GW", "projected draft points per gameweek, rest of season"],
          ["PK / FK / CK", "first in line for penalties, free kicks and corners, going by FPL's own list"],
        ]}
      />
    </div>
  );
}
