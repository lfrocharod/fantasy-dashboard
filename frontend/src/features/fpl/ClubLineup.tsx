import type { Api } from "@/api/client";
import { fmt } from "@/shared/format";
import { PosBadge } from "@/shared/ui";
import { duties, startPct, type Player } from "./common";

const BANDS: [number, string, string][] = [
  [0.85, "#1a7f37", "85% or more"],
  [0.65, "#1f6feb", "65 to 84%"],
  [0.35, "#9a6700", "35 to 64%"],
  [0, "#cf222e", "under 35%"],
];
const band = (p: number) => BANDS.find(([from]) => Math.round(p * 100) >= from * 100)![1];

/** A start chance in the colour of its band. White on each is readable. */
export function StartChance({ p, big = false }: { p: number; big?: boolean }) {
  return (
    <span
      className={`inline-flex items-center justify-center rounded-full font-semibold tabular-nums text-white ${big ? "h-10 w-10 text-xs ring-2 ring-white/70" : "min-w-10 px-1.5 py-0.5 text-[11px]"}`}
      style={{ background: band(p) }}
    >
      {p ? startPct(p) : "0%"}
    </span>
  );
}

/** "↑ 20" since the gameweek before, in points of start chance. */
export function Move({ p }: { p: Player }) {
  if (p.startWas == null) return null;
  const by = Math.round((p.pStart - p.startWas) * 100);
  if (Math.abs(by) < 10) return null;
  return (
    <span className="whitespace-nowrap text-[11px] font-semibold tabular-nums" style={{ color: by > 0 ? "var(--good)" : "var(--bad)" }}>
      {by > 0 ? "▲" : "▼"} {Math.abs(by)}
      <span className="sr-only"> points {by > 0 ? "up" : "down"} since last gameweek</span>
    </span>
  );
}

/** Whose he is in your league. */
export function Whose({ p, mine }: { p: Player; mine: boolean }) {
  if (mine) return <span className="text-[11px] font-semibold text-[var(--accent)]">yours</span>;
  return <span className="text-[11px] text-[var(--muted)]">{p.available ? "free agent" : p.ownerName || "owned"}</span>;
}

/** One player and the reason for his chance. Without `mine`, not whose he is. */
export function Reason({ p, mine, team = false }: { p: Player; mine?: boolean; team?: boolean }) {
  return (
    <li className="flex items-start gap-2 py-1.5">
      <StartChance p={p.pStart} />
      <div className="min-w-0 flex-1 text-sm">
        <div className="flex flex-wrap items-center gap-x-2">
          <span className="font-medium">{p.name}</span>
          <PosBadge position={p.pos} small />
          {team && <span className="text-xs text-[var(--muted)]">{p.team} · {p.nextOpp}</span>}
          <Move p={p} />
          {mine != null && <Whose p={p} mine={mine} />}
        </div>
        <div className="text-xs text-[var(--muted)]">{p.startWhy}</div>
      </div>
      <span className="text-xs tabular-nums text-[var(--muted)]" title="projected points next gameweek">
        {fmt(p.proj)} pts
      </span>
    </li>
  );
}

function Spot({ p, mine }: { p: Player; mine: boolean }) {
  return (
    <li className="flex w-0 max-w-20 flex-1 flex-col items-center gap-0.5 text-center" title={p.startWhy}>
      <StartChance p={p.pStart} big />
      <span
        className={`max-w-full break-words rounded px-1 text-[11px] font-medium leading-tight ${mine ? "bg-white text-black" : "text-white"}`}
      >
        {p.name}
        {mine && <span className="sr-only"> (yours)</span>}
      </span>
      {p.setPiece && <span className="text-[9px] font-semibold text-white/80">{duties(p.setPiece)}</span>}
    </li>
  );
}

const LINES = ["FWD", "MID", "DEF", "GKP"];

/** Up to five across, which fits a phone; more go in two rows. */
function rows(ps: Player[]): Player[][] {
  if (ps.length <= 5) return [ps];
  const back = Math.ceil(ps.length / 2);
  return [ps.slice(back), ps.slice(0, back)];
}

/** "4-5-1 (62%) or 5-4-1 (24%)" */
export const shapesText = (shapes: Api["Shape"][]) =>
  shapes.map((s) => `${s.name} (${Math.round(s.chance * 100)}%)`).join(" or ");

export function Pitch({ xi, mine }: { xi: Player[]; mine: Set<string> }) {
  return (
    <div className="mx-auto w-full max-w-md space-y-3 rounded-lg px-1 py-4" style={{ background: "#14532d" }}>
      {LINES.flatMap((pos) => rows(xi.filter((p) => p.pos === pos)).map((row, i) => (
        row.length > 0 && (
          <ul key={`${pos}${i}`} className="flex justify-evenly gap-0.5" aria-label={pos}>
            {row.map((p) => (
              <Spot key={p.extId} p={p} mine={mine.has(p.extId)} />
            ))}
          </ul>
        )
      )))}
    </div>
  );
}

export function BandKey() {
  return (
    <div className="flex flex-wrap justify-center gap-x-3 gap-y-1 text-[11px] text-[var(--muted)]">
      {BANDS.map(([from, color, label]) => (
        <span key={from} className="flex items-center gap-1">
          <span aria-hidden className="h-2.5 w-2.5 rounded-full" style={{ background: color }} />
          {label}
        </span>
      ))}
    </div>
  );
}
