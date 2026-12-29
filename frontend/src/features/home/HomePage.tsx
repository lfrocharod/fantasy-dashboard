import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { $api, fetchClient, type Api } from "@/api/client";
import { useSquads } from "@/features/fpl/useSquads";
import { fmt, lastName, relTime, timeUntil } from "@/shared/format";
import { EmptyState, Pill, QueryView, Section } from "@/shared/ui";

export default function HomePage() {
  useSquads(); // someone you've just added on FPL counts here too
  const q = $api.useQuery("get", "/api/home");
  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Command centre</h1>
      <QueryView query={q}>{(sum) => <Home sum={sum} />}</QueryView>
    </div>
  );
}

function Home({ sum }: { sum: Api["HomeSummary"] }) {
  // The demo's dataset is frozen on purpose, so "data 60d ago" is noise there.
  const session = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 });
  const demo = session.data?.demo ?? false;
  const anyActive = sum.ucl.active || sum.fpl.active || sum.nfl.active || sum.nba.active;
  const { ucl, fpl, nfl, nba } = sum;
  const over = new Map(sum.freshness.filter((f) => f.season !== "active").map((f) => [f.league, f.byHand ? "paused" : "season over"]));
  return (
    <>
      {sum.alerts.length > 0 && (
        <div className="card divide-y divide-[var(--border)]">
          {sum.alerts.map((a, i) => (
            <Link
              key={i}
              to={a.href}
              className="flex items-center gap-3 px-3 py-2.5 text-sm transition-colors hover:bg-[var(--surface-2)]"
            >
              <Pill tone={a.tone}>{a.league}</Pill>
              <span className="flex-1">{a.text}</span>
              <span className="text-[var(--muted)]">→</span>
            </Link>
          ))}
        </div>
      )}

      {!anyActive && (
        <EmptyState
          title="No league connected yet"
          hint={
            <>
              Set up a league in <Link to="/settings" className="text-[var(--accent)]">Settings</Link>, then let
              the scheduled sync run.
            </>
          }
        />
      )}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <LeagueCard
          to="/ucl"
          title="Champions League"
          active={ucl.active}
          over={over.get("UCL")}
          rows={
            ucl.live?.state === "finished"
              ? [
                  ["Matchday", `${ucl.live.matchday} · FT`],
                  ["Final score", fmt(ucl.live.secured, 0)],
                  ["Played", `${ucl.live.played}/${ucl.live.starters}`],
                  [`MD${ucl.matchday} deadline`, timeUntil(ucl.deadlineIso)],
                  ["Mini-league", ucl.rank ? `#${ucl.rank} of ${ucl.leagueSize}` : "after MD1"],
                ]
              : ucl.live
              ? [
                  ["Matchday", `${ucl.live.matchday} · LIVE`],
                  ["Secured", fmt(ucl.live.secured, 0)],
                  ["Proj. finish", fmt(ucl.live.projectedFinish, 0)],
                  ["Played", `${ucl.live.played}/${ucl.live.starters}`],
                  ["Mini-league", ucl.rank ? `#${ucl.rank} of ${ucl.leagueSize}` : "after MD1"],
                ]
              : [
                  ["Matchday", String(ucl.matchday || "–")],
                  ["Deadline", timeUntil(ucl.deadlineIso)],
                  ["Proj. XI + captain", String(ucl.projected)],
                  ["Captain", ucl.captain ? lastName(ucl.captain) : "–"],
                  ["Mini-league", ucl.rank ? `#${ucl.rank} of ${ucl.leagueSize}` : "after MD1"],
                ]
          }
          foot={!demo && ucl.ingestAt ? `data ${relTime(ucl.ingestAt)} · ${ucl.ingestOk ? "ok" : "last run failed"}` : undefined}
        />
        <LeagueCard
          to="/fpl"
          title="FPL Draft"
          active={fpl.active}
          over={over.get("FPL")}
          rows={[
            ["Gameweek", fpl.gw ? String(fpl.gw) : "–"],
            ...(fpl.live
              ? [[
                  fpl.live.state === "finished" ? `GW${fpl.live.gw} final` : "Live GW pts",
                  `${fmt(fpl.live.secured, 0)} (${fpl.live.played}/${fpl.live.starters} played)`,
                ] as [string, string]]
              : []),
            ["Best XI proj", String(fpl.xiProj)],
            ["League rank", fpl.rank ? `#${fpl.rank}` : "–"],
            ["Injured in squad", fpl.injured ? String(fpl.injured) : "none"],
            ["Top waiver", claimText(fpl.topClaim)],
          ]}
        />
        <LeagueCard
          to="/nfl"
          title="NFL"
          active={nfl.active}
          over={over.get("NFL")}
          rows={[
            ["Week", nfl.active && nfl.seasonOver ? "season over" : nfl.week ? String(nfl.week) : "–"],
            nfl.live
              ? [
                  nfl.live.final ? "Final" : "Live",
                  `${fmt(nfl.live.mine, 0)}–${fmt(nfl.live.opp, 0)} vs ${nfl.oppName ?? "opp"}`,
                ]
              : ["This week", nfl.oppName ? `${nfl.myProj} vs ${nfl.oppName} ${nfl.oppProj ?? ""}` : String(nfl.myProj)],
            ["Win prob", nfl.winPct != null ? `${nfl.winPct}%` : "–"],
            ["Lineup issues", nfl.lineupIssues ? String(nfl.lineupIssues) : "none"],
            ["Top waiver", claimText(nfl.topClaim)],
          ]}
        />
        <LeagueCard
          to="/nba"
          title="NBA"
          active={nba.active}
          over={over.get("NBA")}
          rows={[
            ["Matchup", nba.period ? `${nba.period} · ${nba.daysLeft} days left` : "–"],
            nba.live
              ? ["Score", `${fmt(nba.live.mine, 0)}–${fmt(nba.live.opp, 0)} vs ${nba.oppName ?? "opp"}`]
              : ["Projected", nba.oppName ? `${nba.myProj} vs ${nba.oppName} ${nba.oppProj ?? ""}` : String(nba.myProj)],
            ["Win prob", nba.winPct != null ? `${nba.winPct}%` : "–"],
            ["Next game day", nba.tonight ? `${nba.tonight} to start` : "lineup set"],
            ["Pickup today", nba.pickup ? `${nba.pickup.name} (+${nba.pickup.gain})` : "—"],
          ]}
        />
      </div>

      {!demo && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-[var(--muted)]">
          {sum.freshness.map((f) => (
            <span key={f.league} className="flex items-center gap-2">
              <span className="whitespace-nowrap" style={f.stale ? { color: "var(--warn)" } : undefined}>
                {over.has(f.league) ? `${f.league} ${over.get(f.league)}` : `${f.league} data ${relTime(f.updatedAt)}`}
                {f.stale ? " ⚠" : ""}
              </span>
              {f.updatedAt && !over.has(f.league) && f.league !== "UCL" && session.data?.demo === false && <SyncButton league={f.league} />}
            </span>
          ))}
        </div>
      )}

      <Section title="Jump to">
        <div className="flex flex-wrap gap-2 text-sm">
          {[
            ["/ucl/optimizer", "CL optimizer"],
            ["/ucl/rivals", "CL rivals"],
            ["/fpl/optimizer", "FPL optimizer"],
            ["/fpl/trade", "FPL trade lab"],
            ["/nfl/optimizer", "NFL optimizer"],
            ["/nfl/players", "NFL free agents"],
            ["/nfl/standings", "NFL league"],
            ["/nba/lineup", "NBA lineups"],
            ["/nba/players", "NBA streams"],
          ].map(([to, label]) => (
            <Link key={to} to={to} className="btn">
              {label}
            </Link>
          ))}
        </div>
      </Section>
    </>
  );
}

const SYNC_SAYS = { synced: "Updated", fresh: "Already up to date", failed: "Didn't work, try later" };

/** Updates one league now. The Champions League still syncs from the home machine only. */
export function SyncButton({ league }: { league: Exclude<Api["Freshness"]["league"], "UCL"> }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  async function sync() {
    setBusy(true);
    setMsg(null);
    let result: keyof typeof SYNC_SAYS = "failed";
    try {
      const { data } = await fetchClient.POST("/api/sync/{league}", {
        params: { path: { league: league.toLowerCase() as "fpl" | "nfl" | "nba" } },
      });
      if (data) result = data.result;
    } catch {
      // no answer: it says so below
    }
    setBusy(false);
    setMsg(SYNC_SAYS[result]);
    if (result !== "failed") void qc.invalidateQueries();
  }

  return (
    <>
      <button type="button" className="btn shrink-0 whitespace-nowrap" disabled={busy} onClick={sync} aria-label={`Sync ${league} now`}>
        {busy ? "Syncing…" : "Sync now"}
      </button>
      <span role="status">{msg}</span>
    </>
  );
}

const claimText = (c: Api["Claim"] | null) => (c ? `${c.name} for ${c.drop} (+${c.gain})` : "none worth it");

function LeagueCard({
  to,
  title,
  active,
  over,
  rows,
  foot,
}: {
  to: string;
  title: string;
  active: boolean;
  over: string | undefined;
  rows: [string, string][];
  foot?: string;
}) {
  return (
    <Link to={to} className="card block p-4 transition-colors hover:border-[var(--accent)]">
      <div className="mb-2 flex items-center justify-between">
        <span className="font-semibold">{title}</span>
        {over ? <Pill tone="muted">{over}</Pill> : active ? <Pill tone="good">connected</Pill> : <Pill tone="muted">not set up</Pill>}
      </div>
      <dl className="space-y-1 text-sm">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3">
            <dt className="text-[var(--muted)]">{k}</dt>
            <dd className="text-right font-medium tabular-nums">{v}</dd>
          </div>
        ))}
      </dl>
      {foot && <div className="mt-2 text-xs text-[var(--muted)]">{foot}</div>}
    </Link>
  );
}
