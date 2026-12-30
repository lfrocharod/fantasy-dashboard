import { Link } from "react-router";
import { Fragment, useState } from "react";
import { $api, type Api } from "@/api/client";
import { FDR_TEXT } from "@/shared/fdr";
import { dateTime, fmt, lastName, money, timeUntil } from "@/shared/format";
import { Checklist, EmptyState, Legend, PosBadge, QueryView, Section, StatCard, StatusDot } from "@/shared/ui";
import { Official } from "./Official";
import { CaptaincyCard } from "./CaptaincyCard";
import { LiveMatchday } from "./LiveMatchday";
import { PartsRow, PointsButton } from "./PointsParts";

export default function OverviewPage() {
  const q = $api.useQuery("get", "/api/ucl/overview", {}, {
    // while a matchday is in play, keep the live panel fresh
    refetchInterval: (query) => (query.state.data?.live?.state === "live" ? 60_000 : false),
  });
  return <QueryView query={q}>{(o) => <Overview o={o} />}</QueryView>;
}

function Overview({ o }: { o: Api["UclOverview"] }) {
  if (o.hasSquad && o.waiting && !o.cards) {
    return (
      <div className="space-y-8">
        {o.live && <LiveMatchday live={o.live} history={o.liveHistory} />}
        <EmptyState title="The next round isn't known yet" hint={o.waiting} />
      </div>
    );
  }
  if (!o.hasSquad || !o.cards) {
    return (
      <EmptyState
        title={`No squad loaded for matchday ${o.matchday}`}
        hint={<>Enter it on the <Link to="/ucl/optimizer" className="text-[var(--accent)]">Optimizer</Link> page.</>}
      />
    );
  }
  const live = o.live;
  const c = o.cards;
  // A finished matchday's result stays up until the next one kicks off. By
  // then the cards, checklist and squad here are about the next matchday.
  const recap = live?.state === "finished" && live.matchday !== o.matchday;
  const inPlay = live && !recap ? live : null;
  const final = inPlay?.state === "finished";
  return (
    <div className="space-y-8">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-5">
        <StatCard label="Matchday" value={o.matchday} />
        <StatCard
          label={inPlay ? "Live" : "Deadline"}
          value={inPlay ? (final ? "✓ FT" : "🔴") : timeUntil(o.deadlineIso)}
          sub={inPlay ? `${inPlay.played}/${inPlay.starters} played` : undefined}
        />
        <StatCard
          label={inPlay ? (final ? "Final score" : "Proj. finish") : "Proj. total"}
          value={fmt(inPlay ? inPlay.projectedFinish : c.projTotal, 0)}
          sub={inPlay ? (final ? "all games finished" : `${fmt(inPlay.securedPoints, 0)} secured`) : c.withTransfers ? "after the suggested transfers" : "best XI + your captain"}
        />
        <StatCard label="Captain pick" value={lastName(c.captainPickName)} sub={`${fmt(c.captainPickXpts)} xPts`} />
        <StatCard label="Squad value" value={money(c.squadValue)} />
      </div>

      {live && <LiveMatchday live={live} history={o.liveHistory} />}
      {!inPlay && (
        <>
          {o.captaincy && <CaptaincyCard v={o.captaincy} />}
          <Section title="Pre-deadline checklist">
            <Checklist items={o.checklist} />
          </Section>
        </>
      )}

      <Section title="Your squad">
        <div className="card table-wrap">
          <SquadTable rows={o.squad} />
        </div>
        <Legend
          items={[
            ["Opp colour", "position-aware fixture difficulty (green easy … red hard): forwards weigh the opponent's defence, keepers their attack, defenders mostly clean-sheet risk plus some set-piece upside. (H) home, (A) away"],
            ["xPts", "expected points this matchday — tap them to see what they're made of"],
            ["xMin", "expected minutes"],
            ["P(start)", "chance of starting — 100%/0% once the official lineup is out"],
            ["Form", "UEFA points per game this season"],
            ["xGI90", "expected goal involvements per 90 (non-penalty xG + xA), domestic-league season"],
            ["🅲", "the captain to have, as in the Captaincy card"],
          ]}
        />
      </Section>

      {!inPlay && (
        <Section title={`Matchday ${o.fixturesMatchday} fixtures`}>
          {o.fixtures.length === 0 ? (
            <EmptyState title="No fixtures loaded for this matchday" />
          ) : (
            <div className="card table-wrap">
              <table className="dtable">
                <thead>
                  <tr>
                    <th>Kickoff</th>
                    <th>Home</th>
                    <th>Away</th>
                    <th className="num">Score</th>
                    <th className="hide-sm">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {o.fixtures.map((f) => {
                    const played = f.status === "finished" || f.status === "live";
                    return (
                      <tr key={f.matchId}>
                        <td>{f.kickoff ? dateTime(f.kickoff) : "TBD"}</td>
                        <td>{f.homeTeam}</td>
                        <td>{f.awayTeam}</td>
                        <td className="num font-semibold tabular-nums">{played ? `${f.homeGoals ?? 0}–${f.awayGoals ?? 0}` : "–"}</td>
                        <td className="hide-sm">{f.status}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      )}
    </div>
  );
}

function SquadTable({ rows }: { rows: Api["SquadTableRow"][] }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <table className="dtable">
      <thead>
        <tr>
          <th>Pos</th>
          <th>Player</th>
          <th className="hide-sm">Team</th>
          <th>Opp</th>
          <th className="num hide-sm">Price</th>
          <th className="num hide-sm">Form</th>
          <th className="num hide-sm">xGI90</th>
          <th className="num">P(start)</th>
          <th className="num hide-sm">xMin</th>
          <th className="num">xPts</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const opp = r.opponent;
          const pct = r.startPct != null ? Math.round(r.startPct * 100) : null;
          return (
            <Fragment key={r.playerId}>
              <tr>
                <td>
                  <PosBadge position={r.position} />
                </td>
                <td>
                  {r.name} <StatusDot code={r.statusCode} detail={r.statusDetail} />
                </td>
                <td className="hide-sm">{r.teamName}</td>
                <td
                  className="font-medium"
                  style={{ color: opp ? FDR_TEXT[opp.fdr.pos] : "var(--muted)" }}
                  title={opp ? `${r.position} difficulty ${opp.fdr.pos}/5 — goals/assists ${opp.fdr.att}/5, clean sheet ${opp.fdr.def}/5` : "no fixture"}
                >
                  {opp ? `${opp.name} (${opp.home ? "H" : "A"})` : "–"}
                </td>
                <td className="num hide-sm">{fmt(r.price)}</td>
                <td className="num hide-sm">{fmt(r.uefaForm)}</td>
                <td className="num hide-sm text-[var(--muted)]">{fmt(r.xgi90, 2)}</td>
                <td className="num">
                  {pct != null ? `${pct}%` : "–"}
                  <Official says={r.confirmed} />
                </td>
                <td className="num hide-sm">{fmt(r.expMinutes, 0)}</td>
                <td className="num font-semibold">
                  <PointsButton p={r} open={open === r.playerId} onToggle={setOpen} />
                </td>
                <td>{r.recommendedCaptain ? "🅲" : r.isCaptain ? "(c)" : ""}</td>
              </tr>
              {open === r.playerId && <PartsRow p={r} columns={11} />}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}
