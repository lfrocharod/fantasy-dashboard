import { useQueryClient } from "@tanstack/react-query";
import { type RefObject, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { $api, fetchClient, type Api } from "@/api/client";
import { relTime } from "@/shared/format";
import { mine } from "./MyTeam";
import { type Man, SOME, type Swap, Swaps } from "./TeamEditor";

type Question = Api["UclQuestion"];
type Answer = Api["UclAnswer"];

/** Saves an answer. `problem` is what's wrong with it, or null. */
function useAnswer() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const hereRef = useRef(false); // answered on this page, not on the phone
  async function answer(body: Answer) {
    setBusy(true);
    setProblem(null);
    try {
      const { error, response } = await fetchClient.POST("/api/ucl/team/question", { body });
      const detail = (error as { detail?: unknown } | undefined)?.detail;
      if (response.ok) {
        hereRef.current = true;
        await qc.invalidateQueries();
      }
      else setProblem(typeof detail === "string" ? detail : "That didn't work. Try again.");
    } catch {
      setProblem("That didn't work. Try again.");
    }
    setBusy(false);
  }
  return { busy, problem, answer, hereRef };
}

/** The open question. The answer can come from the phone while this page stays in view,
 *  so it asks again as long as there is one. A hidden page doesn't ask. */
function useQuestion(hereRef: RefObject<boolean>, paused = false) {
  const qc = useQueryClient();
  const q = $api.useQuery("get", "/api/ucl/team/question", {}, {
    refetchOnWindowFocus: paused ? false : "always",
    refetchInterval: (query) => (query.state.data && !paused ? 60_000 : false),
  }).data;
  const open = !!q;
  const was = useRef(false);
  const later = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => {
    if (was.current && !open) {
      if (!hereRef.current) {
        // the squad is saved by now, the new advice up to half a minute later
        void qc.invalidateQueries({ predicate: ({ queryKey }) => queryKey[1] !== "/api/ucl/team/question" });
        later.current = setTimeout(() => void qc.invalidateQueries(), 45_000);
      }
      hereRef.current = false;
    }
    was.current = open;
  }, [open, qc, hereRef]);
  useEffect(() => () => clearTimeout(later.current), []);
  return q;
}

const title = (q: Question) =>
  `Matchday ${q.matchday}: did you ${q.swaps.length > SOME ? "pick the new squad"
    : q.swaps.length === 1 ? "make this transfer" : "make these transfers"}?`;

function Status({ busy, problem }: { busy: boolean; problem: string | null }) {
  return (
    <p role="status" style={problem ? { color: "var(--bad)" } : undefined}>
      {busy ? "Saving, and working out the advice again. That can take half a minute." : problem}
    </p>
  );
}

/** What came of the last answer, in the words of the phone's message. */
export function Answered() {
  // it can come in from the phone, so it looks again when you come back here
  const a = $api.useQuery("get", "/api/ucl/team/answered", {}, { refetchOnWindowFocus: "always" }).data;
  if (!a) return null;
  return (
    <div className="card p-4 text-sm">
      <div className="font-medium">{a.title}</div>
      <p className="text-[var(--muted)]">{a.text} {relTime(a.at)}</p>
    </div>
  );
}

/** The question from the phone, on Home until it's answered. */
export function QuestionCard() {
  const { busy, problem, answer, hereRef } = useAnswer();
  const q = useQuestion(hereRef);
  if (!q) return null;
  return (
    <div className="card space-y-3 p-4 text-sm">
      <div className="font-medium">{title(q)}</div>
      {q.swaps.map((s) => <div key={s.out}><b>{s.inName}</b> for {s.outName}</div>)}
      <p className="text-[var(--muted)]">
        Yes saves that and the suggested line-up, with {q.captain} as captain. No leaves your squad as it is.
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn btn-primary" disabled={busy}
          onClick={() => void answer({ out: q.swaps.map((s) => s.out), in: q.swaps.map((s) => s.in), lineup: true })}>
          Yes, all
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => void answer({ out: [], in: [], lineup: false })}>
          No
        </button>
        <Link to="/ucl/optimizer#question" className="btn">Choose</Link>
      </div>
      <Status busy={busy} problem={problem} />
    </div>
  );
}

/** Part of what was suggested, or something else. */
export function Choose() {
  const saving = useAnswer();
  const [changed, setChanged] = useState(false); // what you're filling in isn't taken away
  const q = useQuestion(saving.hereRef, changed);
  return q ? <Choice key={q.matchday} q={q} saving={saving} onChange={() => setChanged(true)} /> : null;
}

function Choice({ q, saving, onChange }: { q: Question; saving: ReturnType<typeof useAnswer>; onChange: () => void }) {
  const team = $api.useQuery("get", "/api/ucl/team").data;
  const market = $api.useQuery("get", "/api/ucl/team/market", {}, { staleTime: 60 * 60_000 }).data;
  const { busy, problem, answer } = saving;
  const [made, setMade] = useState<Set<number>>(new Set());
  const [others, setOthers] = useState<Swap[]>([]);
  const [lineup, setLineup] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === "#question") box.current?.scrollIntoView();
  }, [hash]);

  const swaps = q.swaps.filter((s) => made.has(s.out));
  const squad = team ? (team.playing === q.matchday ? team.playingSquad : team.squad).map(mine) : [];
  const gone = new Set(swaps.map((s) => s.out));
  const come = new Set(swaps.map((s) => s.in));
  const tick = (out: number) => {
    const next = new Set(made);
    if (!next.delete(out)) next.add(out);
    setMade(next);
  };
  return (
    <div ref={box} className="card mb-4 space-y-3 p-4 text-sm" onChange={onChange}>
      <div className="font-medium">{title(q)}</div>
      <p className="text-[var(--muted)]">Tick what you did in UEFA&apos;s app before the deadline.</p>
      {q.swaps.map((s) => (
        <label key={s.out} className="flex items-center gap-2 py-1">
          <input type="checkbox" checked={made.has(s.out)} onChange={() => tick(s.out)} />
          <span><b>{s.inName}</b> for {s.outName}</span>
        </label>
      ))}
      <label className="flex items-center gap-2 py-1">
        <input type="checkbox" checked={lineup} onChange={(e) => setLineup(e.target.checked)} />
        I used the suggested line-up and captain
      </label>
      <div className="font-medium">A different transfer</div>
      <Swaps squad={squad.filter((p) => !gone.has(p.id))} players={((market ?? []) as Man[]).filter((p) => !come.has(p.id))}
        pairs={others} setPairs={setOthers} />
      <button type="button" className="btn btn-primary" disabled={busy || !team}
        onClick={() => void answer({
          out: [...swaps.map((s) => s.out), ...others.map((s) => s.out.id)],
          in: [...swaps.map((s) => s.in), ...others.map((s) => s.in.id)],
          lineup,
        })}>
        {swaps.length + others.length || lineup ? "Save this" : "I changed nothing"}
      </button>
      <Status busy={busy} problem={problem} />
    </div>
  );
}
