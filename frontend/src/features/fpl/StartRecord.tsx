import { $api, type Api } from "@/api/client";
import { QueryView, Section } from "@/shared/ui";
import { startPct } from "./common";

/** How the start chances turned out. It has its own request, so any page can show it. */
export function StartRecord({ title = "How the chances turned out" }: { title?: string }) {
  const q = $api.useQuery("get", "/api/fpl/starts/record");
  return (
    <Section title={title}>
      <QueryView query={q}>{(d) => <Record d={d} />}</QueryView>
    </Section>
  );
}

const pct = (n: number, of: number) => `${Math.round((100 * n) / of)}%`;

function range(lo: number) {
  if (lo >= 0.85) return "85% or more";
  if (lo >= 0.65) return "65 to 84%";
  if (lo >= 0.35) return "35 to 64%";
  return "under 35%";
}

export function Record({ d }: { d: Api["FplStartRecord"] }) {
  if (d.weeks.length === 0)
    return (
      <p className="text-sm text-[var(--muted)]">
        This fills in when the first gameweek with kept chances is over.
      </p>
    );
  const sum = (k: "places" | "right" | "same") => d.weeks.reduce((n, w) => n + w[k], 0);
  const [last] = d.weeks;
  return (
    <div className="space-y-3">
      <p className="text-sm">
        In {d.weeks.length === 1 ? `gameweek ${last.gw}` : `${d.weeks.length} gameweeks`}, the likeliest elevens had{" "}
        <b>{pct(sum("right"), sum("places"))}</b> of the starters. Expecting last gameweek's lineup again had{" "}
        {pct(sum("same"), sum("places"))}.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="card overflow-hidden">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-[var(--muted)]">
                <th className="px-3 py-2 font-normal">Chance given</th>
                <th className="px-3 py-2 text-right font-normal">Players</th>
                <th className="px-3 py-2 text-right font-normal">Average</th>
                <th className="px-3 py-2 text-right font-normal">Started</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {d.bands.map((b) => (
                <tr key={b.lo} className="border-t border-[var(--border)]">
                  <td className="px-3 py-1.5">{range(b.lo)}</td>
                  <td className="px-3 py-1.5 text-right">{b.players}</td>
                  <td className="px-3 py-1.5 text-right">{pct(b.said, 1)}</td>
                  <td className="px-3 py-1.5 text-right font-semibold">{pct(b.started, 1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card px-3 py-2 text-sm">
          <h3 className="text-xs text-[var(--muted)]">Biggest misses in gameweek {last.gw}</h3>
          <ul className="mt-1 space-y-1">
            {last.misses.map((m) => (
              <li key={`${m.club} ${m.name}`}>
                {m.name} <span className="text-xs text-[var(--muted)]">{m.club}</span>: {m.said ? startPct(m.said) : "0%"},{" "}
                {m.started ? "but he started" : "but he didn't start"}
              </li>
            ))}
            {last.misses.length === 0 && <li>None.</li>}
          </ul>
        </div>
      </div>
    </div>
  );
}
