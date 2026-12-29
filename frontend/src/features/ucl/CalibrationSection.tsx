import type { Api } from "@/api/client";
import { fmt, signed } from "@/shared/format";
import { Legend, Section } from "@/shared/ui";

function CalRow({ label, s }: { label: string; s: Api["CalStat"] | undefined }) {
  if (!s?.n) {
    return (
      <tr>
        <td>{label}</td>
        <td className="num text-[var(--muted)]" colSpan={5}>
          —
        </td>
      </tr>
    );
  }
  return (
    <tr>
      <td>{label}</td>
      <td className="num">{s.n}</td>
      <td className="num font-semibold">{fmt(s.mae, 2)}</td>
      <td className="num" style={{ color: Math.abs(s.me ?? 0) > 0.3 ? "var(--warn)" : undefined }}>
        {signed(s.me, 2)}
      </td>
      <td className="num hide-sm">{fmt(s.r, 2)}</td>
      <td className="num">{Math.round((s.band ?? 0) * 100)}%</td>
    </tr>
  );
}

/** How the projections did against what happened. */
export function CalibrationSection({ cal }: { cal: Api["Calibration"] }) {
  const byMd = Object.entries(cal.byMatchday);
  return (
    <Section title="Model calibration">
      <div className="card p-3 text-sm">
        <p className="text-[var(--muted)]">
          How the xPts model has graded against real matchday points over MD {cal.matchdays.join(", ")} (
          {cal.playerMatchdays} player-matchdays). <b className="text-[var(--text)]">{cal.verdict}.</b>
        </p>
        <div className="table-wrap mt-2">
          <table className="dtable">
            <thead>
              <tr>
                <th></th>
                <th className="num">n</th>
                <th className="num">MAE</th>
                <th className="num">Bias</th>
                <th className="num hide-sm">r</th>
                <th className="num">Band</th>
              </tr>
            </thead>
            <tbody>
              <CalRow label="All" s={cal.overall} />
              {["GK", "DEF", "MID", "FWD"].map((p) => (
                <CalRow key={p} label={p} s={cal.byPosition[p]} />
              ))}
              {byMd.length > 1 && byMd.map(([m, s]) => <CalRow key={m} label={`MD${m}`} s={s} />)}
            </tbody>
          </table>
        </div>
      </div>
      <Legend
        items={[
          ["MAE", "mean absolute error — average |actual − projected| points per player"],
          ["Bias", "mean (actual − projected): + = model runs cold, − = runs hot"],
          ["r", "correlation between projected and actual"],
          ["Band", "% of actuals that landed inside the projected floor–ceiling range (target ~70%)"],
        ]}
      />
    </Section>
  );
}
