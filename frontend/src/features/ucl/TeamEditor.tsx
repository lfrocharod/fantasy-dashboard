import { useState, type ReactNode } from "react";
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
  /** the matchday a transfer made now counts for */
  matchday: number;
  bank: number;
  /** null: unlimited */
  freeTransfers: number | null;
  /** the matchday you played each chip */
  chips: { [chip: string]: number };
  /** false: you've never said that all this is right */
  confirmed: boolean;
  squad: Mine[];
  undo: string | null;
  /** the matchday under way, if any, and its squad: that line-up can still change */
  playing: number | null;
  playingSquad: Mine[];
}
type Chip = "limitless" | "wildcard";
const CHIPS: [Chip, string][] = [["wildcard", "Wildcard"], ["limitless", "Limitless"]];
export interface Changes {
  transfer: { out: number[]; in: number[]; captain?: number; chip?: Chip; late?: boolean };
  lineup: { starters: number[]; bench: number[]; captain: number; inPlay: boolean };
  correct: { bank?: number; freeTransfers?: number; chips?: { [chip: string]: number | null }; confirm?: boolean };
  squad: { players: number[]; captain: number };
  undo: undefined;
}
/** Saves one change. Resolves to what's wrong with it, or null once it's saved. */
export type Save = <K extends keyof Changes>(what: K, body: Changes[K]) => Promise<string | null>;

const ORDER: Position[] = ["GK", "DEF", "MID", "FWD"];
/** More changes than this are a new squad, as in the phone's message. */
export const SOME = 5;

/** Your squad as the app has it: confirm here what you did in UEFA's app. */
export function TeamEditor({ team, advised, after, players, save }: {
  team: MyTeam;
  /** the optimizer's transfers, to confirm with one tap */
  advised: { out: Man; in: Man }[];
  /** the squad once they're all made, to confirm at once */
  after?: Changes["squad"];
  /** everyone who can be brought in */
  players: Man[];
  save: Save;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const [open, setOpen] = useState<"transfer" | "lineup" | "numbers" | "squad" | null>(null);

  const run: Save = async (what, body) => {
    setBusy(true);
    setMsg({ text: "Saving, and working out the advice again. That can take half a minute.", bad: false });
    const problem = await save(what, body).catch(() => "That didn't work. Try again.");
    setBusy(false);
    setMsg({ text: problem ?? "Saved, and the advice is up to date with it.", bad: problem != null });
    if (!problem) setOpen(null);
    return problem;
  };
  const captain = team.squad.find((p) => p.isCaptain);
  const owned = new Set(team.squad.map((p) => p.id));
  const todo = advised.filter((t) => owned.has(t.out.id) && !owned.has(t.in.id));
  const newSquad = after && todo.length > SOME;
  const toggle = (what: typeof open) => {
    setMsg(null);
    setOpen(open === what ? null : what);
  };

  if (!team.squad.length) {
    return (
      <div className="card space-y-4 p-4 text-sm">
        <p className="text-[var(--muted)]">
          The app has no squad for matchday {team.matchday}. Pick your team in UEFA&apos;s app, then enter it here.
        </p>
        <NewSquad players={players} busy={busy} save={run} />
        <p role="status" style={msg?.bad ? { color: "var(--bad)" } : undefined}>{msg?.text}</p>
      </div>
    );
  }
  return (
    <div className="card space-y-4 p-4 text-sm">
      {!team.confirmed && (
        <Numbers team={team} busy={busy} save={run} confirm>
          <div className="font-medium">Is this your squad?</div>
          <p className="text-[var(--muted)]">
            The app used to read it from UEFA with your login. It no longer does, so compare this once with UEFA&apos;s
            app. If a player is wrong, put that right below first.
          </p>
          {ORDER.map((pos) => (
            <div key={pos} className="flex items-start gap-2">
              <PosBadge position={pos} small />
              <span>
                {team.squad.filter((p) => p.position === pos).map((p) =>
                  `${p.name}${p.isCaptain ? " (C)" : ""}${p.isStarter ? "" : " (bench)"}`).join(", ")}
              </span>
            </div>
          ))}
        </Numbers>
      )}
      <p className="text-[var(--muted)]">
        {team.confirmed
          ? <>The squad for matchday {team.matchday}: €{fmt(team.bank)}m in the bank, {team.freeTransfers == null
              ? "every transfer free" : `${team.freeTransfers} free transfer${team.freeTransfers === 1 ? "" : "s"} left`}. </>
          : null}
        Change your team in UEFA&apos;s app first, then confirm it here.
      </p>

      {after && todo.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>{newSquad ? "The new squad" : "All of them"}, with the line-up on this page</span>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void run("squad", after)}>
            {newSquad ? "I picked this squad" : `I made ${todo.length === 2 ? "both" : `all ${todo.length}`} transfers`}
          </button>
        </div>
      )}
      {!newSquad && todo.map((t) => (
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
          Bank, transfers and chips
        </button>
        <button type="button" className="btn" aria-expanded={open === "squad"} onClick={() => toggle("squad")}>
          Enter all 15 again
        </button>
        {team.undo && (
          <button type="button" className="btn" disabled={busy} onClick={() => void run("undo", undefined)}>
            Undo: {team.undo}
          </button>
        )}
      </div>

      {open === "transfer" && <Transfer team={team} players={players} busy={busy} save={run} />}
      {open === "lineup" && <Lineup team={team} busy={busy} save={run} />}
      {open === "numbers" && <Numbers team={team} busy={busy} save={run} />}
      {open === "squad" && <NewSquad players={players} busy={busy} save={run} />}
      <p role="status" style={msg?.bad ? { color: "var(--bad)" } : undefined}>{msg?.text}</p>
    </div>
  );
}

const byPosition = (a: Man, b: Man) => ORDER.indexOf(a.position) - ORDER.indexOf(b.position);

/** One player out, one in. */
export interface Swap {
  out: Mine;
  in: Man;
}

/** Choose who left and who came in, as often as needed. */
export function Swaps({ squad, players, pairs, setPairs }: {
  squad: Mine[];
  players: Man[];
  pairs: Swap[];
  setPairs: (pairs: Swap[]) => void;
}) {
  const [out, setOut] = useState<number | "">("");
  const [search, setSearch] = useState("");
  const leaving = squad.find((p) => p.id === out);
  const taken = new Set([...squad.map((p) => p.id), ...pairs.map((p) => p.in.id)]);
  const word = search.trim().toLowerCase();
  const found = leaving && word.length > 1
    ? players.filter((p) => p.position === leaving.position && !taken.has(p.id)
        && `${p.name} ${p.team}`.toLowerCase().includes(word)).slice(0, 8)
    : [];
  return (
    <>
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
          {[...squad].sort(byPosition).filter((p) => !pairs.some((x) => x.out.id === p.id)).map((p) => (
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
    </>
  );
}

function Transfer({ team, players, busy, save }: { team: MyTeam; players: Man[]; busy: boolean; save: Save }) {
  const [pairs, setPairs] = useState<Swap[]>([]);
  const [captain, setCaptain] = useState<number | "">("");
  const [chip, setChip] = useState<Chip | "">("");
  const [late, setLate] = useState(false);
  const needsCaptain = pairs.some((p) => p.out.isCaptain);
  const starters: Man[] = team.squad.filter((p) => p.isStarter).map((p) => pairs.find((x) => x.out.id === p.id)?.in ?? p);

  return (
    <div className="space-y-3">
      <Swaps squad={team.squad} players={players} pairs={pairs} setPairs={setPairs} />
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
              {CHIPS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </label>
          {team.playing != null && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={late} onChange={(e) => setLate(e.target.checked)} />
              I made this before matchday {team.playing}&apos;s deadline
            </label>
          )}
          <button type="button" className="btn btn-primary" disabled={busy || (needsCaptain && !captain)}
            onClick={() => void save("transfer", {
              out: pairs.map((p) => p.out.id), in: pairs.map((p) => p.in.id),
              ...(needsCaptain && captain ? { captain } : {}), ...(chip ? { chip } : {}), ...(late ? { late } : {}),
            })}>
            I made {pairs.length === 1 ? "this transfer" : `these ${pairs.length} transfers`}
          </button>
        </>
      )}
    </div>
  );
}

function Lineup({ team, busy, save }: { team: MyTeam; busy: boolean; save: Save }) {
  const started = team.playing != null;
  const squad = started ? team.playingSquad : team.squad;
  const [on, setOn] = useState(() => new Set(squad.filter((p) => p.isStarter).map((p) => p.id)));
  const [bench, setBench] = useState(() =>
    squad.filter((p) => !p.isStarter).sort((a, b) => a.benchOrder - b.benchOrder).map((p) => p.id));
  const [captain, setCaptain] = useState(() => squad.find((p) => p.isCaptain)?.id);
  const [inPlay, setInPlay] = useState(started);
  const man = new Map(squad.map((p) => [p.id, p]));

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
        Matchday {team.playing ?? team.matchday}: <b>{on.size}</b> of 11 in the line-up. Tick who starts, and choose the captain.
      </p>
      {[...squad].sort(byPosition).map((p) => (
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

function Numbers({ team, busy, save, confirm = false, children }: {
  team: MyTeam; busy: boolean; save: Save; confirm?: boolean; children?: ReactNode;
}) {
  const counted = team.freeTransfers == null ? "" : String(team.freeTransfers);
  const [money, setMoney] = useState(String(team.bank));
  const [free, setFree] = useState(confirm ? counted : "");
  const [chips, setChips] = useState(team.chips);
  const amount = Number(money.replace(",", "."));
  const valid = money.trim() !== "" && Number.isFinite(amount);
  const newBank = valid && amount !== team.bank ? amount : undefined;
  const chipsChanged = CHIPS.some(([c]) => (chips[c] ?? 0) !== (team.chips[c] ?? 0));
  const all = Object.fromEntries(CHIPS.map(([c]) => [c, chips[c] || null]));
  return (
    <div className="space-y-3">
      {children ?? <p className="text-[var(--muted)]">Only when UEFA&apos;s app shows something else.</p>}
      <label className="block">
        Bank, in €m
        <input className="input mt-1 block w-full" inputMode="decimal" value={money} onChange={(e) => setMoney(e.target.value)} />
      </label>
      {team.freeTransfers != null && (
        <label className="block">
          Free transfers left
          <select className="input mt-1 block w-full" value={free} onChange={(e) => setFree(e.target.value)}>
            {!confirm && <option value="">As counted ({counted})</option>}
            {[0, 1, 2, 3, 4, 5].map((n) => <option key={n}>{n}</option>)}
          </select>
        </label>
      )}
      {CHIPS.map(([chip, name]) => (
        <label key={chip} className="block">
          {name}
          <select className="input mt-1 block w-full" value={chips[chip] ?? 0}
            onChange={(e) => setChips({ ...chips, [chip]: Number(e.target.value) })}>
            <option value={0}>Not played yet</option>
            {Array.from({ length: team.matchday }, (_, i) => i + 1).map((md) => (
              <option key={md} value={md}>Played on matchday {md}</option>
            ))}
          </select>
        </label>
      ))}
      <button type="button" className="btn btn-primary"
        disabled={busy || !valid || (!confirm && newBank == null && free === "" && !chipsChanged)}
        onClick={() => void save("correct", {
          ...(newBank != null ? { bank: newBank } : {}), ...(free !== "" ? { freeTransfers: Number(free) } : {}),
          ...(confirm || chipsChanged ? { chips: all } : {}), ...(confirm ? { confirm } : {}),
        })}>
        {confirm ? "Yes, all of this is right" : "Save"}
      </button>
    </div>
  );
}

const QUOTA: { [pos in Position]: number } = { GK: 2, DEF: 5, MID: 5, FWD: 3 };

/** All fifteen, one by one: a new season, or a squad rebuilt with a chip. */
function NewSquad({ players, busy, save }: { players: Man[]; busy: boolean; save: Save }) {
  const [chosen, setChosen] = useState<Man[]>([]);
  const [search, setSearch] = useState("");
  const [captain, setCaptain] = useState<number | "">("");
  const word = search.trim().toLowerCase();
  const have = (pos: Position) => chosen.filter((p) => p.position === pos).length;
  const found = word.length > 1
    ? players.filter((p) => have(p.position) < QUOTA[p.position] && !chosen.some((c) => c.id === p.id)
        && `${p.name} ${p.team}`.toLowerCase().includes(word)).slice(0, 8)
    : [];
  return (
    <div className="space-y-3">
      <p>{ORDER.map((pos) => `${pos} ${have(pos)}/${QUOTA[pos]}`).join(" · ")}</p>
      {[...chosen].sort(byPosition).map((p) => (
        <div key={p.id} className="flex items-center justify-between gap-2">
          <span><PosBadge position={p.position} small /> {p.name} ({p.team})</span>
          <button type="button" className="btn" aria-label={`Remove ${p.name}`}
            onClick={() => {
              setChosen(chosen.filter((c) => c !== p));
              if (captain === p.id) setCaptain("");
            }}>
            Remove
          </button>
        </div>
      ))}
      {chosen.length < 15 ? (
        <label className="block">
          Add a player
          <input className="input mt-1 block w-full" value={search} placeholder="Name or club" onChange={(e) => setSearch(e.target.value)} />
        </label>
      ) : (
        <label className="block">
          Captain
          <select className="input mt-1 block w-full" value={captain} onChange={(e) => setCaptain(Number(e.target.value) || "")}>
            <option value="">Choose a player</option>
            {chosen.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
      )}
      {found.map((p) => (
        <button key={p.id} type="button" className="btn flex w-full items-center justify-between gap-2"
          onClick={() => { setChosen([...chosen, p]); setSearch(""); }}>
          <span><PosBadge position={p.position} small /> {p.name} ({p.team})</span>
          <span className="tabular-nums">€{fmt(p.price)}m</span>
        </button>
      ))}
      <button type="button" className="btn btn-primary" disabled={busy || chosen.length < 15 || !captain}
        onClick={() => captain && void save("squad", { players: chosen.map((p) => p.id), captain })}>
        This is my squad
      </button>
    </div>
  );
}
