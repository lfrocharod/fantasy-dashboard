import { $api, type Api } from "@/api/client";
import { FDR_BG } from "@/shared/fdr";
import { fmt, relTime } from "@/shared/format";
import { EmptyState, Fold, QueryView } from "@/shared/ui";
import { News } from "./common";
import { BandKey, Pitch, Reason, shapesText } from "./ClubLineup";

export default function FplTeamsPage() {
  const q = $api.useQuery("get", "/api/fpl/teams");
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold">Team watch</h1>
      <QueryView query={q}>{(d) => <Clubs clubs={d.clubs} mine={new Set(d.myIds)} />}</QueryView>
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

function Clubs({ clubs, mine }: { clubs: Api["ClubDossier"][]; mine: Set<string> }) {
  if (clubs.length === 0) return <EmptyState title="No clubs yet" hint="Waiting for the first FPL sync." />;
  return (
    <div className="space-y-2">
      <p className="text-sm text-[var(--muted)]">
        Tap a club to open its card. Easiest fixture run first: the likely lineup with each player's chance
        of starting, who else might, set-piece takers and injury doubts.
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
            {d.probableXi.length > 0 && (
              <>
                <div className="text-center text-sm">
                  <span className="font-semibold">{d.formation || shapesText(d.shapes)}</span>
                  {d.formation && (
                    <div className="text-xs text-[var(--muted)]">in FPL&apos;s positions: {shapesText(d.shapes)}</div>
                  )}
                </div>
                <Pitch xi={d.probableXi} rows={d.pitch} mine={mine} />
                <BandKey />
              </>
            )}
            {d.others.length > 0 && (
              <div>
                <div className="text-xs font-semibold text-[var(--muted)]">NOTABLE OTHERS</div>
                <ul className="divide-y divide-[var(--border)]">
                  {d.others.map((p) => (
                    <Reason key={p.extId} p={p} mine={mine.has(p.extId)} />
                  ))}
                </ul>
              </div>
            )}
            {d.probableXi.length > 0 && (
              <details className="text-sm">
                <summary className="cursor-pointer select-none text-xs font-semibold">Why each starter</summary>
                <ul className="divide-y divide-[var(--border)]">
                  {d.probableXi.map((p) => (
                    <Reason key={p.extId} p={p} mine={mine.has(p.extId)} />
                  ))}
                </ul>
              </details>
            )}
            {d.news.length > 0 && (
              <div className="text-sm">
                <div className="text-xs font-semibold text-[var(--muted)]">TEAM NEWS</div>
                <ul>
                  {d.news.map((a) => (
                    <li key={a.url} className="py-0.5">
                      <a href={a.url} target="_blank" rel="noopener noreferrer" className="hover:underline">
                        {a.title}
                      </a>{" "}
                      <span className="whitespace-nowrap text-xs text-[var(--muted)]">
                        {a.site}, {relTime(a.at)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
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
          </>
        </Fold>
      ))}
      <p className="text-xs text-[var(--muted)]">
        Shapes come from who started the last five gameweeks, counted by FPL's positions, so a wing-back is a defender
        and most wingers are midfielders. A name on white is in your squad. PK, FK and CK mark the first in line for
        penalties, free kicks and corners, going by FPL's own list.
      </p>
    </div>
  );
}
