import type { Api } from "@/api/client";
import { fmt } from "@/shared/format";
import { SubHeading } from "@/shared/ui";
import { Who, dayLabel } from "./common";

/** Every pickup worth making this matchup, each on its day. */
export function PickupPlan({ plan, winPct }: { plan: Api["NbaPickupPlan"]; winPct: number | null }) {
  const n = plan.moves.length;
  return (
    <section className="space-y-2">
      <SubHeading>Pickup plan for this matchup</SubHeading>
      <p className="text-sm">
        {n === 1 ? "One pickup takes" : `${n} pickups take`} you from {fmt(plan.before, 0)} to{" "}
        <strong>{fmt(plan.after, 0)} points</strong> still to come
        {winPct != null && plan.winPct != null && plan.winPct !== winPct && (
          <>, and your win chance from {winPct}% to <strong>{plan.winPct}%</strong></>
        )}
        .
      </p>
      <div className="card table-wrap">
        <table className="dtable">
          <thead>
            <tr>
              <th>Day</th>
              <th>Add</th>
              <th>Drop</th>
              <th className="num">Points</th>
            </tr>
          </thead>
          <tbody>
            {plan.moves.map((m) => (
              <tr key={m.add.extId}>
                <td className="text-xs">{dayLabel(m.date)}</td>
                <td>
                  <Who p={m.add} />
                  <div className="text-xs text-[var(--muted)]">
                    {fmt(m.add.fppg)}/g · starts {m.starts.join(", ")}
                  </div>
                </td>
                <td className="text-sm">
                  {m.drop.name}
                  <div className="text-xs text-[var(--muted)]">{fmt(m.drop.fppg)}/g</div>
                </td>
                <td className="num font-semibold text-[var(--good)]">+{fmt(m.gain, 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-[var(--muted)]">
        Make each one by its day, before his game starts. The same spot can change hands twice, once a player has no
        games left. The plan is worked out again with every sync, so follow it one day at a time. Only your five least
        valuable players are ever dropped, and what they are worth after this week counts against the plan.
      </p>
    </section>
  );
}
