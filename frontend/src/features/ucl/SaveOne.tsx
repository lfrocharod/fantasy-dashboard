import type { Api } from "@/api/client";
import { dateTime, fmt } from "@/shared/format";
import { Section } from "@/shared/ui";

type Plan = Api["SavingPlan"];
const CLEAR = 1; // points: less than that, the two are about level

/** Every free transfer now, or one saved for a matchday whose matches all start together. */
export function SaveOne({ s, md }: { s: Api["SaveOne"]; md: number }) {
  const best = (ps: Plan[]) => (ps[0] ? ps[0].now + ps[0].later : 0);
  const all = s.plans.filter((p) => p.in.length === s.free);
  const save = s.plans.filter((p) => p.in.length < s.free);
  if (!all.length || !save.length) return null;
  const ahead = best(save) - best(all);
  return (
    <Section title={`Save a transfer for matchday ${s.matchday}?`}>
      <p className="text-sm">
        {Math.abs(ahead) < CLEAR ? (
          <>
            <b>About level.</b> {ahead > 0 ? "Saving one" : "Using them all now"} is {fmt(Math.abs(ahead))} points ahead,
            too little to go by. Do what you prefer.
          </>
        ) : (
          <>
            <b>{ahead > 0 ? "Save one." : `Use ${s.free === 1 ? "it" : "them all"} now.`}</b> That adds{" "}
            {fmt(Math.abs(ahead))} points over the two matchdays.
          </>
        )}
      </p>
      <p className="text-sm text-[var(--muted)]">
        All of matchday {s.matchday} starts together, on {dateTime(s.kickoff)}. The teams are out before that deadline, so
        the transfers you make then go to players who start.
      </p>
      <div className="card table-wrap">
        <table className="dtable">
          <thead>
            <tr>
              <th>Now</th>
              <th className="num">MD{md}</th>
              <th className="num">MD{s.matchday}</th>
              <th className="num">Both</th>
            </tr>
          </thead>
          <tbody>
            {[...all, ...save].map((p, i) => (
              <tr key={i}>
                <td>
                  {p.in.length === 0 && <span className="block">No transfer</span>}
                  {p.in.map((n, k) => (
                    <span key={n.playerId} className="block">
                      <span className="font-medium">{n.name}</span>{" "}
                      <span className="text-[var(--muted)]">for {p.out[k]?.name}</span>
                    </span>
                  ))}
                  <span className="block text-xs text-[var(--muted)]">
                    then {p.left} free in matchday {s.matchday}
                  </span>
                </td>
                <td className="num">{fmt(p.now)}</td>
                <td className="num">{fmt(p.later)}</td>
                <td className="num font-semibold">{fmt(p.now + p.later)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-[var(--muted)]">
        Projected points of your best eleven and captain. Matchday {s.matchday} is the average of 100 possible sets of
        line-ups, each with the best free transfers once you know it.
      </p>
    </Section>
  );
}
