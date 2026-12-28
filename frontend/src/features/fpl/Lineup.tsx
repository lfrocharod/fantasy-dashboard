import type { Api } from "@/api/client";
import { FDR_TEXT } from "@/shared/fdr";
import { fmt } from "@/shared/format";
import { PosBadge } from "@/shared/ui";
import { Flags, startPct } from "./common";

/** The lineup to set, and why: the XI by position, then the bench in the order to put it in. */
export function Lineup({ lineup }: { lineup: Api["FplLineup"] }) {
  const subs = lineup.rows.filter((r) => !r.starting && r.player.pos !== "GKP").map((r) => r.player.extId);
  const came = lineup.rows.filter((r) => r.new).map((r) => r.player.name);
  const gw = `GW${lineup.gw || "?"}`;
  return (
    <>
      {came.length > 0 && (
        <p className="text-sm">
          {lineup.sinceGw != null ? `Since GW${lineup.sinceGw}: ` : "With "}
          <b>{came.join(", ")}</b> in{lineup.gone.length > 0 && `, ${lineup.gone.join(", ")} out`}.
        </p>
      )}
      {lineup.cover.map((c) => (
        <p key={c.starter} className="text-sm">
          <b>{c.starter}</b> starts ahead of {c.sub}: {fmt(c.starterPoints)} points if he plays, against{" "}
          {fmt(c.subPoints)}. If he doesn&apos;t play at all, {c.sub} comes on for him.
        </p>
      ))}
      <div className="card table-wrap">
        <table className="dtable dtable-tight">
          <thead>
            <tr>
              <th>Pos</th>
              <th>Player</th>
              <th className="hide-sm">Team</th>
              <th>Opp<span className="hide-sm"> ({gw})</span></th>
              <th className="num">Start%</th>
              <th className="num">Next</th>
              <th className="num">ROS</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {lineup.rows.map(({ player: p, starting, new: isNew }) => {
              const g = p.gws[0];
              return (
                <tr key={p.extId} style={starting ? undefined : { opacity: 0.55 }}>
                  <td>
                    <PosBadge position={p.pos} small />
                  </td>
                  <td className="font-medium">
                    {p.name}
                    <Flags p={p} />
                    {isNew && <span className="ml-1 text-[10px] font-semibold text-[var(--accent)]">new</span>}
                  </td>
                  <td className="hide-sm text-[var(--muted)]">{p.team}</td>
                  <td className="font-medium" style={{ color: g?.opp ? (FDR_TEXT[g.fdr] ?? "var(--muted)") : "var(--muted)" }}
                    title={g?.opp ? `${p.pos} difficulty ${g.fdr}/5${g.fdrAtt ? ` — goals/assists ${g.fdrAtt}/5, clean sheet ${g.fdrDef}/5` : ""}` : "no fixture"}>
                    {g?.opp || "–"}
                  </td>
                  <td className="num">{startPct(p.pStart)}</td>
                  <td className="num font-semibold">{fmt(p.proj)}</td>
                  <td className="num">{fmt(p.ros, 0)}</td>
                  <td className="text-[10px] text-[var(--muted)]">
                    {starting ? "XI" : p.pos === "GKP" ? "bench" : `bench ${subs.indexOf(p.extId) + 1}`}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
