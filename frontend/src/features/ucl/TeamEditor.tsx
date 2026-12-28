import { useState } from "react";
import { fmt } from "@/shared/format";
import { PosBadge } from "@/shared/ui";

type Position = "GK" | "DEF" | "MID" | "FWD";

export interface Man {
  id: number;
  name: string;
  team: string;
  position: Position;
  price: number;
}
export interface Mine extends Man {
  isStarter: boolean;
  isCaptain: boolean;
  benchOrder: number;
}
export interface MyTeam {
  matchday: number;
  bank: number;
  squad: Mine[];
  undo: string | null;
}
type Chip = "limitless" | "wildcard";
export interface Changes {
  transfer: { out: number[]; in: number[]; captain?: number; chip?: Chip };
  lineup: { starters: number[]; bench: number[]; captain: number; inPlay: boolean };
  correct: { bank?: number; freeTransfers?: number };
  undo: undefined;
}
/** Saves one change. Resolves to what's wrong with it, or null once it's saved. */
export type Save = <K extends keyof Changes>(what: K, body: Changes[K]) => Promise<string | null>;

const ORDER: Position[] = ["GK", "DEF", "MID", "FWD"];

/** Your squad as the app has it: confirm here what you did in UEFA's app. */
export function TeamEditor({ team, advised, players, started, save }: {
  team: MyTeam;
  /** the optimizer's transfers, to confirm with one tap */
  advised: { out: Man; in: Man }[];
  /** everyone who can be brought in */
  players: Man[];
  /** the matchday's first match has kicked off */
  started: boolean;
  save: Save;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const [open, setOpen] = useState<"transfer" | "lineup" | "numbers" | null>(null);

  const run: Save = async (what, body) => {
    setBusy(true);
    setMsg(null);
    const problem = await save(what, body).catch(() => "That didn't work. Try again.");
    setBusy(false);
    setMsg({ text: problem ?? "Saved. The advice follows with the next update.", bad: problem != null });
    if (!problem) setOpen(null);
    return problem;
  };
  const captain = team.squad.find((p) => p.isCaptain);
  const owned = new Set(team.squad.map((p) => p.id));
  const todo = advised.filter((t) => owned.has(t.out.id) && !owned.has(t.in.id));
  const toggle = (what: typeof open) => {
    setMsg(null);
    setOpen(open === what ? null : what);
  };

  return (
    <div className="card space-y-4 p-4 text-sm">
      <p className="text-[var(--muted)]">
        This is the squad the app has for matchday {team.matchday}, with €{fmt(team.bank)}m in the bank. Change your
        team in UEFA&apos;s app first, then confirm it here.
      </p>

      {todo.map((t) => (
        <div key={`${t.out.id}-${t.in.id}`} className="flex flex-wrap items-center justify-between gap-2">
          <span>
            <b>{t.in.name}</b> for {t.out.name}
          </span>
          {/* the new captain is a choice of its own, below */}
          {t.out.id === captain?.id ? (
            <span className="text-[var(--muted)]">Your captain leaves: use Other transfer</span>
          ) : (
            <button type="button" className="btn btn-primary" disabled={busy}
              onClick={() => void run("transfer", { out: [t.out.id], in: [t.in.id] })}>
              I made this transfer
            </button>
          )}
        </div>
      ))}

      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" aria-expanded={open === "transfer"} onClick={() => toggle("transfer")}>
          Other transfer
        </button>
        <button type="button" className="btn" aria-expanded={open === "lineup"} onClick={() => toggle("lineup")}>
          Captain and line-up
        </button>
        <button type="button" className="btn" aria-expanded={open === "numbers"} onClick={() => toggle("numbers")}>
          Bank and free transfers
        </button>
        {team.undo && (
          <button type="button" className="btn" disabled={busy} onClick={() => void run("undo", undefined)}>
            Undo: {team.undo}
          </button>
        )}
      </div>

      {open === "transfer" && <Transfer team={team} players={players} busy={busy} save={run} />}
      {open === "lineup" && <Lineup team={team} started={started} busy={busy} save={run} />}
      {open === "numbers" && <Numbers bank={team.bank} busy={busy} save={run} />}
      <p role="status" style={msg?.bad ? { color: "var(--bad)" } : undefined}>{msg?.text}</p>
    </div>
  );
}

const byPosition = (a: Man, b: Man) => ORDER.indexOf(a.position) - ORDER.indexOf(b.position);

function Transfer({ team, players, busy, save }: { team: MyTeam; players: Man[]; busy: boolean; save: Save }) {
  const [pairs, setPairs] = useState<{ out: Mine; in: Man }[]>([]);
  const [out, setOut] = useState<number | "">("");
  const [search, setSearch] = useState("");
  const [captain, setCaptain] = useState<number | "">("");
  const [chip, setChip] = useState<Chip | "">("");
  const leaving = team.squad.find((p) => p.id === out);
  const taken = new Set([...team.squad.map((p) => p.id), ...pairs.map((p) => p.in.id)]);
  const word = search.trim().toLowerCase();
  const found = leaving && word.length > 1
    ? players.filter((p) => p.position === leaving.position && !taken.has(p.id)
        && `${p.name} ${p.team}`.toLowerCase().includes(word)).slice(0, 8)
    : [];
  const needsCaptain = pairs.some((p) => p.out.isCaptain);
  const starters: Man[] = team.squad.filter((p) => p.isStarter).map((p) => pairs.find((x) => x.out.id === p.id)?.in ?? p);

  return (
    <div className="space-y-3">
      {pairs.map((p) => (
        <div key={p.out.id} className="flex items-center justify-between gap-2">
          <span><b>{p.in.name}</b> for {p.out.name}</span>
          <button type="button" className="btn" aria-label={`Remove ${p.in.name} for ${p.out.name}`}
            onClick={() => setPairs(pairs.filter((x) => x !== p))}>
            Remove
          </button>
        </div>
      ))}
      <label className="block">
        Who left
        <select className="input mt-1 block w-full" value={out}
          onChange={(e) => { setOut(Number(e.target.value) || ""); setSearch(""); }}>
          <option value="">Choose a player</option>
          {[...team.squad].sort(byPosition).filter((p) => !pairs.some((x) => x.out.id === p.id)).map((p) => (
            <option key={p.id} value={p.id}>{p.position} · {p.name} ({p.team})</option>
          ))}
        </select>
      </label>
      {leaving && (
        <label className="block">
          Who came in
          <input className="input mt-1 block w-full" value={search} placeholder="Name or club" onChange={(e) => setSearch(e.target.value)} />
        </label>
      )}
      {found.map((p) => (
        <button key={p.id} type="button" className="btn flex w-full items-center justify-between gap-2"
          onClick={() => { setPairs([...pairs, { out: leaving!, in: p }]); setOut(""); setSearch(""); }}>
          <span><PosBadge position={p.position} small /> {p.name} ({p.team})</span>
          <span className="tabular-nums">€{fmt(p.price)}m</span>
        </button>
      ))}
      {leaving && word.length > 1 && !found.length && <p className="text-[var(--muted)]">Nobody found in that position.</p>}
      {pairs.length > 0 && (
        <>
          {needsCaptain && (
            <label className="block">
              Your captain left. Who is captain now?
              <select className="input mt-1 block w-full" value={captain} onChange={(e) => setCaptain(Number(e.target.value) || "")}>
                <option value="">Choose a player</option>
                {starters.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
          )}
          <label className="block">
            Chip
            <select className="input mt-1 block w-full" value={chip} onChange={(e) => setChip(e.target.value as Chip | "")}>
              <option value="">None</option>
              <option value="wildcard">Wildcard</option>
              <option value="limitless">Limitless</option>
            </select>
          </label>
          <button type="button" className="btn btn-primary" disabled={busy || (needsCaptain && !captain)}
            onClick={() => void save("transfer", {
              out: pairs.map((p) => p.out.id), in: pairs.map((p) => p.in.id),
              ...(needsCaptain && captain ? { captain } : {}), ...(chip ? { chip } : {}),
            })}>
            I made {pairs.length === 1 ? "this transfer" : `these ${pairs.length} transfers`}
          </button>
        </>
      )}
    </div>
  );
}

function Lineup({ team, started, busy, save }: { team: MyTeam; started: boolean; busy: boolean; save: Save }) {
  const [on, setOn] = useState(() => new Set(team.squad.filter((p) => p.isStarter).map((p) => p.id)));
  const [bench, setBench] = useState(() =>
    team.squad.filter((p) => !p.isStarter).sort((a, b) => a.benchOrder - b.benchOrder).map((p) => p.id));
  const [captain, setCaptain] = useState(() => team.squad.find((p) => p.isCaptain)?.id);
  const [inPlay, setInPlay] = useState(started);
  const man = new Map(team.squad.map((p) => [p.id, p]));

  function toggle(id: number) {
    const next = new Set(on);
    if (next.delete(id)) setBench([...bench, id]);
    else {
      next.add(id);
      setBench(bench.filter((b) => b !== id));
    }
    setOn(next);
  }
  function up(i: number) {
    const next = [...bench];
    [next[i - 1], next[i]] = [next[i]!, next[i - 1]!];
    setBench(next);
  }

  return (
    <div className="space-y-3">
      <p>
        <b>{on.size}</b> of 11 in the line-up. Tick who starts, and choose the captain.
      </p>
      {[...team.squad].sort(byPosition).map((p) => (
        <div key={p.id} className="flex items-center justify-between gap-3">
          <label className="flex min-w-0 items-center gap-2 py-1">
            <input type="checkbox" checked={on.has(p.id)} onChange={() => toggle(p.id)} />
            <PosBadge position={p.position} small /> <span className="truncate">{p.name}</span>
          </label>
          {on.has(p.id) && (
            <label className="flex shrink-0 items-center gap-1 py-1">
              <input type="radio" name="captain" aria-label={`${p.name} is captain`} checked={captain === p.id}
                onChange={() => setCaptain(p.id)} />
              Captain
            </label>
          )}
        </div>
      ))}
      <div>
        <div className="font-medium">Bench, first one in first</div>
        {bench.map((id, i) => (
          <div key={id} className="flex items-center justify-between gap-2 py-1">
            <span>{i + 1}. {man.get(id)?.name}</span>
            {i > 0 && (
              <button type="button" className="btn" aria-label={`Move ${man.get(id)?.name} up`} onClick={() => up(i)}>↑</button>
            )}
          </div>
        ))}
      </div>
      {started && (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={inPlay} onChange={(e) => setInPlay(e.target.checked)} />
          I changed this after the first match had kicked off
        </label>
      )}
      <button type="button" className="btn btn-primary"
        disabled={busy || on.size !== 11 || captain == null || !on.has(captain)}
        onClick={() => void save("lineup", { starters: [...on], bench, captain: captain!, inPlay })}>
        Save the line-up
      </button>
    </div>
  );
}

function Numbers({ bank, busy, save }: { bank: number; busy: boolean; save: Save }) {
  const [money, setMoney] = useState(String(bank));
  const [free, setFree] = useState("");
  const amount = Number(money.replace(",", "."));
  const newBank = money.trim() !== "" && Number.isFinite(amount) && amount !== bank ? amount : undefined;
  return (
    <div className="space-y-3">
      <p className="text-[var(--muted)]">Only when UEFA&apos;s app shows something else.</p>
      <label className="block">
        Bank, in €m
        <input className="input mt-1 block w-full" inputMode="decimal" value={money} onChange={(e) => setMoney(e.target.value)} />
      </label>
      <label className="block">
        Free transfers left
        <select className="input mt-1 block w-full" value={free} onChange={(e) => setFree(e.target.value)}>
          <option value="">As counted</option>
          {[0, 1, 2, 3, 4, 5].map((n) => <option key={n}>{n}</option>)}
        </select>
      </label>
      <button type="button" className="btn btn-primary" disabled={busy || (newBank == null && free === "")}
        onClick={() => void save("correct", {
          ...(newBank != null ? { bank: newBank } : {}), ...(free !== "" ? { freeTransfers: Number(free) } : {}),
        })}>
        Save
      </button>
    </div>
  );
}
