import { useState } from "react";
import { $api, type Api } from "@/api/client";
import { FDR_BG } from "@/shared/fdr";
import { dateTime, fmt, timeUntil } from "@/shared/format";
import { EmptyState, Legend, PosBadge, QueryView, SubHeading, Toggle } from "@/shared/ui";
import { Flags, News, type Player } from "./common";
import { Lineup } from "./Lineup";

const POS = ["ALL", "GKP", "DEF", "MID", "FWD"] as const;
type Pos = (typeof POS)[number];

export default function FplOptimizerPage() {
  const q = $api.useQuery("get", "/api/fpl/optimizer");
  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Optimizer</h1>
      <QueryView query={q}>{(d) => <Optimizer d={d} />}</QueryView>
    </div>
  );
}

function Optimizer({ d }: { d: Api["FplOptimizerResponse"] }) {
  const [mode, setMode] = useState<"squad" | "targets">("squad");
  const [pos, setPos] = useState<Pos>("ALL");
  if (d.gws.length === 0) return <EmptyState title="No projections yet" hint="Waiting for the first FPL sync." />;
  const rows = mode === "squad" ? d.squad : (d.targets[pos] ?? []);
  const away = rows.filter((p) => p.returnNote);
  return (
    <>
      <WaiverPlan plan={d.waivers} weeks={d.gws.length} />

      {d.lineup && <LineupToSet now={d.lineup} after={d.lineupAfter} closed={closed(d.waivers)} />}

      <section className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <SubHeading>Rotation planner</SubHeading>
          <div className="ml-auto">
            <Toggle value={mode} options={[["squad", "My squad"], ["targets", "Free-agent targets"]] as const} onChange={setMode} />
          </div>
        </div>
        {mode === "targets" && <Toggle value={pos} options={POS} onChange={setPos} />}
        <div className="card table-wrap">
          <table className="dtable dtable-tight text-xs">
            <thead>
              <tr>
                <th className="sticky left-0 bg-[var(--surface)]">Player</th>
                {d.gws.map((g) => (
                  <th key={g} className="num">GW{g}</th>
                ))}
                <th className="num">Σ{d.gws.length}</th>
                <th className="num hide-sm">CS%</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <MatrixRow key={p.extId} p={p} />
              ))}
            </tbody>
            {mode === "squad" && d.bestXiTotals.length > 0 && (
              <tfoot>
                <tr className="border-t border-[var(--border)] font-semibold">
                  <td className="sticky left-0 bg-[var(--surface)]">Best XI total</td>
                  {d.bestXiTotals.map((t, i) => (
                    <td key={d.gws[i]} className="num">{fmt(t, 0)}</td>
                  ))}
                  <td className="num">{fmt(d.bestXiHorizon, 0)}</td>
                  <td className="hide-sm" />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
        {away.length > 0 && (
          <ul className="space-y-0.5 text-xs">
            {away.map((p) => (
              <li key={p.extId}>
                <b>{p.name}</b>: {p.returnNote}
              </li>
            ))}
          </ul>
        )}
        <p className="text-xs text-[var(--muted)]">
          <b>Cell colour = fixture difficulty</b> (green easy → red hard); the number is that player's projected
          points. Σ is the sum over the shown gameweeks. The footer is your best legal XI total per GW (starters only,
          no captaincy in draft) — watch it for the weeks a waiver or trade buys you the most.
        </p>
      </section>

      {d.stash.length > 0 && (
        <section className="space-y-2">
          <SubHeading>Stash &amp; wait (injured, but worth a roster spot)</SubHeading>
          <div className="card table-wrap">
            <table className="dtable">
              <thead>
                <tr>
                  <th>Player</th>
                  <th className="hide-sm">News</th>
                  <th className="num">When fit</th>
                  <th className="num hide-sm">Total pts</th>
                </tr>
              </thead>
              <tbody>
                {d.stash.map((p) => (
                  <tr key={p.extId}>
                    <td className="font-medium">
                      {p.name} <span className="text-[var(--muted)]">{p.team}</span>
                      <div className="whitespace-normal text-xs font-normal text-[var(--muted)] sm:hidden">
                        <News p={p} />
                      </div>
                    </td>
                    <td className="hide-sm text-xs text-[var(--muted)]">
                      <News p={p} />
                    </td>
                    <td className="num font-semibold">{fmt(p.fitNext)}</td>
                    <td className="num hide-sm">{p.totalPoints}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <Legend
        items={[
          ["Matrix cell", "colour = fixture difficulty (green easy … red hard); number = projected points"],
          ["Σ", "sum of projected points over the shown gameweeks"],
          ["injured*", "FPL gives no return date, so when he's back is our assumption: six weeks, or the season for an Achilles or ACL injury"],
          ["CS%", "clean-sheet probability (opponent attack vs your team's defence)"],
          ["When fit", "projected next-GW output once the injury clears"],
        ]}
      />
    </>
  );
}

const closed = (plan: Api["WaiverPlan"]) => plan.closesAt != null && new Date(plan.closesAt) <= new Date();

/** The lineup to set with your squad, or with the pickups above in it. */
function LineupToSet({ now, after, closed }: { now: Api["FplLineup"]; after: Api["FplLineup"] | null; closed: boolean }) {
  const [which, setWhich] = useState<"now" | "after">("now");
  const lineup = (which === "after" && after) || now;
  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <SubHeading>
          Lineup for GW{lineup.gw || "?"} ({lineup.formation})
        </SubHeading>
        {after && (
          <div className="ml-auto">
            <Toggle value={which} onChange={setWhich}
              options={[["now", "Your squad"], ["after", closed ? "With the pickups" : "If claim 1 works"]] as const} />
          </div>
        )}
      </div>
      <p className="text-sm">
        <b>{fmt(lineup.points)}</b> projected points, automatic subs included
        {after && which === "after" && `, against ${fmt(now.points)} with the squad you have`}.
      </p>
      <Lineup lineup={lineup} />
    </section>
  );
}

function WaiverPlan({ plan, weeks }: { plan: Api["WaiverPlan"]; weeks: number }) {
  const over = closed(plan);
  return (
    <section className="space-y-2">
      <SubHeading>
        {over ? "Free agents" : "Waiver plan"}
        {plan.gw != null && ` for GW${plan.gw}`}
      </SubHeading>
      {plan.closesAt != null && (
        <p className="text-sm">
          {!over ? (
            <>
              Claims close <b>{dateTime(plan.closesAt)}</b> (in {timeUntil(plan.closesAt)}).
              {plan.place != null && (
                <>
                  {" "}
                  You pick <b>{plan.place}</b> of {plan.managers}.
                </>
              )}
            </>
          ) : (
            <>
              Claims are closed. Free agents are first come, first served until <b>{dateTime(plan.deadline)}</b>.
            </>
          )}
        </p>
      )}
      {plan.claims.length === 0 ? (
        <p className="text-sm text-[var(--muted)]">No free agent clearly improves your best XI next gameweek. Keep your squad.</p>
      ) : (
        <ol className="card divide-y divide-[var(--border)]">
          {plan.claims.map((c, i) => {
            // an earlier claim that drops the same player: if it goes through, FPL skips this one
            const same = plan.claims.findIndex((x) => x.out.extId === c.out.extId);
            return (
              <li key={c.in.extId} className="flex items-center gap-3 px-3 py-2 text-sm">
                <b className="w-4 text-[var(--muted)]">{i + 1}</b>
                <PosBadge position={c.in.pos} small />
                <div className="min-w-0 flex-1">
                  <div>
                    <span className="font-medium">{c.in.name}</span>{" "}
                    <span className="text-[var(--muted)]">
                      {c.in.team} · {c.in.nextOpp}
                    </span>
                  </div>
                  <div className="text-xs text-[var(--muted)]">
                    drop {c.out.name} · {c.gainAll > 0 ? "+" : ""}
                    {fmt(c.gainAll, 0)} over {weeks} gameweeks
                    {same < i && (over ? ` · if ${plan.claims[same].in.name} is gone` : ` · backup if claim ${same + 1} fails`)}
                  </div>
                </div>
                <span className="font-semibold text-[var(--good)]">+{fmt(c.gain)}</span>
              </li>
            );
          })}
        </ol>
      )}
      <p className="text-xs text-[var(--muted)]">
        {over ? "You can add them on FPL right away." : "Enter them on FPL in this order."} The points are what each
        adds to your best XI next gameweek; from the second on, that assumes{" "}
        {over ? "you made the first swap" : "claim 1 worked, except for backups"}. When two are about level, the one
        that adds more later goes first.
      </p>
      {plan.later && (
        <p className="text-sm">
          Better for later: <b>{plan.later.in.name}</b> for {plan.later.out.name}, +{fmt(plan.later.gainAll, 0)} over{" "}
          {weeks} gameweeks but only {plan.later.gain > 0 ? "+" : ""}
          {fmt(plan.later.gain)} in the next one.
        </p>
      )}
    </section>
  );
}

function MatrixRow({ p }: { p: Player }) {
  return (
    <tr>
      <td className="sticky left-0 whitespace-nowrap bg-[var(--surface)] font-medium">
        <span className="mr-1">
          <PosBadge position={p.pos} small />
        </span>
        {p.name}
        <Flags p={p} />
      </td>
      {p.gws.map((g) => (
        <td key={g.gw} className="num" style={{ background: g.opp ? (FDR_BG[g.fdr] ?? "transparent") : "transparent" }}
          title={g.opp ? `${g.opp} · difficulty ${g.fdr}/5 · proj ${fmt(g.xpts)}` : "no fixture"}>
          <div className="font-semibold">{g.opp ? fmt(g.xpts) : "–"}</div>
          <div className="text-[9px] text-[var(--muted)]">{g.opp.replace(/ \(/g, "(")}</div>
        </td>
      ))}
      <td className="num font-semibold">{fmt(p.horizon, 0)}</td>
      <td className="num hide-sm">{p.pos === "FWD" ? "–" : Math.round(p.csProb * 100)}</td>
    </tr>
  );
}
