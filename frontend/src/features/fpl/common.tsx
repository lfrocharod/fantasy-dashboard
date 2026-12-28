import type { Api } from "@/api/client";
import { FDR_BG } from "@/shared/fdr";

export type Player = Api["FplPlayer"];
export type Horizon = "short" | "medium" | "season";

const STATUS_LABEL: Record<string, string> = { d: "doubt", i: "injured", s: "susp", u: "unavail", n: "out" };

export const startPct = (p: number) => (p ? `${Math.round(p * 100)}%` : "–");

/** FPL's news, plus when we assume he's back where it gives no date. */
export function News({ p }: { p: Player }) {
  return (
    <>
      {p.news || p.status}
      {p.returnAssumed && <i> · {p.returnNote}</i>}
    </>
  );
}

/** Set-piece duty, injury status and one-booking-from-a-ban, after a name. */
/** Set-piece duties as "PK CK", from the board's "P,C". */
export const duties = (codes: string) => codes.split(",").map((d) => `${d}K`).join(" ");

export function Flags({ p, value = false }: { p: Player; value?: boolean }) {
  return (
    <>
      {value && p.oppTag && (
        <span className="ml-1 text-[10px] font-semibold" style={{ color: p.oppTag === "value" ? "var(--good)" : "var(--warn)" }}
          title="season underlying stats (xGI/90, xGC/90) vs current output">
          {p.oppTag}
        </span>
      )}
      {p.setPiece && <span className="ml-1 text-[10px] font-semibold text-[var(--accent)]">{duties(p.setPiece)}</span>}
      {STATUS_LABEL[p.status] && (
        <span className="ml-1 text-[10px] text-[var(--bad)]" title={[p.news, p.returnNote].filter(Boolean).join(" · ")}>
          {STATUS_LABEL[p.status]}
          {p.returnAssumed && "*"}
        </span>
      )}
      {p.suspRisk && (
        <span className="ml-1 text-[var(--warn)]" title={`${p.ycToBan} booking from a ban`}>
          ⚑
        </span>
      )}
    </>
  );
}

/** One gameweek's fixture, coloured by (position-aware) difficulty. */
export function GwTd({ c, xpts = false }: { c: Api["GwCell"] | undefined; xpts?: boolean }) {
  if (!c || !c.opp) return <td className="num text-xs text-[var(--muted)]">–</td>;
  return (
    <td className="num text-xs tabular-nums" style={c.fdr ? { background: FDR_BG[c.fdr] } : undefined}
      title={`${c.opp} · difficulty ${c.fdr}/5${c.fdrAtt ? ` (goals/assists ${c.fdrAtt}/5, clean sheet ${c.fdrDef}/5)` : ""}`}>
      {xpts ? c.xpts.toFixed(1) : c.opp.replace(/\s*\(.\)$/, "")}
    </td>
  );
}

export const clamp5 = (n: number) => Math.max(1, Math.min(5, Math.round(n)));

export const HORIZON_LABEL: Record<Horizon, string> = {
  short: "next GW",
  medium: "next 6 GW",
  season: "rest of season",
};
export const HORIZONS = ["short", "medium", "season"] as const;
