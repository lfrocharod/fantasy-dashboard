import type { Api } from "@/api/client";

const SAYS = {
  start: ["✓", "in the official lineup", "text-[var(--good)]"],
  bench: ["⑂", "on the bench in the official lineup", "text-[var(--muted)]"],
  out: ["✕", "not in the squad for this match", "text-[var(--bad)]"],
} as const;

/** What a club's official lineup says of a player, once it's out. */
export function Official({ says }: { says: Api["PlayerRow"]["confirmed"] }) {
  if (!says) return null;
  const [mark, words, tone] = SAYS[says];
  return <span className={`ml-1 ${tone}`} title={words}>{mark}</span>;
}
