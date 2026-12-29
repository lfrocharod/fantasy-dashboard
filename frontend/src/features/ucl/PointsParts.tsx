import { fmt } from "@/shared/format";

/** The parts of a projection, as the backend names them. */
const PARTS: [string, string][] = [
  ["appearance", "playing"], ["goals", "goals"], ["assists", "assists"], ["award", "player of the match"],
  ["recoveries", "balls recovered"], ["clean_sheet", "clean sheet"], ["saves", "saves"],
  ["conceded", "goals conceded"], ["cards", "cards and mistakes"],
];

type Player = { playerId: number; name: string; xpts?: number | null; components?: Record<string, unknown> | null };

/** A player's points, as a button that opens the row with their parts. */
export function PointsButton({ p, open, onToggle }: { p: Player; open: boolean; onToggle: (id: number | null) => void }) {
  if (p.xpts == null || !p.components) return <>{fmt(p.xpts)}</>;
  return (
    <button
      type="button"
      className="cursor-pointer font-semibold tabular-nums underline decoration-dotted underline-offset-4"
      aria-expanded={open}
      aria-label={`${p.name}: ${fmt(p.xpts)} points, show what they're made of`}
      onClick={() => onToggle(open ? null : p.playerId)}
    >
      {fmt(p.xpts)}
    </button>
  );
}

/** What his points are made of, across the whole table. */
export function PartsRow({ p, columns }: { p: Player; columns: number }) {
  const parts = PARTS.map(([key, label]) => ({ label, points: Number(p.components?.[key] ?? 0) }));
  return (
    <tr>
      <td colSpan={columns} style={{ whiteSpace: "normal" }}>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted)]">
          {parts.filter(({ points }) => Math.abs(points) >= 0.05).map(({ label, points }) => (
            <span key={label}>
              {label} <b className="tabular-nums text-[var(--text)]">{points < 0 ? "−" : "+"}{fmt(Math.abs(points))}</b>
            </span>
          ))}
        </div>
      </td>
    </tr>
  );
}
